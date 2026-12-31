"""Offline All rooms selection and identity resolution."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.all_rooms import ALL_ROOMS, all_rooms_profile
from fpdb_3_legacy.Filters import Filters
from fpdb_3_legacy.native_room_totals import NativeUnit, _cash_totals, native_cash_totals, native_tourney_totals
from tests.helpers import stake_hands


def profiles():
    return {
        "Main": SimpleNamespace(links=[("PokerStars", "Player1"), ("PokerStars", "Player1")]),
        "Other": SimpleNamespace(links=[("PokerStars", "Player2")]),
    }


def test_active_profile_is_preserved_and_aliases_are_deduplicated(legacy_config, monkeypatch):
    configured = profiles()
    monkeypatch.setattr(legacy_config, "get_hero_profiles", lambda: configured)
    monkeypatch.setattr(legacy_config, "get_default_hero_profile", lambda: configured["Main"])
    assert all_rooms_profile(legacy_config).links == (("PokerStars", "Player1"),)
    assert all_rooms_profile(legacy_config, "Other").links == (("PokerStars", "Player2"),)
    assert all_rooms_profile(legacy_config).aliases_by_site() == {"PokerStars": ["Player1"]}


def test_selection_resolves_real_players_and_respects_site_filters(
    importer, fresh_db, legacy_config, tmp_path, monkeypatch
):
    stake_hands.import_hands(importer, tmp_path, stake_hands.cash_hand(1, "nl", "0.01", "0.02"))
    configured = profiles()
    monkeypatch.setattr(legacy_config, "get_hero_profiles", lambda: configured)
    monkeypatch.setattr(legacy_config, "get_default_hero_profile", lambda: configured["Main"])

    class Selection:
        get_selected_hero_profile = Filters.get_selected_hero_profile
        get_selected_players = Filters.get_selected_players

        def _hero_selection(self):
            return self.selection, ""

        def _offered_site(self, site):
            return site

        def __init__(self):
            self.conf, self.db = legacy_config, fresh_db
            self.cbSites, self.sites = {"PokerStars": True}, ["PokerStars"]  # pylint: disable=invalid-name
            self.selection = None

        def getSites(self):  # pylint: disable=invalid-name
            return self.sites

    selection = Selection()
    selection.selection = ("profile", "Other")
    assert selection.get_selected_hero_profile() is configured["Other"]
    selection.selection = ALL_ROOMS
    pairs = selection.get_selected_players()
    assert len(pairs) == 1
    assert fresh_db.get_player_identity(pairs[0][1]) == ("PokerStars.COM", "Player2")
    selection.sites = []
    assert not selection.get_selected_players()
    selection.selection = ("profile", "Main")
    selection.get_selected_hero_profile()
    selection.selection = ALL_ROOMS
    selection.sites = ["PokerStars"]
    pairs = selection.get_selected_players()
    assert len(pairs) == 1
    assert fresh_db.get_player_identity(pairs[0][1]) == ("PokerStars.COM", "Player1")


def test_native_units_and_weighted_bb_are_separate():
    rows = [
        ("A", "USD", "holdem", "nl", 100, 6, 2, 2, 100),
        ("B", "USD", "holdem", "nl", 200, 6, 1, 1, 100),
        ("C", "EUR", "holdem", "nl", 100, 6, 1, 1, -50),
        ("SealsWithClubs", "USD", "holdem", "nl", 100, 6, 1, 1, 100),
        ("D", "play", "holdem", "nl", 100, 6, 1, 0, None),
    ]
    totals = _cash_totals(rows, {("nl", 100), ("nl", 200)}, {"holdem"}, {"USD", "EUR", "play"}, {})
    assert totals[NativeUnit("cash", "USD")].amount == 200
    assert totals[NativeUnit("cash", "USD")].bb_per_100 == Decimal(50)
    assert totals[NativeUnit("cash", "EUR")].amount == -50
    assert totals[NativeUnit("cash", "USD", "SwC")].amount == 100
    assert totals[NativeUnit("cash", "play")].unknown == 1
    assert totals[NativeUnit("cash", "play")].bb_per_100 is None


def test_native_cash_reads_only_selected_players_and_stakes(importer, fresh_db, tmp_path):
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        stake_hands.cash_hand(2, "nl", "0.05", "0.10"),
    )
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Players WHERE name = 'Player1'")
    player = cursor.fetchone()[0]
    cursor.execute(
        "SELECT hp.totalProfit FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId "
        "JOIN Gametypes g ON g.id = h.gametypeId WHERE hp.playerId = ? AND g.bigBlind = 2",
        (player,),
    )
    expected = [row[0] for row in cursor.fetchall()]
    totals = native_cash_totals(fresh_db, [player, player], ("2000-01-01", "2100-01-01"), ["2nl"], ["holdem"], ["USD"])
    total = totals[NativeUnit("cash", "USD")]
    assert (total.count, total.amount) == (len(expected), sum(expected))
    assert total.bb_per_100 == Decimal(100 * sum(expected)) / (2 * len(expected))
    assert not native_cash_totals(fresh_db, [], ("2000-01-01", "2100-01-01"), ["2nl"], ["holdem"], ["USD"])


def test_native_tourney_counts_reentries_once_and_separates_unknown(importer, fresh_db, tmp_path):
    summary = tmp_path / "summary.txt"
    summary.write_text(
        "Tournament #900000034, Daily, Hold'em No Limit\n"
        "Buy-in: $10+$1\n10 Players\nTournament started 2026/01/15 21:00:00\n"
        "2nd : Hero, $30.00\nYou finished in 2nd place.\n"
        "You made 2 re-entries and received a total of $30.00.\n",
        encoding="utf-8",
    )
    assert importer.addImportFile(str(summary), "auto")
    assert importer.runImport()[4] == 0
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Players WHERE name = 'Hero'")
    player = cursor.fetchone()[0]
    cursor.execute("SELECT entryId, winnings FROM TourneysPlayers WHERE playerId = ?", (player,))
    assert sorted(tuple(row) for row in cursor.fetchall()) == [(1, 3000), (2, 0), (3, 0)]
    dates = ("2000-01-01", "2100-01-01")
    total = native_tourney_totals(fresh_db, [player, player], dates)[NativeUnit("tournament", "USD")]
    assert (total.count, total.amount, total.unknown) == (1, -300, 0)
    assert not native_tourney_totals(fresh_db, [player], dates, categories=set())
    cursor.execute("UPDATE TourneysPlayers SET winningsCurrency = 'EUR' WHERE winnings > 0")
    fresh_db.commit()
    total = native_tourney_totals(fresh_db, [player], dates)[NativeUnit("tournament", "USD")]
    assert (total.count, total.amount, total.unknown) == (1, 0, 1)


def test_no_profile_uses_configured_room_aliases():
    config = SimpleNamespace(
        get_hero_profiles=lambda: {},
        get_default_hero_profile=lambda: None,
        get_supported_sites=lambda: ["A", "B"],
        get_hero_aliases=lambda site: ["One", "One"] if site == "A" else ["Two"],
    )
    assert all_rooms_profile(config).links == (("A", "One"), ("B", "Two"))


@pytest.mark.qt
def test_native_dialog_shows_separate_units(qtbot, monkeypatch):
    from PySide6.QtWidgets import QDialog, QTableWidget, QWidget

    from fpdb_3_legacy import native_room_totals_dialog as dialog
    from fpdb_3_legacy.native_room_totals import NativeTotal

    parent = QWidget()
    parent.end_read_transaction = lambda: None
    qtbot.addWidget(parent)
    monkeypatch.setattr(
        dialog,
        "_selected_totals",
        lambda _filters: {
            NativeUnit("cash", "USD"): NativeTotal(amount=120, count=2),
            NativeUnit("cash", "EUR"): NativeTotal(count=1, unknown=1),
        },
    )
    seen = []

    def inspect(window):
        table = window.findChild(QTableWidget)
        seen.extend((table.item(i, 1).text(), table.item(i, 5).text()) for i in range(table.rowCount()))
        return 0

    monkeypatch.setattr(QDialog, "exec", inspect)
    dialog.show_native_totals(parent)
    assert seen == [("EUR", ""), ("USD", "1.20")]


def test_unknown_tournament_buyin_is_preserved(monkeypatch):
    from fpdb_3_legacy import native_room_totals_dialog as dialog
    from fpdb_3_legacy.filter_options import UNKNOWN_BUYIN_KEY

    calls = []
    monkeypatch.setattr(dialog, "native_tourney_totals", lambda *args: calls.append(args) or {})
    filters = SimpleNamespace(
        get_selected_players=lambda: [(1, 2)],
        getDates=lambda: ("2026-01-01", "2026-12-31"),
        display={},
        cbTourneyCat=False,
        cbTourneyLim=False,
        cbTourneyBuyin=True,
        getTourneyBuyin=lambda: [UNKNOWN_BUYIN_KEY, "100,20,USD"],
        cbTourney=False,
        getTourneyFormat=lambda: "all",
        getSeats=lambda: {},
        db=None,
    )
    assert not dialog._selected_totals(filters)
    assert calls[0][5] == {(None, None, None), (100, 20, "USD")}


@pytest.mark.parametrize("fails", [False, True])
def test_native_dialog_releases_read_transaction_before_display(monkeypatch, fails):
    from fpdb_3_legacy import native_room_totals_dialog as dialog

    events = []
    filters = SimpleNamespace(end_read_transaction=lambda: events.append("release"))

    def load(_filters):
        events.append("load")
        if fails:
            raise RuntimeError("query failed")
        return {}

    def warning(*_args):
        events.append("warning")

    class StopBeforeDialog(Exception):
        pass

    def open_dialog(*_args):
        events.append("dialog")
        raise StopBeforeDialog

    monkeypatch.setattr(dialog, "_selected_totals", load)
    monkeypatch.setattr(dialog.QMessageBox, "warning", warning)
    monkeypatch.setattr(dialog, "QDialog", open_dialog)
    if fails:
        dialog.show_native_totals(filters)
    else:
        with pytest.raises(StopBeforeDialog):
            dialog.show_native_totals(filters)
    assert events == ["load", "release", "warning" if fails else "dialog"]
