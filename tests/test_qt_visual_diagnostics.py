"""Deterministic and privacy-safe report formatting for #1412."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QProxyStyle, QStyle, QStyleFactory

from tests.helpers import qt_visual_diagnostics as diagnostics


def test_visual_details_redact_paths_and_arbitrary_text(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "_CURRENT_TEST", "tests/qt/test_matrix.py::test_case[private-value]")
    monkeypatch.setattr(diagnostics, "_DETAILS", diagnostics.defaultdict(list))

    diagnostics.record_visual_detail(
        "contrast",
        "QLabel#2",
        {"minimum_ratio": 4.5},
        {"ratio": 3.2, "caption": "Private player name", "path": "/Users/alice/private.txt"},
    )
    report = SimpleNamespace(
        nodeid="tests/qt/test_matrix.py::test_case[private-value]",
        when="call",
        longrepr=SimpleNamespace(
            reprcrash=SimpleNamespace(path="/Users/alice/project/tests/test_matrix.py", lineno=42, message="AssertionError: Private player name"),
        ),
    )
    failure = diagnostics._failure_info(report)

    assert failure["test_id"] == "tests/qt/test_matrix.py::test_case[...]"
    assert "private-value" not in str(failure)
    assert "Private player name" not in str(failure)
    assert "/Users/alice" not in str(failure)
    assert failure["details"][0]["actual"] == {
        "ratio": 3.2,
        "caption": "<redacted>",
        "path": "<redacted>",
    }


def test_report_groups_by_phase_and_exception_without_traceback_text(monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "environment_summary", lambda: {"revision": "abc123"})
    monkeypatch.setattr(diagnostics, "_TEST_ORDER", ["tests/qt/test_matrix.py::first", "tests/qt/test_matrix.py::second"])
    first = SimpleNamespace(
        nodeid="tests/qt/test_matrix.py::first",
        when="call",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=20, message="AssertionError: first private text")),
    )
    second = SimpleNamespace(
        nodeid="tests/qt/test_matrix.py::second",
        when="call",
        longrepr=SimpleNamespace(reprcrash=SimpleNamespace(path="tests/qt/test_matrix.py", lineno=30, message="AssertionError: second private text")),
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
    assert report["failure_groups"] == [
        {
            "signature": "call:AssertionError:test_matrix.py",
            "count": 2,
            "test_ids": ["tests/qt/test_matrix.py::first", "tests/qt/test_matrix.py::second"],
        },
        {
            "signature": "teardown:RuntimeError:test_matrix.py",
            "count": 1,
            "test_ids": ["tests/qt/test_matrix.py::second"],
        },
    ]
    serialized = diagnostics.json.dumps(report, sort_keys=True)
    assert "private text" not in serialized
    assert "private teardown detail" not in serialized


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
