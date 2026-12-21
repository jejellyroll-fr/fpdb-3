"""Offscreen checks for SQLite health diagnostics in the GUI (#969)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from PySide6.QtWidgets import QFileDialog

from fpdb_3_legacy.database_health_dialog import DatabaseHealthDialog
from fpdb_3_legacy.db_health import DiagnosisCancelled

pytestmark = pytest.mark.qt


def test_health_check_runs_off_the_gui_thread_and_exports_its_report(qtbot, tmp_path, monkeypatch) -> None:
    ui_thread = threading.get_ident()
    observed: dict[str, object] = {}
    report = {"integrity": {"ok": True, "scope": "none"}, "database": "fpdb.db"}

    def diagnose(
        path: str,
        *,
        quick: bool,
        cancelled: threading.Event,
        consistent_snapshot: bool,
    ) -> dict:
        observed.update(
            path=path,
            quick=quick,
            thread=threading.get_ident(),
            cancelled=cancelled.is_set(),
            consistent_snapshot=consistent_snapshot,
        )
        return report

    target = tmp_path / "health.json"
    monkeypatch.setattr("fpdb_3_legacy.database_health_dialog.diagnose", diagnose)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(target), ""))

    dialog = DatabaseHealthDialog(tmp_path / "fpdb.db")
    qtbot.addWidget(dialog)
    dialog.start_check(quick=True)
    qtbot.waitUntil(dialog._controls.export_button.isEnabled)

    assert observed["path"] == str(tmp_path / "fpdb.db")
    assert observed["quick"] is True
    assert observed["thread"] != ui_thread
    assert observed["cancelled"] is False
    assert observed["consistent_snapshot"] is True
    assert "Checks passed" in dialog._controls.status.text()
    dialog.export_report()
    assert json.loads(target.read_text(encoding="utf-8")) == report


def test_health_check_can_be_cancelled_without_touching_the_database(qtbot, tmp_path, monkeypatch) -> None:
    started = threading.Event()

    def diagnose(
        _path: str,
        *,
        quick: bool,
        cancelled: threading.Event,
        consistent_snapshot: bool,
    ) -> dict:
        assert quick is False
        assert consistent_snapshot is True
        started.set()
        deadline = time.monotonic() + 2
        while not cancelled.wait(0.01) and time.monotonic() < deadline:
            pass
        raise DiagnosisCancelled("cancelled")

    monkeypatch.setattr("fpdb_3_legacy.database_health_dialog.diagnose", diagnose)
    dialog = DatabaseHealthDialog(tmp_path / "fpdb.db")
    qtbot.addWidget(dialog)
    dialog.start_check(quick=False)
    qtbot.waitUntil(started.is_set)
    assert dialog._controls.close_button.text() == "Cancel"
    dialog.reject()
    qtbot.waitUntil(dialog._controls.progress.isHidden)

    assert "cancelled" in dialog._controls.status.text().lower()
    assert dialog._controls.quick_button.isEnabled()
    assert dialog._controls.close_button.isEnabled()


def test_health_check_failure_shows_a_redacted_diagnostic_reference(qtbot, tmp_path) -> None:
    dialog = DatabaseHealthDialog(tmp_path / "private-database.db")
    qtbot.addWidget(dialog)
    dialog.start_check(quick=True)
    qtbot.waitUntil(dialog._controls.progress.isHidden)

    assert "Diagnostic reference:" in dialog._controls.details.toPlainText()
    assert str(tmp_path) not in dialog._controls.details.toPlainText()
