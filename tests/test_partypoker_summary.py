from __future__ import annotations

import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.PartyPokerSummary import PartyPokerSummary
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from tests.helpers.analytics_golden import build_config


def _hand():
    now = datetime.datetime(2026, 7, 13, 20, 0, tzinfo=datetime.UTC)
    return SimpleNamespace(
        handText="Player Alice finished in 1 place and received €12.50 EUR",
        in_path="party-tourney.txt",
        tourNo="12345",
        tourneyName="Sunday Party",
        tablename="Sunday Party",
        buyin=1000,
        fee=100,
        buyinCurrency="EUR",
        startTime=now,
        endTime=now,
        gametype={"base": "hold", "category": "holdem", "limitType": "nl", "mix": "none"},
        maxseats=9,
        entries=2,
        prizepool=Decimal("12.50"),
        isSng=False,
        isRebuy=False,
        isAddOn=False,
        isKO=False,
        isProgressive=False,
        ranks={"Alice": 1, "Bob": 2},
        winnings={"Alice": Decimal("12.50")},
    )


def test_summary_from_hand_preserves_tournament_results() -> None:
    db = MagicMock()
    db.get_site_id.return_value = [(9,)]

    summary = PartyPokerSummary.from_hand(db, Config(), _hand())

    assert summary.tourNo == "12345"
    assert summary.entries == 2
    assert summary.prizepool == 1250
    assert summary.ranks == {"Alice": [1], "Bob": [2]}
    assert summary.winnings == {"Alice": [1250], "Bob": [None]}
    assert summary.winningsCurrency == {"Alice": ["EUR"], "Bob": [None]}


def test_hand_parser_persists_results_only_with_injected_database() -> None:
    parser = PartyPoker(Config(), autostart=False)
    parser.db = MagicMock()
    hand = _hand()

    with patch("fpdb_3_legacy.PartyPokerSummary.PartyPokerSummary.from_hand") as from_hand:
        summary = from_hand.return_value
        parser.readTourneyResults(hand)

    from_hand.assert_called_once_with(parser.db, parser.config, hand, parser.sitename)
    summary.insertOrUpdate.assert_called_once_with()


def test_placement_and_explicit_zero_remain_distinct_on_repeated_parse() -> None:
    hand = _hand()
    hand.handText = (
        "Congratulations to player Alice for winning tournament 12345\n"
        "Player Bob finished in 2 place and received €0.00 EUR\n"
        "Player Carol finished in 3.\n"
    )
    parser = PartyPoker(Config(), autostart=False)
    for _ in range(2):
        parser.readTourneyResults(hand)
        assert hand.ranks == {"Alice": 1, "Bob": 2, "Carol": 3}
        assert hand.winnings == {"Bob": Decimal("0.00")}
        summary = PartyPokerSummary.from_hand(MagicMock(), parser.config, hand)
        assert summary.winnings == {"Alice": [None], "Bob": [0], "Carol": [None]}
        assert summary.winningsCurrency == {"Alice": [None], "Bob": ["EUR"], "Carol": [None]}


def test_unknown_prize_can_be_filled_without_duplicate_entries(tmp_path) -> None:
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    try:
        hand = _hand()
        parser = PartyPoker(config, autostart=False)
        hand.handText = "Player Alice finished in 1.\nPlayer Bob finished in 2.\n"
        parser.readTourneyResults(hand)
        PartyPokerSummary.from_hand(db, config, hand).insertOrUpdate()
        hand.handText = "Player Alice finished in 1 place and received €12.50 EUR\nPlayer Bob finished in 2.\n"
        parser.readTourneyResults(hand)
        for _ in range(2):
            PartyPokerSummary.from_hand(db, config, hand).insertOrUpdate()
        rows = db.connection.execute(
            "SELECT p.name, tp.rank, tp.winnings, tp.winningsCurrency, tp.koWinnings "
            "FROM TourneysPlayers tp JOIN Players p ON p.id=tp.playerId ORDER BY p.name"
        ).fetchall()
        assert rows == [("Alice", 1, 1250, "EUR", None), ("Bob", 2, None, None, None)]
    finally:
        db.close_connection()


def test_same_name_and_tournament_number_are_scoped_to_site(tmp_path) -> None:
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    try:
        hand = _hand()
        for site in ("PartyPoker", "PokerStars"):
            PartyPokerSummary.from_hand(db, config, hand, site).insertOrUpdate()
        rows = db.connection.execute(
            "SELECT s.name, tp.winnings FROM TourneysPlayers tp "
            "JOIN Players p ON p.id=tp.playerId JOIN Sites s ON s.id=p.siteId "
            "WHERE p.name='Alice' ORDER BY s.name"
        ).fetchall()
        assert rows == [("PartyPoker", 1250), ("PokerStars", 1250)]
    finally:
        db.close_connection()


def test_unsupported_localized_and_bounty_lines_do_not_invent_awards() -> None:
    hand = _hand()
    parser = PartyPoker(Config(), autostart=False)
    hand.handText = "Alice termine à la 1re place et reçoit 12,50 EUR.\n"
    parser.readTourneyResults(hand)
    assert hand.ranks == {}
    assert hand.winnings == {}

    hand.handText = "Player Alice finished in 1.\nAlice wins €5 for eliminating Bob.\n"
    parser.readTourneyResults(hand)
    summary = PartyPokerSummary.from_hand(MagicMock(), parser.config, hand)
    assert summary.winnings == {"Alice": [None]}
    assert summary.koWinnings == {"Alice": [None]}


def test_no_result_does_not_create_a_tournament_summary() -> None:
    hand = _hand()
    hand.handText = "No tournament result in this hand.\n"
    parser = PartyPoker(Config(), autostart=False)
    parser.db = MagicMock()
    with patch("fpdb_3_legacy.PartyPokerSummary.PartyPokerSummary.from_hand") as from_hand:
        parser.readTourneyResults(hand)
    assert hand.ranks == {}
    from_hand.assert_not_called()


@pytest.mark.parametrize(("amount", "cents"), [
    ("0.00", 0), ("12,50", 1250), ("1234.56", 123456),
    ("1,234.56", 123456), ("1.234,56", 123456),
    ("1,234", None), ("1.234", None), ("12,34.56", None),
])
def test_explicit_award_separators_preserve_cents_or_remain_unknown(tmp_path, amount, cents):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    try:
        hand = _hand()
        hand.handText = f"Player Alice finished in 1 place and received €{amount} EUR\nPlayer Bob finished in 2.\n"
        parser = PartyPoker(config, autostart=False)
        parser.readTourneyResults(hand)
        assert hand.ranks == {"Alice": 1, "Bob": 2}
        summary = PartyPokerSummary.from_hand(db, config, hand)
        assert summary.winnings == {"Alice": [cents], "Bob": [None]}
        for _ in range(2):
            summary.insertOrUpdate()
        rows = db.connection.execute(
            "SELECT p.name, tp.rank, tp.winnings FROM TourneysPlayers tp "
            "JOIN Players p ON p.id=tp.playerId ORDER BY p.name"
        ).fetchall()
        assert rows == [("Alice", 1, cents), ("Bob", 2, None)]
    finally:
        db.close_connection()
