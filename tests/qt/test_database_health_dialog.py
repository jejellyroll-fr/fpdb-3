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

    def diagnose(path: str, *, quick: bool, cancelled: threading.Event) -> dict:
        observed.update(path=path, quick=quick, thread=threading.get_ident())
        return report

    target = tmp_path / "health.json"
    monkeypatch.setattr("fpdb_3_legacy.database_health_dialog.diagnose", diagnose)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(target), ""))

    dialog = DatabaseHealthDialog(tmp_path / "fpdb.db")
    qtbot.addWidget(dialog)
    dialog.start_check(quick=True)
    qtbot.waitUntil(dialog.export_button.isEnabled)

    assert observed["path"] == str(tmp_path / "fpdb.db")
    assert observed["quick"] is True
    assert observed["thread"] != ui_thread
    assert "Checks passed" in dialog.status.text()
    dialog.export_report()
    assert json.loads(target.read_text(encoding="utf-8")) == report


def test_health_check_can_be_cancelled_without_touching_the_database(qtbot, tmp_path, monkeypatch) -> None:
    started = threading.Event()

    def diagnose(_path: str, *, quick: bool, cancelled: threading.Event) -> dict:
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
    assert dialog.close_button.text() == "Cancel"
    dialog.reject()
    qtbot.waitUntil(dialog.progress.isHidden)

    assert "cancelled" in dialog.status.text().lower()
    assert dialog.quick_button.isEnabled()
    assert dialog.close_button.isEnabled()
