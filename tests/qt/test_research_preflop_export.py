"""Explicit preview, cancellation and local save in Research (#1280)."""

import json

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog, QInputDialog, QWidget

from fpdb_3_legacy import research_preflop_dialog as dialog_module
from fpdb_3_legacy.research_preflop_opportunities import OpportunitiesExport

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class Worker(QObject):
    finished_ok = Signal(object, int)
    failed = Signal(str, int)
    finished = Signal()

    def __init__(self, db, task, serial, parent):
        super().__init__(parent)
        self.db, self.task, self.serial = db, task, serial

    def start(self):
        pass

    def complete(self):
        self.finished_ok.emit(self.task(self.db), self.serial)
        self.finished.emit()


def test_filters_do_not_broaden_incompatible_populations():
    assert dialog_module.export_filters({"site": ["Example"]}) == {
        "site": ["Example"], "game": ["omahahi"], "limit": ["pl"], "tournament": False, "hero": True,
    }
    for filters in ({"game": ["holdem"]}, {"limit": ["nl"]}, {"tournament": True},
                    {"tournament_id": 1}, {"hero": False}):
        with pytest.raises(ValueError):
            dialog_module.export_filters(filters)


def test_preview_cancel_and_save_are_explicit(qtbot, tmp_path, monkeypatch):
    parent = QWidget()
    qtbot.addWidget(parent)
    workers, retired, calls = [], [], []

    def factory(*args):
        worker = Worker(*args)
        workers.append(worker)
        return worker

    def build(_db, filters, **options):
        calls.append((filters, options))
        return OpportunitiesExport(
            {"selection": {"method": "all_eligible"}, "coverage": {"exported_decisions": 0},
             "redactions": [], "disclosure": {}, "limitations": [], "decisions": []},
            {"content_hash": "test"},
        )

    monkeypatch.setattr(dialog_module, "build_opportunities_export", build)
    dialog = dialog_module.PreflopExportDialog(parent, object(), {"site": ["Example"]}, factory, retired.append)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.save_button.isEnabled()
    dialog.preview_button.click()
    first = workers[-1]
    dialog.cancel_button.click()
    assert not calls and retired == [first]
    # Even a late result cannot enable saving after cancellation.
    first.finished_ok.emit(build(None, {}), first.serial)
    assert not dialog.save_button.isEnabled()
    dialog.preview_button.click()
    workers[-1].complete()
    assert dialog.save_button.isEnabled()
    assert '"exported_decisions": 0' in dialog.summary.toPlainText()
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("reviewed", True))
    dialog.save_button.click()
    assert json.loads((tmp_path / "reviewed" / "opportunities.json").read_text())["decisions"] == []
    assert (tmp_path / "reviewed" / "manifest.json").is_file()
    dialog.save_button.click()
    assert "Export failed" in dialog.summary.toPlainText()


def test_real_worker_previews_applied_sqlite_population(qtbot, importer, fresh_db, tmp_path):
    import shutil
    from pathlib import Path

    from fpdb_3_legacy.GuiResearchBrowser import _QueryWorker
    from tests.helpers.declared_history import NATIVE_POKERSTARS

    fixture = Path(__file__).resolve().parents[1] / "fixtures/hands/pokerstars/review/plo_bu_unopened_6max.txt"
    source = tmp_path / fixture.name
    shutil.copy(fixture, source)
    importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    parent = QWidget()
    qtbot.addWidget(parent)
    retired = []

    def retire(worker):
        retired.append(worker)
        if worker.isRunning():
            worker.requestInterruption()

    dialog = dialog_module.PreflopExportDialog(parent, fresh_db, {"game": ["omahahi"]}, _QueryWorker, retire)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog._state.worker is None, timeout=30000)
    assert dialog._state.result is not None, dialog.summary.toPlainText()
    assert dialog._state.result.document["coverage"]["exported_decisions"] == 1
    assert dialog._state.result.document["decisions"][0]["spot"] == "bu_unopened"
    assert not list(tmp_path.glob("preflop-opportunities"))
