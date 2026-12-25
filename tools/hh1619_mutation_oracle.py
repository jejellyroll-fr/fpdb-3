"""Structured, per-invocation pytest evidence for bounded mutation testing.

Load with -p tools.hh1619_mutation_oracle. The caller supplies a unique
HH1619_RUN_NONCE and a fresh HH1619_REPORT_PATH for each subprocess.
The expected failure is the exact first source line of the business assertion
(or of a pytest.raises context). A different assertion is never a kill.
"""

from __future__ import annotations

import json
import linecache
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

SCHEMA_VERSION = 1


def _exception_name(exc: BaseException) -> str:
    cls = type(exc)
    return f"{cls.__module__}.{cls.__qualname__}"


def _source_at_test_frame(excinfo: Any, item: pytest.Item) -> tuple[str | None, bool]:
    """Capture the test statement and whether the exception originated there.

    An AssertionError raised inside the code under test is not a failed
    assertion in the oracle, even when the caller line happens to be assert.
    """
    if excinfo is None:
        return None, False
    target = Path(str(item.path)).resolve()
    entries = list(excinfo.traceback)
    for index in range(len(entries) - 1, -1, -1):
        entry = entries[index]
        path = Path(str(entry.path)).resolve()
        if path == target:
            return linecache.getline(str(path), entry.lineno + 1).strip(), index == len(entries) - 1
    return None, False


class EvidencePlugin:
    def __init__(self, path: Path, nonce: str) -> None:
        self.path = path
        self.nonce = nonce
        self.started_ns = time.time_ns()
        self.items: list[str] = []
        self.phases: list[dict[str, Any]] = []
        self.errors: list[str] = []

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.items = [item.nodeid for item in session.items]

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.errors.append(f"collection: {report.nodeid}")

    def pytest_internalerror(self, excrepr: Any, excinfo: Any) -> None:
        self.errors.append(f"pytest internal error: {type(excrepr).__name__}/{type(excinfo.value).__name__}")

    def pytest_keyboard_interrupt(self, excinfo: Any) -> None:
        self.errors.append(f"pytest interrupted: {type(excinfo.value).__name__}")

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call: pytest.CallInfo[Any]):
        outcome = yield
        report = outcome.get_result()
        exc = call.excinfo.value if call.excinfo is not None else None
        source, origin_in_test = _source_at_test_frame(call.excinfo, item)
        self.phases.append(
            {
                "nodeid": report.nodeid,
                "phase": report.when,
                "outcome": report.outcome,
                "xfail": hasattr(report, "wasxfail"),
                "exception_type": _exception_name(exc) if exc is not None else None,
                "exception_message": str(exc)[:2048] if exc is not None else None,
                "source": source,
                "origin_in_test": origin_in_test,
            }
        )

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if session.testscollected != len(self.items):
            self.errors.append("collection count changed")
        payload = {
            "schema": SCHEMA_VERSION,
            "nonce": self.nonce,
            "started_ns": self.started_ns,
            "finished_ns": time.time_ns(),
            "exitstatus": int(exitstatus),
            "items": self.items,
            "phases": self.phases,
            "errors": self.errors,
        }
        # Atomic replacement prevents a partially written report being accepted.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, sort_keys=True)
        try:
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


def pytest_configure(config: pytest.Config) -> None:
    path = os.environ.get("HH1619_REPORT_PATH")
    nonce = os.environ.get("HH1619_RUN_NONCE")
    if not path or not nonce:
        raise pytest.UsageError("HH1619_REPORT_PATH and HH1619_RUN_NONCE are required")
    config.pluginmanager.register(EvidencePlugin(Path(path), nonce), "hh1619-evidence")


def _result(status: str, cause: str, phase: str | None = None) -> dict[str, Any]:
    return {"status": status, "cause": cause, "phase": phase}


def _load_report(path: Path | str, nonce: str, exit_code: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, _result("UNKNOWN", "report missing")
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, _result("INVALID", "report unreadable or malformed")
    if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
        return None, _result("INVALID", "unsupported report schema")
    if data.get("nonce") != nonce:
        return None, _result("INVALID", "report nonce does not match invocation")
    if (
        not isinstance(data.get("started_ns"), int)
        or not isinstance(data.get("finished_ns"), int)
        or data["finished_ns"] < data["started_ns"]
        or data.get("exitstatus") != exit_code
    ):
        return None, _result("INVALID", "report timing or exit status does not match")
    return data, None


def _validate_collection(data: dict[str, Any], nodeid: str, expected_items: list[str] | None) -> dict[str, Any] | None:
    if data.get("errors") != []:
        return _result("INVALID", "collection or pytest execution error", "collection")
    items = data.get("items")
    if (
        not isinstance(items, list)
        or not items
        or not all(isinstance(item, str) and (item == nodeid or item.startswith(nodeid + "[")) for item in items)
        or len(set(items)) != len(items)
    ):
        return _result("INVALID", "expected only the selected test", "collection")
    if expected_items is not None and items != expected_items:
        return _result("INVALID", "collected tests differ from baseline", "collection")
    if expected_items is None and len(items) != 1:
        return _result("INVALID", "parameterized test requires baseline collection", "collection")
    return None


def _validate_phases(data: dict[str, Any]) -> dict[str, Any] | None:
    items = data["items"]
    phases = data.get("phases")
    if not isinstance(phases, list) or not all(isinstance(p, dict) for p in phases):
        return _result("INVALID", "incomplete phase evidence")
    expected = [(item, phase) for item in items for phase in ("setup", "call", "teardown")]
    if [(p.get("nodeid"), p.get("phase")) for p in phases] != expected:
        return _result("INVALID", "unexpected test or phase sequence")
    if any(p.get("xfail") is not False for p in phases):
        return _result("INVALID", "xfail or xpass is not evidence")
    for p in phases:
        if p["phase"] != "call" and (p.get("outcome") != "passed" or p.get("exception_type") is not None):
            return _result("INVALID", "setup or teardown did not pass", p.get("phase"))
    return None


def _business_failure(call: dict[str, Any], expected_failure: tuple[str, ...]) -> dict[str, Any]:
    source = call.get("source")
    if not isinstance(source, str) or source.strip() not in expected_failure:
        return _result("UNKNOWN", "failure does not match expected business statement", "call")
    exc_type = call.get("exception_type")
    message = call.get("exception_message")
    statement = source.strip()
    assertion = (
        statement.startswith("assert ") and exc_type == "builtins.AssertionError" and call.get("origin_in_test") is True
    )
    expected_raise = (
        statement.startswith("with pytest.raises(")
        and exc_type in {"builtins.Failed", "_pytest.outcomes.Failed"}
        and isinstance(message, str)
        and message.startswith("DID NOT RAISE ")
    )
    if not (assertion or expected_raise):
        return _result("UNKNOWN", "unexpected exception type or cause", "call")
    verdict = _result("KILLED", "expected business statement failed", "call")
    verdict["observed"] = {"exception_type": exc_type, "message": message, "source": source}
    return verdict


def _classify_calls(
    data: dict[str, Any], expected_failure: tuple[str, ...], exit_code: int, baseline: bool
) -> dict[str, Any]:
    calls = [p for p in data["phases"] if p["phase"] == "call"]
    failed = [p for p in calls if p.get("outcome") == "failed"]
    passed = [p for p in calls if p.get("outcome") == "passed" and p.get("exception_type") is None]
    if len(passed) + len(failed) != len(calls):
        return _result("INVALID", "test skipped or unexpected outcome", "call")
    if not failed:
        if exit_code != 0:
            return _result("INVALID", "passing call with nonzero exit", "call")
        result = _result("PASS" if baseline else "SURVIVED", "selected tests passed", "call")
        result["items"] = data["items"]
        return result
    if baseline:
        return _result("INVALID", "baseline test did not pass", "call")
    if exit_code != 1:
        return _result("INVALID", "failed call with unexpected exit", "call")
    return _classify_failures(failed, expected_failure, data["items"])


def _classify_failures(
    failed: list[dict[str, Any]], expected_failure: tuple[str, ...], items: list[str]
) -> dict[str, Any]:
    observations = []
    for call in failed:
        result = _business_failure(call, expected_failure)
        if result["status"] != "KILLED":
            return result
        observations.append({"nodeid": call["nodeid"], **result["observed"]})
    result = _result("KILLED", "expected business statement failed", "call")
    result["observed"] = observations[0]
    result["failures"] = observations
    result["items"] = items
    return result


def classify_report(
    path: Path | str,
    nonce: str,
    nodeid: str,
    expected_failure: str | tuple[str, ...],
    exit_code: int | None,
    baseline: bool = False,
    *,
    expected_items: list[str] | None = None,
) -> dict[str, Any]:
    """Classify complete reports from the exact selected test and parameters.

    Pass the baseline result's items as expected_items for the mutant. A
    parameterized baseline may also pass expected_items=None. All calls must
    pass or fail at the expected business statement. An unexpected failure,
    skipped case, changed collection or teardown error prevents a kill.
    """
    if exit_code is None:
        return _result("UNKNOWN", "process did not complete")
    statements = (expected_failure,) if isinstance(expected_failure, str) else expected_failure
    if (
        not isinstance(statements, tuple)
        or not statements
        or not all(isinstance(s, str) and s.strip() for s in statements)
        or not nonce
        or not nodeid
    ):
        return _result("INVALID", "missing invocation or failure contract")
    statements = tuple(s.strip() for s in statements)
    data, error = _load_report(path, nonce, exit_code)
    if error is not None or data is None:
        return error if error is not None else _result("INVALID", "report missing after validation")
    if baseline and expected_items is None:
        expected_items = data.get("items")
    error = _validate_collection(data, nodeid, expected_items)
    if error is not None:
        return error
    error = _validate_phases(data)
    if error is not None:
        return error
    return _classify_calls(data, statements, exit_code, baseline)
