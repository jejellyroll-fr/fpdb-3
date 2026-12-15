"""Ring Player Stats from a real refresh: the starting-hand grid (#971), the stake filter
(#972) and the "Filters" dialog."""

import shutil
from pathlib import Path

import pyqtgraph as pg
import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog

from fpdb_3_legacy import Card, gui_empty_state
from fpdb_3_legacy.ring_stats import GuiRingPlayerStats
from tests.helpers import stake_hands

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def legacy_config(tmp_path):
    """A copy of the configuration: the screen saves its layout, and the hero is set here."""
    from fpdb_3_legacy.Configuration import Config

    copy = tmp_path / "HUD_config.xml"
    shutil.copy(ROOT / "HUD_config.xml", copy)
    config = Config(file=str(copy))
    params = config.get_db_parameters()
    database = str(tmp_path / "ring_range.sqlite3")
    params.update(
        {"db-server": "sqlite", "db-backend": 4, "db-name": database, "db-databaseName": database, "db-path": ""},
    )
    config.get_db_parameters = lambda: params
    for name, site in config.supported_sites.items():
        if name.startswith("PokerStars"):
            site.enabled = True
            site.screen_name = "Player1"
    return config


@pytest.fixture
def screen(qtbot, fresh_db, legacy_config):
    """Opens Ring Player Stats on the imported hands and refreshes it, default filters."""
    widgets = []

    def open_and_refresh() -> GuiRingPlayerStats:
        widget = GuiRingPlayerStats(legacy_config, fresh_db.sql, None)
        qtbot.addWidget(widget)
        widgets.append(widget)
        widget.refreshStats(None)
        return widget

    yield open_and_refresh
    for widget in widgets:
        widget.db.disconnect()


def holdem_hands(importer, tmp_path) -> None:
    """Two cash Hold'em hands at two stakes: NL2 and PL10."""
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        stake_hands.cash_hand(2, "pl", "0.05", "0.10"),
    )


def test_the_grid_is_filled_with_the_default_filters(importer, tmp_path, screen) -> None:
    holdem_hands(importer, tmp_path)

    tab = screen().hands_tab

    assert tab.range_matrix is not None
    # The hero holds AKs in both hands.
    assert tab.range_matrix.cell("AKs").hands == 2
    assert tab.range_matrix.total_hands == 2


def test_unchecking_a_stake_narrows_the_grid(importer, tmp_path, screen) -> None:
    holdem_hands(importer, tmp_path)
    widget = screen()

    widget.filters.cbLimits["10pl"].setChecked(False)
    widget.refreshStats(None)

    assert widget.hands_tab.range_matrix.total_hands == 1


def test_hands_without_analyzed_actions_keep_the_hand_report(importer, fresh_db, tmp_path, screen) -> None:
    holdem_hands(importer, tmp_path)
    fresh_db.get_cursor().execute("DELETE FROM HandsActions")
    fresh_db.commit()

    tab = screen().hands_tab

    assert tab.range_matrix is None
    assert tab.holdem_hand_stats
    assert "no analyzed actions" in tab.range_legend.text()


def test_omaha_in_the_selection_keeps_the_hand_report(importer, tmp_path, screen) -> None:
    stake_hands.import_hands(
        importer, tmp_path, stake_hands.cash_hand(1, "nl", "0.50", "1.00"), stake_hands.omaha_hand()
    )

    tab = screen().hands_tab

    assert tab.range_matrix is None
    assert "Hold'em games only" in tab.range_legend.text()


@pytest.mark.parametrize("limit_type", ["al", "cn", "cp"])
def test_a_stake_of_this_type_is_counted_next_to_no_limit(importer, fresh_db, tmp_path, screen, limit_type) -> None:
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        # Other cards for the hero, so each hand has its own cell in the hand report.
        stake_hands.cash_hand(2, "pl", "0.05", "0.10").replace("Ah Kh", "Ah Qh"),
    )
    # No parser writes the Cap types today, so the pot-limit hand is relabelled.
    fresh_db.get_cursor().execute(
        "UPDATE Gametypes SET limitType = ? WHERE limitType = 'pl'",
        (limit_type,),
    )
    fresh_db.commit()

    widget = screen()
    assert widget.hands_tab.range_matrix.total_hands == 2
    assert sum(stat["n"] for stat in widget.hands_tab.holdem_hand_stats.values()) == 2

    widget.filters.cbLimits["2nl"].setChecked(False)
    widget.refreshStats(None)
    assert widget.hands_tab.range_matrix.total_hands == 1
    assert sum(stat["n"] for stat in widget.hands_tab.holdem_hand_stats.values()) == 1


def test_the_hand_report_grid_adds_up_a_hand_played_at_several_stakes(importer, fresh_db, tmp_path, screen) -> None:
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        stake_hands.cash_hand(2, "nl", "0.01", "0.02"),
        stake_hands.cash_hand(3, "pl", "0.05", "0.10"),
    )
    cursor = fresh_db.get_cursor()
    # The report has one AKs row per stake: make their VPIP differ.
    cursor.execute("UPDATE HandsPlayers SET street0VPI = 0 WHERE handId IN (SELECT id FROM Hands WHERE siteHandNo = 3)")
    cursor.execute("DELETE FROM HandsActions")
    fresh_db.commit()

    tab = screen().hands_tab

    assert tab.range_matrix is None
    cell = tab.holdem_hand_stats["AKs"]
    assert cell["n"] == 3
    # The hero loses $47 in each hand.
    assert cell["net"] == pytest.approx(-141.0)
    # Two hands at 100 % and one at 0 %.
    assert cell["vpip"] == pytest.approx(200 / 3)


def test_the_hand_report_grid_counts_the_rows_the_table_leaves_out(
    importer, fresh_db, tmp_path, screen, monkeypatch
) -> None:
    monkeypatch.setattr("fpdb_3_legacy.ring_stats.controller._MAX_DETAIL_ROWS", 1)
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        stake_hands.cash_hand(2, "pl", "0.05", "0.10"),
        stake_hands.cash_hand(3, "nl", "0.50", "1.00").replace("Ah Kh", "Ah Qh"),
    )
    fresh_db.get_cursor().execute("DELETE FROM HandsActions")
    fresh_db.commit()

    stats = screen().hands_tab.holdem_hand_stats

    # AKs has one row per stake, and AQs a third row: all past the table's single one.
    assert {hand: cell["n"] for hand, cell in stats.items()} == {"AKs": 2, "AQs": 1}


def test_the_omaha_analysis_counts_the_rows_the_table_leaves_out(importer, tmp_path, screen, monkeypatch) -> None:
    monkeypatch.setattr("fpdb_3_legacy.ring_stats.controller._MAX_DETAIL_ROWS", 0)
    received = []
    monkeypatch.setattr(
        "fpdb_3_legacy.ring_stats.StartingHandsTab.update_omaha_data",
        lambda _tab, rows, _variant: received.extend(rows),
    )
    stake_hands.import_hands(importer, tmp_path, stake_hands.omaha_hand())

    screen()

    assert [row["n"] for row in received] == [1]


# The "Filters" dialog narrows what the screen reads.


def cash_hand(number: int, cards: str = "Ah Kh", table: str = "6-max") -> str:
    """The hero's NL100 cash hand with these cards, at a table of this size."""
    return stake_hands.cash_hand(number, "nl", "0.50", "1.00").replace("Ah Kh", cards).replace("6-max", table)


def shown(widget) -> dict:
    """What each part of the screen shows after its next refresh."""
    dashboard, positions = [], []
    widget.controller.dashboard_data_ready.connect(lambda stats, profit: dashboard.append((stats, profit)))
    widget.controller.position_data_ready.connect(positions.append)
    widget.refreshStats(None)
    stats, profit = dashboard[-1]
    return {
        "dashboard_hands": stats["hands"],
        # The profit curve starts at zero, then has one point per hand.
        "profit_hands": len(profit[0]) - 1,
        "positions_net": sum(position["net"] for position in positions[-1].values()),
        "hands": {hand: cell["n"] for hand, cell in widget.hands_tab.holdem_hand_stats.items()},
    }


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        (["pair"], {"QQ"}),
        (["suited"], {"AKs", "JTs"}),
        (["offsuit"], {"AKo", "T9o"}),
        (["suited_connectors"], {"AKs", "JTs"}),
        (["offsuit_connectors"], {"AKo", "T9o"}),
        # Several boxes add up.
        (["pair", "offsuit"], {"QQ", "AKo", "T9o"}),
    ],
)
def test_a_card_type_keeps_only_those_hands(importer, tmp_path, screen, kinds, expected) -> None:
    cards = ["Ah Kh", "Qs Qd", "Ah Kd", "Jh Th", "Th 9d"]
    stake_hands.import_hands(importer, tmp_path, *(cash_hand(n, held) for n, held in enumerate(cards, 1)))
    widget = screen()

    widget.cardsFilters = [Card.DATABASE_FILTERS[kind] for kind in kinds]

    seen = shown(widget)
    assert set(seen["hands"]) == expected
    assert seen["dashboard_hands"] == len(expected)
    assert seen["profit_hands"] == len(expected)


def test_a_hand_filter_narrows_every_part_of_the_screen(importer, tmp_path, screen) -> None:
    stake_hands.import_hands(importer, tmp_path, cash_hand(1), cash_hand(2, "Qs Qd", "9-max"))
    widget = screen()
    both = shown(widget)
    assert both["dashboard_hands"] == 2
    assert widget.hands_tab.range_matrix.total_hands == 2

    widget.detailFilters = [("gt.maxSeats", 7, 10)]

    seen = shown(widget)
    assert seen["dashboard_hands"] == 1
    assert seen["profit_hands"] == 1
    assert seen["positions_net"] == pytest.approx(both["positions_net"] / 2)
    assert seen["hands"] == {"QQ": 1}
    # The analyzed-actions range has no such filter, so the grid is the hand report's.
    assert widget.hands_tab.range_matrix is None
    assert "detailed filters" in widget.hands_tab.range_legend.text()

    widget.detailFilters = []

    assert shown(widget)["dashboard_hands"] == 2
    assert widget.hands_tab.range_matrix.total_hands == 2


def test_what_is_checked_in_the_dialog_reaches_the_queries(importer, tmp_path, screen, monkeypatch) -> None:
    stake_hands.import_hands(importer, tmp_path, cash_hand(1), cash_hand(2, "Qs Qd", "9-max"))
    widget = screen()

    def check_size_of_table_up_to_six(_dialog) -> int:
        _column, _label, _low, _high, checkbox, lowest, highest = widget.handtests[0]
        checkbox.setChecked(True)
        lowest.setValue(0)
        highest.setValue(6)
        return QDialog.DialogCode.Accepted.value

    monkeypatch.setattr(QDialog, "exec", check_size_of_table_up_to_six)

    widget.showDetailFilter(None)

    assert set(widget.hands_tab.holdem_hand_stats) == {"AKs"}


@pytest.mark.parametrize(
    ("detail_filters", "cards_filters"),
    [([("h.id", 0, 1)], []), ([], ["1 = 1"])],
)
def test_only_the_dialog_s_own_conditions_reach_the_query(detail_filters, cards_filters) -> None:
    from fpdb_3_legacy.ring_stats.controller import detail_filter_sql

    with pytest.raises(ValueError):
        detail_filter_sql(detail_filters, cards_filters)


@pytest.fixture
def popups(monkeypatch) -> list[str]:
    """Records the "no data" popup instead of waiting for someone to close it."""
    shown: list[str] = []
    monkeypatch.setattr(gui_empty_state.QMessageBox, "exec", lambda box: shown.append(box.text()))
    return shown


def bar_graphs(widget: GuiRingPlayerStats) -> list:
    return [item for item in widget.position_tab.canvas.getPlotItem().items if isinstance(item, pg.BarGraphItem)]


def assert_nothing_on_screen(widget: GuiRingPlayerStats) -> None:
    assert widget.table_tab.summary_table.model().rowCount() == 0
    assert widget.table_tab.hand_table.model().rowCount() == 0
    assert widget.dashboard_tab.card_hands.value_label.text() == "0"
    assert not widget.dashboard_tab.canvas.listDataItems()
    assert not widget.position_tab.poker_table.position_data
    assert not bar_graphs(widget)
    assert not widget.hands_tab.holdem_hand_stats
    assert widget.hands_tab.range_matrix is None or widget.hands_tab.range_matrix.total_hands == 0


def assert_results_on_screen(widget: GuiRingPlayerStats) -> None:
    assert widget.table_tab.summary_table.model().rowCount()
    assert widget.table_tab.hand_table.model().rowCount()
    assert widget.dashboard_tab.card_hands.value_label.text() == "2"
    assert widget.dashboard_tab.canvas.listDataItems()
    assert widget.position_tab.poker_table.position_data
    assert bar_graphs(widget)
    assert widget.hands_tab.holdem_hand_stats
    assert widget.hands_tab.range_matrix.total_hands == 2


@pytest.mark.parametrize("narrow", ["dates", "seats", "stakes"])
def test_a_refresh_that_matches_nothing_clears_every_view(importer, tmp_path, screen, popups, narrow) -> None:
    holdem_hands(importer, tmp_path)
    widget = screen()
    assert_results_on_screen(widget)

    if narrow == "dates":
        widget.filters.start_date.setDate(QDate(2090, 1, 1))
    elif narrow == "seats":
        # The hands are six-handed, and the profit query does not read this filter.
        widget.filters.sbSeats["to"].setValue(10)
        widget.filters.sbSeats["from"].setValue(9)
    else:
        for checkbox in widget.filters.cbLimits.values():
            checkbox.setChecked(False)
    widget.refreshStats(None)

    assert popups
    assert_nothing_on_screen(widget)


@pytest.mark.usefixtures("popups")
def test_the_views_fill_again_once_hands_match(importer, tmp_path, screen) -> None:
    holdem_hands(importer, tmp_path)
    widget = screen()
    start = widget.filters.start_date.date()

    widget.filters.start_date.setDate(QDate(2090, 1, 1))
    widget.refreshStats(None)
    widget.filters.start_date.setDate(start)
    widget.refreshStats(None)

    assert_results_on_screen(widget)


def test_the_all_players_group_empties_the_hand_views(importer, tmp_path, screen, popups) -> None:
    holdem_hands(importer, tmp_path)
    widget = screen()
    assert_results_on_screen(widget)

    # No hand report is queried for all players.
    widget.filters.cbGroups["allplayers"].setChecked(True)
    widget.refreshStats(None)

    assert not popups
    assert widget.table_tab.summary_table.model().rowCount()
    assert widget.table_tab.hand_table.model().rowCount() == 0
    assert not widget.hands_tab.holdem_hand_stats
    assert widget.hands_tab.range_matrix is None

    widget.filters.cbGroups["allplayers"].setChecked(False)
    widget.refreshStats(None)

    assert_results_on_screen(widget)
