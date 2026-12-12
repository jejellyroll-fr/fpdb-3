"""Favorite hands in the Hand Viewer: the star in Flags and the context-menu toggle (#973)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent, QStandardItem
from PySide6.QtWidgets import QApplication, QMenu

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.Importer import Importer

pytestmark = pytest.mark.qt

REPO = Path(__file__).resolve().parents[2]
CASH_FILE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt"


class _RecordingMenu(QMenu):
    opened: list[list[str]] = []
    choose: str | None = None

    def exec(self, *args: Any) -> None:  # type: ignore[override]
        _RecordingMenu.opened.append([a.text() for a in self.actions() if not a.isSeparator()])
        for action in self.actions():
            if action.text() == _RecordingMenu.choose:
                action.trigger()


@pytest.fixture
def database(tmp_path: Path):
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update(
        {"db-server": "sqlite", "db-backend": 4, "db-databaseName": str(tmp_path / "fav.sqlite3"), "db-path": ""}
    )
    config.get_db_parameters = lambda: params
    schema = Database(config)
    schema.recreate_tables()
    schema.close_connection()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    importer.addImportFile(str(CASH_FILE), "auto")
    importer.runImport()
    importer.close()
    db = Database(config)
    yield db
    db.close_connection()


@pytest.fixture
def viewer(database, monkeypatch):
    if QApplication.instance() is None:
        QApplication([])
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    hand_ids = [int(r[0]) for r in cursor.fetchall()][:2]

    conf = MagicMock()
    with patch("fpdb_3_legacy.Database.Database", return_value=database):
        widget = GuiHandViewer(conf, MagicMock(), None)
    widget.filters = MagicMock()
    widget.filters.getCards.return_value = {}
    widget.importhand = lambda hand_id: MagicMock(name=f"hand {hand_id}")
    widget._hand_flags = lambda _hand: "AI SD"

    def add_row(hand_id, _hand) -> None:
        row = [QStandardItem("") for _ in range(len(widget.colnum))]
        row[widget.colnum["HandId"]] = QStandardItem(str(hand_id))
        row[widget.colnum["Flags"]] = QStandardItem(widget._flags_with_bookmark(hand_id, widget._hand_flags(None)))
        widget.model.appendRow(row)

    monkeypatch.setattr(widget, "addHandRow", add_row)
    widget.hand_ids = hand_ids  # type: ignore[attr-defined]
    yield widget
    widget.deleteLater()


def _flags(widget: Any) -> list[str]:
    col = widget.colnum["Flags"]
    return [widget.model.item(r, col).text() for r in range(widget.model.rowCount())]


def test_favorites_show_a_star_in_flags_when_the_page_loads(viewer) -> None:
    first, second = viewer.hand_ids
    HandBookmarkRepository(viewer.db).mark(second)

    assert viewer.reload_hands([first, second])

    assert _flags(viewer) == ["AI SD", "★ AI SD"]


def test_toggling_a_favorite_persists_and_updates_the_row(viewer) -> None:
    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    repo = HandBookmarkRepository(viewer.db)

    assert viewer.toggle_favorite(first) is True
    assert repo.is_marked(first)
    assert _flags(viewer) == ["★ AI SD", "AI SD"]

    assert viewer.toggle_favorite(first) is False
    assert not repo.is_marked(first)
    assert _flags(viewer) == ["AI SD", "AI SD"]


def test_the_context_menu_offers_the_matching_action(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    viewer.reload_hands([first])
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMenu", _RecordingMenu)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_share_actions", lambda *_a, **_k: None)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_review_action", lambda *_a, **_k: None)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_batch_review_action", lambda *_a, **_k: None)
    viewer.hands[first] = MagicMock()

    def right_click() -> list[str]:
        _RecordingMenu.opened = []
        viewer.view.selectRow(0)
        local = viewer.view.visualRect(viewer.view.model().index(0, 0)).center()
        QApplication.sendEvent(
            viewer.view.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, local, QPoint(5, 5))
        )
        return _RecordingMenu.opened[0]

    _RecordingMenu.choose = "Add to favorites"
    assert "Add to favorites" in right_click()
    _RecordingMenu.choose = None
    assert HandBookmarkRepository(viewer.db).is_marked(first)
    assert "Remove from favorites" in right_click()


def test_a_database_failure_leaves_the_viewer_usable(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    viewer.reload_hands([first])
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiHandViewer.HandBookmarkRepository.toggle", lambda *_a: (_ for _ in ()).throw(OSError("x"))
    )
    warned: list[Any] = []
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMessageBox.warning", lambda *a: warned.append(a))

    assert viewer.toggle_favorite(first) is None
    assert warned
    assert _flags(viewer) == ["AI SD"]
