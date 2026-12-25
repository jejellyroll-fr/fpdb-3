"""Independent negative controls for mutation evidence classification."""

import json
from pathlib import Path

import pytest

from tools.hh1619_mutation_oracle import classify_report

pytest_plugins = ["pytester"]
NODE = "test_sample.py::test_case"
STATEMENT = "assert value == 2"
NONCE = "unique-test-invocation"


def report():
    phases = [
        {"nodeid": NODE, "phase": phase, "outcome": "passed", "xfail": False, "exception_type": None}
        for phase in ("setup", "call", "teardown")
    ]
    phases[1].update(
        outcome="failed",
        exception_type="builtins.AssertionError",
        exception_message="assert 1 == 2",
        source=STATEMENT,
        origin_in_test=True,
    )
    return {
        "schema": 1,
        "nonce": NONCE,
        "started_ns": 10,
        "finished_ns": 20,
        "exitstatus": 1,
        "items": [NODE],
        "phases": phases,
        "errors": [],
    }


def classify(tmp_path, data, exit_code=1, baseline=False, expected=STATEMENT):
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return classify_report(path, NONCE, NODE, expected, exit_code, baseline)


def test_kill_requires_expected_business_assertion(tmp_path):
    result = classify(tmp_path, report())
    assert result["status"] == "KILLED"
    assert result["observed"]["exception_type"] == "builtins.AssertionError"
    assert result["observed"]["source"] == STATEMENT


@pytest.mark.parametrize(
    ("field", "value", "status"),
    [
        ("schema", 99, "INVALID"),
        ("nonce", "old-run", "INVALID"),
        ("started_ns", None, "INVALID"),
        ("finished_ns", 1, "INVALID"),
        ("exitstatus", 2, "INVALID"),
        ("items", [], "INVALID"),
        ("items", [NODE, "test_other.py::test_other"], "INVALID"),
        ("errors", ["collection failed"], "INVALID"),
        ("phases", [], "INVALID"),
    ],
)
def test_invalid_report_metadata_is_never_a_kill(tmp_path, field, value, status):
    data = report()
    data[field] = value
    assert classify(tmp_path, data)["status"] == status


@pytest.mark.parametrize(
    ("phase", "field", "value", "status"),
    [
        (0, "outcome", "failed", "INVALID"),
        (0, "exception_type", "builtins.OSError", "INVALID"),
        (2, "outcome", "failed", "INVALID"),
        (2, "exception_type", "builtins.RuntimeError", "INVALID"),
        (1, "nodeid", "test_other.py::test_other", "INVALID"),
        (1, "phase", "setup", "INVALID"),
        (1, "xfail", True, "INVALID"),
        (1, "outcome", "skipped", "INVALID"),
        (1, "exception_type", "builtins.RuntimeError", "UNKNOWN"),
        (1, "exception_type", "builtins.OSError", "UNKNOWN"),
        (1, "exception_type", "builtins.ImportError", "UNKNOWN"),
        (1, "exception_type", "builtins.SyntaxError", "UNKNOWN"),
        (1, "source", "assert other == 2", "UNKNOWN"),
        (1, "origin_in_test", False, "UNKNOWN"),
    ],
)
def test_wrong_phase_assertion_or_technical_failure_is_never_a_kill(tmp_path, phase, field, value, status):
    data = report()
    data["phases"][phase][field] = value
    assert classify(tmp_path, data)["status"] == status


def test_baseline_and_survivor_are_distinct(tmp_path):
    data = report()
    assert classify(tmp_path, data, baseline=True)["status"] == "INVALID"
    data["exitstatus"] = 0
    data["phases"][1].update(outcome="passed", exception_type=None)
    assert classify(tmp_path, data, 0, baseline=True)["status"] == "PASS"
    assert classify(tmp_path, data, 0)["status"] == "SURVIVED"
    assert classify(tmp_path, data, 1)["status"] == "INVALID"


def test_missing_corrupt_interrupted_and_missing_contract(tmp_path):
    path = tmp_path / "missing.json"
    assert classify_report(path, NONCE, NODE, STATEMENT, 1)["status"] == "UNKNOWN"
    path.write_text('{"truncated":', encoding="utf-8")
    assert classify_report(path, NONCE, NODE, STATEMENT, 1)["status"] == "INVALID"
    assert classify_report(path, NONCE, NODE, STATEMENT, None)["status"] == "UNKNOWN"
    assert classify_report(path, NONCE, NODE, "", 1)["status"] == "INVALID"
    assert classify_report(path, NONCE, NODE, None, 1)["status"] == "INVALID"


def test_pytest_raises_requires_exact_expected_context_and_missing_exception(tmp_path):
    data = report()
    statement = 'with pytest.raises(ValueError, match="expected"):'
    data["phases"][1].update(
        source=statement,
        exception_type="_pytest.outcomes.Failed",
        exception_message="DID NOT RAISE <class 'ValueError'>",
        origin_in_test=False,
    )
    assert classify(tmp_path, data, expected=statement)["status"] == "KILLED"
    data["phases"][1]["exception_message"] = "unexpected exception"
    assert classify(tmp_path, data, expected=statement)["status"] == "UNKNOWN"


@pytest.mark.parametrize(
    ("body", "statement", "expected_status"),
    [
        ("value = 1\n    assert value == 2", "assert value == 2", "KILLED"),
        ("value = 2\n    assert value == 2", "assert value == 2", "SURVIVED"),
        ("assert False, 'unrelated'", "assert value == 2", "UNKNOWN"),
        ("raise RuntimeError('broken')", "assert value == 2", "UNKNOWN"),
        ("assert broken() == 2", "assert broken() == 2", "UNKNOWN"),
        ("pytest.skip('unavailable')", "assert value == 2", "INVALID"),
        (
            'with pytest.raises(ValueError, match="expected"):\n        pass',
            'with pytest.raises(ValueError, match="expected"):',
            "KILLED",
        ),
    ],
)
def test_real_pytest_reports(pytester, monkeypatch, body, statement, expected_status):
    root = Path(__file__).resolve().parents[1]
    path = pytester.path / "evidence.json"
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("HH1619_REPORT_PATH", str(path))
    monkeypatch.setenv("HH1619_RUN_NONCE", NONCE)
    pytester.makepyfile(
        test_sample="import pytest\ndef broken():\n    raise AssertionError('internal')\ndef test_case():\n    " + body
    )
    run = pytester.runpytest_subprocess("-p", "tools.hh1619_mutation_oracle", "-o", "addopts=", NODE)
    result = classify_report(path, NONCE, NODE, statement, int(run.ret))
    assert result["status"] == expected_status, result


def test_real_collection_error_is_not_a_kill(pytester, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    path = pytester.path / "evidence.json"
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("HH1619_REPORT_PATH", str(path))
    monkeypatch.setenv("HH1619_RUN_NONCE", NONCE)
    pytester.makepyfile(test_sample="import module_that_does_not_exist_1619")
    run = pytester.runpytest_subprocess("-p", "tools.hh1619_mutation_oracle", "-o", "addopts=", NODE)
    assert classify_report(path, NONCE, NODE, STATEMENT, int(run.ret))["status"] == "INVALID"


def test_parameterized_cases_must_match_baseline_and_all_failures_must_match(tmp_path):
    data = report()
    other = NODE + "[second]"
    data["items"] = [NODE, other]
    extra = [dict(p, nodeid=other) for p in data["phases"]]
    extra[1].update(outcome="passed", exception_type=None)
    data["phases"].extend(extra)
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert classify_report(path, NONCE, NODE, STATEMENT, 1)["status"] == "INVALID"
    result = classify_report(path, NONCE, NODE, STATEMENT, 1, expected_items=[NODE, other])
    assert result["status"] == "KILLED"
    assert result["items"] == [NODE, other]
    assert len(result["failures"]) == 1
    assert classify_report(path, NONCE, NODE, STATEMENT, 1, expected_items=[NODE])["status"] == "INVALID"
    data["phases"][4].update(outcome="failed", exception_type="builtins.RuntimeError")
    path.write_text(json.dumps(data), encoding="utf-8")
    assert classify_report(path, NONCE, NODE, STATEMENT, 1, expected_items=[NODE, other])["status"] == "UNKNOWN"


def test_parameterized_baseline_returns_exact_collection(tmp_path):
    data = report()
    first, second = NODE + "[a]", NODE + "[b]"
    data["items"] = [first, second]
    data["exitstatus"] = 0
    data["phases"][1].update(outcome="passed", exception_type=None)
    data["phases"] = [dict(p, nodeid=node) for node in (first, second) for p in data["phases"]]
    result = classify(tmp_path, data, 0, baseline=True)
    assert result["status"] == "PASS"
    assert result["items"] == [first, second]


def test_multiple_explicit_business_statements_are_allowed(tmp_path):
    data = report()
    data["phases"][1]["source"] = "assert result.status == status"
    allowed = (STATEMENT, "assert result.status == status")
    assert classify(tmp_path, data, expected=allowed)["status"] == "KILLED"
    assert classify(tmp_path, data, expected=("assert unrelated",))["status"] == "UNKNOWN"
    assert classify(tmp_path, data, expected=())["status"] == "INVALID"
