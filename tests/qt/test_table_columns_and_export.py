"""Copy/CSV on the hand viewers and ring stats, and column layouts that persist (#944)."""

# pylint: disable=protected-access,redefined-outer-name  # the viewers' layout objects; pytest fixtures

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QKeySequence, QStandardItem, QStandardItemModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QTableView, QWidget

from fpdb_3_legacy.table_columns import ColumnLayout
from fpdb_3_legacy.table_export import table_text

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class _Layouts:
    """Config.get/set_table_layout in memory, through JSON like the real ones."""

    def __init__(self) -> None:
        self.saved: dict[str, str] = {}

    def get_table_layout(self, name: str) -> dict[str, Any] | None:
        return json.loads(self.saved[name]) if name in self.saved else None

    def set_table_layout(self, name: str, layout: dict[str, Any] | None) -> None:
        if layout:
            self.saved[name] = json.dumps(layout)
        else:
            self.saved.pop(name, None)


def _table(qtbot, headers: list[str], rows: int = 2) -> QTableView:
    model = QStandardItemModel(0, len(headers))
    model.setHorizontalHeaderLabels(headers)
    for row in range(rows):
        model.appendRow([QStandardItem(f"{header}{row}") for header in headers])
    view = QTableView()
    view.setModel(model)
    qtbot.addWidget(view)
    view.show()
    return view


def _header_order(view: QTableView) -> list[str]:
    header = view.horizontalHeader()
    model = view.model()
    return [str(model.headerData(header.logicalIndex(v), Qt.Orientation.Horizontal)) for v in range(header.count())]


def _user_moves(view: QTableView, logical: int, to_visual: int) -> None:
    header = view.horizontalHeader()
    header.moveSection(header.visualIndex(logical), to_visual)


# --------------------------------------------------------------------------- #
# ColumnLayout                                                                 #
# --------------------------------------------------------------------------- #
def test_a_moved_and_resized_column_is_back_after_a_restart(qtbot) -> None:
    layouts = _Layouts()
    view = _table(qtbot, ["Date", "Won", "Net"])
    columns = ColumnLayout(view, "test", layouts)

    _user_moves(view, 2, 0)  # Net first
    view.horizontalHeader().resizeSection(1, 155)  # Won wider
    columns.save()  # what the debounce timer does once the drag stops

    restarted = _table(qtbot, ["Date", "Won", "Net"])
    ColumnLayout(restarted, "test", layouts).restore()

    assert _header_order(restarted) == ["Net", "Date", "Won"]
    assert restarted.horizontalHeader().sectionSize(1) == 155


def test_a_drag_is_saved_once_it_stops(qtbot) -> None:
    layouts = _Layouts()
    view = _table(qtbot, ["Date", "Won", "Net"])
    ColumnLayout(view, "test", layouts)

    for width in (90, 110, 130):
        view.horizontalHeader().resizeSection(0, width)
    assert "test" not in layouts.saved

    qtbot.waitUntil(lambda: "test" in layouts.saved, timeout=2000)
    assert layouts.get_table_layout("test") == {"widths": {"Date": 130}}


def test_fitting_to_contents_keeps_the_widths_the_user_chose(qtbot) -> None:
    view = _table(qtbot, ["Date", "Won", "Net"])
    columns = ColumnLayout(view, "test", _Layouts())
    view.horizontalHeader().resizeSection(1, 240)

    columns.fit()  # a new page of hands

    assert view.horizontalHeader().sectionSize(1) == 240


def test_the_code_sizing_columns_is_not_saved(qtbot) -> None:
    layouts = _Layouts()
    view = _table(qtbot, ["Date", "Won", "Net"])
    columns = ColumnLayout(view, "test", layouts)

    columns.fit()
    view.setColumnHidden(1, True)
    view.setColumnHidden(1, False)
    columns.save()

    assert "test" not in layouts.saved


def test_a_layout_from_an_older_column_set_keeps_its_columns_in_place(qtbot) -> None:
    """A new version adds "Splash": the saved columns keep their order, Splash goes after."""
    layouts = _Layouts()
    layouts.set_table_layout("test", {"order": ["Net", "Date", "Won", "Gone"], "widths": {"Won": 140, "Gone": 50}})

    view = _table(qtbot, ["Date", "Won", "Net", "Splash"])
    ColumnLayout(view, "test", layouts).restore()

    assert _header_order(view) == ["Net", "Date", "Won", "Splash"]
    assert view.horizontalHeader().sectionSize(1) == 140


def test_reset_columns_restores_the_default_and_forgets_the_layout(qtbot) -> None:
    layouts = _Layouts()
    view = _table(qtbot, ["Date", "Won", "Net"])
    columns = ColumnLayout(view, "test", layouts)
    _user_moves(view, 2, 0)
    view.horizontalHeader().resizeSection(1, 300)
    columns.save()

    columns.reset()

    assert _header_order(view) == ["Date", "Won", "Net"]
    assert view.horizontalHeader().sectionSize(1) != 300
    assert "test" not in layouts.saved


def test_fit_columns_to_contents_forgets_the_widths(qtbot) -> None:
    layouts = _Layouts()
    view = _table(qtbot, ["Date", "Won", "Net"])
    columns = ColumnLayout(view, "test", layouts)
    _user_moves(view, 2, 0)
    view.horizontalHeader().resizeSection(1, 300)
    columns.save()

    columns.forget_widths()

    assert layouts.get_table_layout("test") == {"order": ["Net", "Date", "Won"]}
    assert view.horizontalHeader().sectionSize(1) != 300


def test_copy_follows_the_displayed_order_and_skips_hidden_columns(qtbot) -> None:
    view = _table(qtbot, ["Date", "Won", "Net"], rows=1)
    ColumnLayout(view, "test", _Layouts())
    _user_moves(view, 2, 0)
    view.setColumnHidden(1, True)

    assert table_text(view, include_headers=True, whole_table=True) == "Net\tDate\nNet0\tDate0\n"


# --------------------------------------------------------------------------- #
# The cash and tournament Hand Viewers                                          #
# --------------------------------------------------------------------------- #
class _RecordingMenu(QMenu):
    opened: list[list[str]] = []

    def exec(self, *_args: Any) -> None:  # type: ignore[override]
        _RecordingMenu.opened.append([action.text() for action in self.actions() if not action.isSeparator()])


class _FakeFilters(QWidget):
    def build_sidebar(self, *_args, **_kwargs) -> QWidget:
        return QWidget()

    def create_active_bar(self, *_args, **_kwargs) -> QWidget:
        return QWidget()

    def __getattr__(self, name: str) -> Any:
        return lambda *_args, **_kwargs: None


def _hand(**overrides) -> SimpleNamespace:
    hand = SimpleNamespace(
        hero="alice",
        sitename="PokerStars",
        collectees={"alice": Decimal("1185.00")},
        net_collected={"alice": Decimal("685.00")},
        pot=SimpleNamespace(committed={"alice": Decimal("500.00")}),
        players=[(1, "alice", 100), (2, "bob", 100)],
        totalpot=Decimal("1250.00"),
        rake=Decimal("2.50"),
        handid="123456789",
        gametype={"base": "hold", "category": "holdem", "currency": "USD", "type": "ring"},
        board={"FLOP": ["As", "Kd", "2c"], "TURN": ["3h"], "RIVER": ["4s"]},
        actionStreets=["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"],
        showdownStrings={},
        startTime=None,
        runItTimes=0,
        bombPot=False,
        cashedOut=False,
        shown=set(),
        actions={"PREFLOP": [], "FLOP": [], "TURN": [], "RIVER": []},
        writeHand=lambda _out: None,
        get_player_position=lambda _hero: "B",
        get_actions_short=lambda *_args: "R",
        get_actions_short_streets=lambda *_args: "C",
        getStakesAsString=lambda: "$5/$10",
        join_holecards=lambda _hero, street=None: "Ah Kh",
        calculate_net_collected=lambda: None,
    )
    for key, value in overrides.items():
        setattr(hand, key, value)
    return hand


@pytest.fixture
def layouts() -> _Layouts:
    return _Layouts()


@pytest.fixture
def cash_viewer(qtbot, layouts):
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    conf = MagicMock()
    conf.get_hand_viewer_preferences.return_value = (100, None)
    conf.get_table_layout = layouts.get_table_layout
    conf.set_table_layout = layouts.set_table_layout
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        widget = GuiHandViewer(conf, MagicMock(), None)
    qtbot.addWidget(widget)
    widget.filters = MagicMock()
    widget.filters.getCards.return_value = {}
    widget.addHandRow(42, _hand())
    widget.show()
    return widget


@pytest.fixture
def tourney_viewer(qtbot, layouts):
    from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

    conf = MagicMock()
    conf.get_table_layout = layouts.get_table_layout
    conf.set_table_layout = layouts.set_table_layout
    with (
        patch("fpdb_3_legacy.GuiTourHandViewer.Database.Database", return_value=MagicMock()),
        patch("fpdb_3_legacy.GuiTourHandViewer.Filters.Filters", side_effect=lambda *_a, **_k: _FakeFilters()),
    ):
        widget = TourHandViewer(conf, MagicMock(), None)
    qtbot.addWidget(widget)
    widget.filters = SimpleNamespace(get_hero_for_site=lambda *_args: "alice", getCards=dict)
    widget.addHandRow(42, _hand())
    widget.show()
    return widget


def _copied_columns(viewer, *names: str) -> dict[str, str]:
    """The whole table as copied with headers, read back by header text."""
    lines = table_text(viewer.view, include_headers=True, whole_table=True).splitlines()
    header, row = lines[0].split("\t"), lines[1].split("\t")
    labels = {name: str(viewer.model.headerData(viewer.colnum[name], Qt.Orientation.Horizontal)) for name in names}
    return {name: row[header.index(label)] for name, label in labels.items() if label in header}


@pytest.mark.parametrize("fixture", ["cash_viewer", "tourney_viewer"])
def test_cards_copy_as_text_and_money_as_the_number(fixture, request) -> None:
    viewer = request.getfixturevalue(fixture)

    copied = _copied_columns(viewer, "Street0", "Street1-4", "Won", "Bet", "Total Pot")

    assert copied["Street0"] == "AhKh"
    assert copied["Street1-4"] == "AsKd2c3h4s"
    assert copied["Won"] == "1185"
    assert copied["Bet"] == "500"
    assert copied["Total Pot"] == "1250"


def test_the_cash_viewer_copies_only_the_shown_columns_in_their_order(cash_viewer) -> None:
    cash_viewer._set_column_visible("Flags", False)
    _user_moves(cash_viewer.view, cash_viewer.colnum["Net"], 0)

    header = table_text(cash_viewer.view, include_headers=True, whole_table=True).splitlines()[0].split("\t")

    assert header[0] == "Net"
    assert "Flags" not in header


@pytest.mark.parametrize("fixture", ["cash_viewer", "tourney_viewer"])
def test_ctrl_c_copies_the_selected_row(fixture, request, qtbot) -> None:
    viewer = request.getfixturevalue(fixture)
    QApplication.clipboard().clear()
    viewer.view.selectRow(0)
    viewer.view.setFocus()
    qtbot.waitUntil(viewer.view.hasFocus, timeout=2000)

    QTest.keySequence(viewer.view, QKeySequence(QKeySequence.StandardKey.Copy))

    assert "AhKh" in QApplication.clipboard().text()


@pytest.mark.parametrize(
    ("fixture", "module"),
    [("cash_viewer", "fpdb_3_legacy.GuiHandViewer"), ("tourney_viewer", "fpdb_3_legacy.GuiTourHandViewer")],
)
@pytest.mark.parametrize("on_a_row", [True, False])
def test_the_hand_menu_offers_copy_and_csv(fixture, module, on_a_row, request, monkeypatch) -> None:
    viewer = request.getfixturevalue(fixture)
    monkeypatch.setattr(f"{module}.QMenu", _RecordingMenu)
    monkeypatch.setattr(viewer, "hands", {42: MagicMock(name="hand 42")}, raising=False)
    _RecordingMenu.opened = []
    if on_a_row:
        viewer.view.selectRow(0)
    else:
        viewer.view.setCurrentIndex(viewer.view.model().index(-1, -1))
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(640, 360))

    QApplication.sendEvent(viewer.view.viewport(), event)

    assert len(_RecordingMenu.opened) == 1
    texts = _RecordingMenu.opened[0]
    assert ("Copy hand history" in texts) is on_a_row
    assert "Copy entire table with headers" in texts
    assert "Export displayed values as CSV…" in texts


@pytest.mark.parametrize(
    ("fixture", "name"), [("cash_viewer", "hand_viewer"), ("tourney_viewer", "tourney_hand_viewer")]
)
def test_each_viewer_saves_its_layout_under_its_own_name(fixture, name, request, layouts) -> None:
    viewer = request.getfixturevalue(fixture)

    _user_moves(viewer.view, viewer.colnum["Net"], 0)
    viewer._columns.save()

    assert layouts.get_table_layout(name)["order"][0] == "Net"


@pytest.mark.parametrize(
    ("fixture", "first"),
    [
        ("cash_viewer", ["Date", "Stakes", "Pos", "Street0", "Net", "Flags", "Annotations", "Players"]),
        ("tourney_viewer", ["Stakes", "Annotations", "Pos", "Street0", "Net", "Game", "Players"]),
    ],
)
def test_each_viewer_opens_on_the_hand_and_its_result(fixture, first, request, layouts) -> None:
    """At half width the last columns scroll away, so the result is not one of them (#1378)."""
    viewer = request.getfixturevalue(fixture)
    header = viewer.view.horizontalHeader()

    def shown() -> list[str]:
        return [viewer.column_keys[header.logicalIndex(visual)] for visual in range(header.count())]

    opened = shown()
    assert opened[: len(first)] == first
    assert sorted(opened) == sorted(viewer.column_keys)
    viewer._columns.save()
    assert not (layouts.get_table_layout(viewer._columns.name) or {}).get("order"), "the default is not a choice"

    _user_moves(viewer.view, viewer.colnum["Rake"], 0)
    viewer._columns.reset()
    assert shown() == opened


def test_an_order_the_user_saved_wins_over_the_default(qtbot) -> None:
    layouts = _Layouts()
    layouts.set_table_layout("test", {"order": ["Won", "Net", "Date"]})
    view = _table(qtbot, ["Date", "Won", "Net"])

    ColumnLayout(view, "test", layouts, default_order=["Net"]).restore()

    assert _header_order(view) == ["Won", "Net", "Date"]


def test_width_only_layout_keeps_previous_default_order(qtbot) -> None:
    layouts = _Layouts()
    layouts.set_table_layout("test", {"widths": {"Won": 150}})
    view = _table(qtbot, ["Date", "Won", "Net"])

    columns = ColumnLayout(view, "test", layouts, default_order=["Net"], previous_default_order=["Won"])
    columns.restore()
    assert _header_order(view) == ["Won", "Date", "Net"]
    columns.reset()
    assert _header_order(view) == ["Net", "Date", "Won"]


def test_resizing_a_new_layout_saves_the_visible_order(qtbot) -> None:
    layouts = _Layouts()
    view = _table(qtbot, ["Date", "Won", "Net"])
    columns = ColumnLayout(view, "test", layouts, default_order=["Net"], previous_default_order=["Won"])
    columns.restore()
    view.horizontalHeader().resizeSection(0, 150)
    columns.save()

    saved = layouts.get_table_layout("test")
    assert saved is not None
    assert saved["order"] == ["Net", "Date", "Won"]


def test_tournament_widths_only_layout_keeps_its_previous_order(layouts, request) -> None:
    layouts.set_table_layout("tourney_hand_viewer", {"widths": {"Stakes": 150}})
    viewer = request.getfixturevalue("tourney_viewer")
    header = viewer.view.horizontalHeader()
    shown = [viewer.column_keys[header.logicalIndex(i)] for i in range(header.count())]

    assert shown[:4] == ["Stakes", "Pos", "Street0", "Net"]
    assert shown[4:] == [key for key in viewer.column_keys if key not in shown[:4]]


def test_tournament_default_shows_game_next_to_the_hand_result(tourney_viewer) -> None:
    """Mixed tournaments need the game visible alongside cards and net at half width (#1378)."""
    header = tourney_viewer.view.horizontalHeader()
    first = [tourney_viewer.column_keys[header.logicalIndex(i)] for i in range(6)]
    assert first == ["Stakes", "Annotations", "Pos", "Street0", "Net", "Game"]


def test_the_cash_layout_survives_a_new_page_and_a_restart(cash_viewer, qtbot) -> None:
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    header = cash_viewer.view.horizontalHeader()
    _user_moves(cash_viewer.view, cash_viewer.colnum["Net"], 0)
    header.resizeSection(cash_viewer.colnum["Stakes"], 222)
    cash_viewer._columns.save()

    cash_viewer._fit_columns()  # what every page load does
    assert header.sectionSize(cash_viewer.colnum["Stakes"]) == 222

    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        restarted = GuiHandViewer(cash_viewer.config, MagicMock(), None)
    qtbot.addWidget(restarted)
    restarted_header = restarted.view.horizontalHeader()
    assert restarted_header.logicalIndex(0) == restarted.colnum["Net"]
    assert restarted_header.sectionSize(restarted.colnum["Stakes"]) == 222


# --------------------------------------------------------------------------- #
# Ring Player Stats                                                            #
# --------------------------------------------------------------------------- #
def _stats_model(aliases: list[str]) -> QStandardItemModel:
    model = QStandardItemModel(1, len(aliases))
    for column, alias in enumerate(aliases):
        item = QStandardItem(alias.upper())
        item.setData(alias, Qt.ItemDataRole.UserRole + 10)
        model.setHorizontalHeaderItem(column, item)
        model.setItem(0, column, QStandardItem("1"))
    return model


def test_ring_stats_keep_their_layout_across_refreshes(qtbot, layouts) -> None:
    from fpdb_3_legacy.ring_stats.views.table_view import StatsTableView

    view = StatsTableView(config=layouts)
    qtbot.addWidget(view)
    view.set_summary_model(_stats_model(["game", "n", "vpip", "pfr"]))
    _user_moves(view.summary_table, 3, 0)  # PFR first
    view.summary_table.horizontalHeader().resizeSection(2, 180)
    view.summary_columns.save()

    view.set_summary_model(_stats_model(["game", "n", "vpip", "pfr", "rfi"]))  # Refresh, one more stat

    assert _header_order(view.summary_table) == ["PFR", "GAME", "N", "VPIP", "RFI"]
    assert view.summary_table.horizontalHeader().sectionSize(2) == 180
    assert layouts.get_table_layout("ring_stats_summary")["order"] == ["pfr", "game", "n", "vpip"]
    assert layouts.get_table_layout("ring_stats_hands") is None
