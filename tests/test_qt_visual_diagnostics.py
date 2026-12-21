"""Deterministic and privacy-safe report formatting for #1412."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QProxyStyle, QStyle, QStyleFactory

from tests.helpers import qt_visual_diagnostics as diagnostics


def test_visual_details_redact_paths_and_arbitrary_text(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "_CURRENT_TEST", "tests/qt/test_matrix.py::test_case[private-value]")
    monkeypatch.setattr(diagnostics, "_DETAILS", diagnostics.defaultdict(list))
    monkeypatch.setattr(diagnostics, "_SAFE_TEST_IDS", {})
    monkeypatch.setattr(diagnostics, "_TEST_ORDER", [])

    diagnostics.record_visual_detail(
        "contrast",
        "QLabel#2",
        {"minimum_ratio": 4.5},
        {
            "ratio": 3.2,
            "caption": "Private player name",
            "path": "/Users/alice/private.txt",
            "theme": "dark_teal.xml",
            "unknown_theme": "private.xml",
        },
    )
    report = SimpleNamespace(
        nodeid="tests/qt/test_matrix.py::test_case[private-value]",
        when="call",
        longrepr=SimpleNamespace(
            reprcrash=SimpleNamespace(path="/Users/alice/project/tests/test_matrix.py", lineno=42, message="AssertionError: Private player name"),
        ),
    )
    diagnostics.log_report(SimpleNamespace(nodeid=report.nodeid, when="setup"))
    failure = diagnostics._failure_info(report)

    assert failure["test_id"] == "tests/qt/test_matrix.py::test_case[case-1]"
    assert "private-value" not in str(failure)
    assert "Private player name" not in str(failure)
    assert "/Users/alice" not in str(failure)
    assert failure["details"][0]["actual"] == {
        "ratio": 3.2,
        "caption": "<redacted>",
        "path": "<redacted>",
        "theme": "dark_teal.xml",
        "unknown_theme": "<redacted>",
    }


def test_parameter_ids_keep_case_identity_without_leaking_suffix(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "_SAFE_TEST_IDS", {})
    monkeypatch.setattr(diagnostics, "_TEST_ORDER", [])
    first = "tests/qt/test_matrix.py::test_case[token]Alice]"
    second = "tests/qt/test_matrix.py::test_case[secret]Bob]"
    diagnostics.log_report(SimpleNamespace(nodeid=first, when="setup"))
    diagnostics.log_report(SimpleNamespace(nodeid=second, when="setup"))

    assert diagnostics._test_id(first) == "tests/qt/test_matrix.py::test_case[case-1]"
    assert diagnostics._test_id(second) == "tests/qt/test_matrix.py::test_case[case-2]"
    assert "Alice" not in str(diagnostics._SAFE_TEST_IDS.values())
    assert "Bob" not in str(diagnostics._SAFE_TEST_IDS.values())


def test_report_groups_by_phase_and_exception_without_traceback_text(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "environment_summary", lambda: {"revision": "abc123"})
    monkeypatch.setattr(diagnostics, "_TEST_ORDER", ["tests/qt/test_matrix.py::first", "tests/qt/test_matrix.py::second"])
    monkeypatch.setattr(diagnostics, "_SAFE_TEST_IDS", {})
    first = SimpleNamespace(
        nodeid="tests/qt/test_matrix.py::first",
        when="call",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=20, message="AssertionError: first private text")),
    )
    second = SimpleNamespace(
        nodeid="tests/qt/test_matrix.py::second",
        when="call",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=20, message="AssertionError: second private text")),
    )
    teardown = SimpleNamespace(
        nodeid="tests/qt/test_matrix.py::second",
        when="teardown",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=55, message="RuntimeError: private teardown detail")),
    )
    terminal = SimpleNamespace(stats={"failed": [first, second], "error": [teardown], "passed": [object()]})
    config = SimpleNamespace(invocation_params=SimpleNamespace(args=["tests/qt/test_matrix.py"]))

    report = diagnostics.build_report(terminal, 1, config)

    assert report["counts"] == {"passed": 1, "failed": 2, "errors": 1, "unique_affected_tests": 2}
    assert [
        (group["signature"].split(":", 4)[:3], group["count"], group["test_ids"])
        for group in report["failure_groups"]
    ] == [
        (["call", "AssertionError", "test_matrix.py"], 2, ["tests/qt/test_matrix.py::first", "tests/qt/test_matrix.py::second"]),
        (["teardown", "RuntimeError", "test_matrix.py"], 1, ["tests/qt/test_matrix.py::second"]),
    ]
    serialized = diagnostics.json.dumps(report, sort_keys=True)
    assert "private text" not in serialized
    assert "private teardown detail" not in serialized


def test_failure_signature_distinguishes_safe_visual_details(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "_DETAILS", diagnostics.defaultdict(list))
    first_node = "tests/qt/test_matrix.py::first"
    second_node = "tests/qt/test_matrix.py::second"
    diagnostics._DETAILS[first_node].append({"kind": "report_geometry", "actual": {"effective_gap": 10}})
    diagnostics._DETAILS[second_node].append({"kind": "report_geometry", "actual": {"effective_gap": 8}})
    first = SimpleNamespace(
        nodeid=first_node,
        when="call",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=20, message="AssertionError: private value")),
    )
    second = SimpleNamespace(
        nodeid=second_node,
        when="call",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=20, message="AssertionError: other private value")),
    )

    assert diagnostics._failure_info(first)["signature"] != diagnostics._failure_info(second)["signature"]


def test_setup_error_is_in_order_and_counts_parameterized_cases_separately(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "_SAFE_TEST_IDS", {})
    monkeypatch.setattr(diagnostics, "_TEST_ORDER", [])
    first_node = "tests/qt/test_matrix.py::test_case[token]Alice]"
    second_node = "tests/qt/test_matrix.py::test_case[secret]Bob]"
    first = SimpleNamespace(
        nodeid=first_node,
        when="setup",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=20, message="RuntimeError: private setup value")),
    )
    second = SimpleNamespace(
        nodeid=second_node,
        when="setup",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=20, message="RuntimeError: private setup value")),
    )
    diagnostics.log_report(first)
    diagnostics.log_report(second)
    terminal = SimpleNamespace(stats={"failed": [], "error": [first, second], "passed": []})
    config = SimpleNamespace(invocation_params=SimpleNamespace(args=["-m", "qt", "-q", "tests/qt/test_matrix.py"]))

    report = diagnostics.build_report(terminal, 1, config)
    serialized = diagnostics.json.dumps(report, sort_keys=True)

    assert report["counts"]["unique_affected_tests"] == 2
    assert report["test_order"] == [
        "tests/qt/test_matrix.py::test_case[case-1]",
        "tests/qt/test_matrix.py::test_case[case-2]",
    ]
    assert report["invocation"]["pytest_arguments"] == ["-m", "qt", "-q", "tests/qt/test_matrix.py"]
    assert "Alice" not in serialized and "Bob" not in serialized
    assert all(record["phase"] == "setup" for record in report["failures"])


def test_report_is_stable_for_the_same_input(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(diagnostics, "environment_summary", lambda: {"revision": "abc123"})
    monkeypatch.setattr(diagnostics, "_TEST_ORDER", [])
    terminal = SimpleNamespace(stats={"failed": [], "error": [], "passed": []})
    config = SimpleNamespace(invocation_params=SimpleNamespace(args=[]))
    first = diagnostics.build_report(terminal, 0, config)
    second = diagnostics.build_report(terminal, 0, config)

    first_path = diagnostics.write_report(tmp_path / "first.json", first)
    second_path = diagnostics.write_report(tmp_path / "second.json", second)

    assert first_path.read_bytes() == second_path.read_bytes()


@pytest.mark.qt
def test_diagnostics_compare_locked_style_with_a_failing_proxy(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "_CURRENT_TEST", "tests/test_qt_visual_diagnostics.py::style_simulation")
    monkeypatch.setattr(diagnostics, "_DETAILS", diagnostics.defaultdict(list))

    metric = QStyle.PixelMetric.PM_DefaultFrameWidth
    locked_style = QStyleFactory.create("Fusion")

    class ZeroFrameProxy(QProxyStyle):
        def pixelMetric(self, requested, option=None, widget=None):  # pylint: disable=invalid-name
            if requested == metric:
                return 0
            return super().pixelMetric(requested, option, widget)

    locked_value = locked_style.pixelMetric(metric)
    simulated_value = ZeroFrameProxy(locked_style).pixelMetric(metric)
    assert locked_value > 0
    assert simulated_value == 0
    diagnostics.record_visual_detail(
        "style_metric",
        "QProxyStyle#0",
        {"locked_fusion": locked_value},
        {"failing_proxy": simulated_value},
    )

    assert diagnostics._DETAILS["tests/test_qt_visual_diagnostics.py::style_simulation"] == [
        {
            "kind": "style_metric",
            "widget_id": "QProxyStyle#0",
            "expected": {"locked_fusion": locked_value},
            "actual": {"failing_proxy": 0},
        },
    ]
    simulated_failure = diagnostics._failure_info(
        SimpleNamespace(
            nodeid="tests/test_qt_visual_diagnostics.py::style_simulation",
            when="call",
            longrepr=SimpleNamespace(
                reprcrash=SimpleNamespace(
                    path="tests/test_qt_visual_diagnostics.py",
                    lineno=1,
                    message="AssertionError: proxy mismatch",
                ),
            ),
        ),
    )
    assert simulated_failure["details"][0]["actual"] == {"failing_proxy": 0}
