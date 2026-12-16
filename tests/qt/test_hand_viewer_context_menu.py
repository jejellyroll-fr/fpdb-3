"""Right-clicking a hand opens its menu, in the cash and the tournament Hand Viewer (#938).

Both viewers placed the menu with ``event.globalPosition()``. A QContextMenuEvent has
``globalPos()`` only, so the override raised, Qt swallowed it and no menu appeared. The
events here are real QContextMenuEvents sent through Qt to the table's viewport, the way
a right click arrives; only ``QMenu.exec`` is replaced, so nothing blocks the suite.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent, QStandardItem
from PySide6.QtWidgets import QApplication, QMenu, QWidget

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

HAND_ID = 4242


class _RecordingMenu(QMenu):
    """A QMenu whose exec() records where it was asked to open instead of blocking."""

    opened: list[tuple[QPoint, list[str]]] = []

    def exec(self, *args: Any) -> None:  # type: ignore[override]
        position = args[0] if args else self.pos()
        texts = [action.text() for action in self.actions() if not action.isSeparator()]
        _RecordingMenu.opened.append((QPoint(position), texts))


def _app() -> None:
    if QApplication.instance() is None:
        QApplication([])


def _add_hand_row(widget: Any, hand_id: int) -> None:
    row = [QStandardItem("") for _column in range(len(widget.colnum))]
    row[widget.colnum["HandId"]] = QStandardItem(str(hand_id))
    widget.model.appendRow(row)


class _FakeFilters(QWidget):
    """The filter sidebar the tournament viewer puts in a QScrollArea: a real widget."""

    def build_sidebar(self, *_args, **_kwargs) -> QWidget:
        return QWidget()

    def create_active_bar(self, *_args, **_kwargs) -> QWidget:
        return QWidget()

    def __getattr__(self, name: str) -> Any:
        # registerButton1Name, registerButton1Callback, registerCardsCallback, ...
        return lambda *_args, **_kwargs: None


@pytest.fixture
def cash_viewer(monkeypatch):
    _app()
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    conf = MagicMock()
    conf.get_db_parameters.return_value = {"db-backend": "sqlite", "db-server": "sqlite", "db-database": ":memory:"}
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        widget = GuiHandViewer(conf, MagicMock(), None)
    widget.filters = MagicMock()
    widget.filters.getCards.return_value = {}
    widget.importhand = lambda hand_id: MagicMock(name=f"hand {hand_id}")
    monkeypatch.setattr(widget, "addHandRow", lambda hand_id, _hand: _add_hand_row(widget, hand_id))
    widget.reload_hands([HAND_ID])
    yield widget
    widget.deleteLater()


@pytest.fixture
def tourney_viewer(monkeypatch):
    _app()
    from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

    with (
        patch("fpdb_3_legacy.GuiTourHandViewer.Database.Database", return_value=MagicMock()),
        patch("fpdb_3_legacy.GuiTourHandViewer.Filters.Filters", side_effect=lambda *_a, **_k: _FakeFilters()),
    ):
        widget = TourHandViewer(MagicMock(), MagicMock(), None)
    widget.importhand = lambda hand_id: MagicMock(name=f"hand {hand_id}")
    monkeypatch.setattr(widget, "addHandRow", lambda hand_id, _hand: _add_hand_row(widget, hand_id))
    widget.reload_hands([HAND_ID])
    yield widget
    widget.deleteLater()


def _right_click_first_row(widget: Any, monkeypatch: pytest.MonkeyPatch, module: str) -> list:
    monkeypatch.setattr(f"{module}.QMenu", _RecordingMenu)
    _RecordingMenu.opened = []
    widget.view.selectRow(0)
    local = widget.view.visualRect(widget.view.model().index(0, 0)).center()
    global_pos = QPoint(640, 360)
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, local, global_pos)
    QApplication.sendEvent(widget.view.viewport(), event)
    return _RecordingMenu.opened


@pytest.mark.parametrize(
    ("fixture", "module"),
    [
        ("cash_viewer", "fpdb_3_legacy.GuiHandViewer"),
        ("tourney_viewer", "fpdb_3_legacy.GuiTourHandViewer"),
    ],
)
def test_right_click_opens_the_hand_menu_at_the_cursor(fixture, module, request, monkeypatch) -> None:
    widget = request.getfixturevalue(fixture)

    opened = _right_click_first_row(widget, monkeypatch, module)

    assert len(opened) == 1, "the context menu was not opened"
    position, texts = opened[0]
    assert position == QPoint(640, 360)
    assert "Copy hand history" in texts
