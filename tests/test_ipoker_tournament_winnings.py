"""Tournament prizes are paid once per event and survive a real summary write."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPokerToFpdb import iPoker
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    ("Flop/NLHE-USD-MTT-5r-201112.Sample.xml", "Hero", 8, 11392, "USD"),
    ("Stud/7-StudHi-USD-STT-5-201103.txt", "Player11", 5, 1640, "USD"),
    ("Flop/NLHE-EUR-SNG-0.50.iPoker.it.txt", "Player3", 1, 80, "EUR"),
)


@pytest.mark.parametrize("filename,hero,rank,prize,currency", CASES)
def test_native_prize_survives_summary_and_reimport(tmp_path, filename, hero, rank, prize, currency):
    config = golden.build_config(tmp_path)
    db = Database(config)
    db.recreate_tables()
    path = ROOT / "regression-test-files/tour/iPoker" / filename
    try:
        for _ in range(2):
            hands = iPoker(config, in_path=str(path), autostart=True).getProcessedHands()
            assert hands
            assert all(hand.hero_winnings == prize for hand in hands)
            assert all(hand.winnings[hero] == prize for hand in hands)
            assert all(hand.ranks[hero] == rank for hand in hands)
            cursor = db.get_cursor()
            cursor.execute(
                "SELECT tp.rank, tp.winnings, tp.winningsCurrency FROM TourneysPlayers tp "
                "JOIN Players p ON p.id=tp.playerId WHERE p.name=?",
                (hero,),
            )
            assert [tuple(row) for row in cursor.fetchall()] == [(rank, prize, currency)]
    finally:
        db.close_connection()


@pytest.mark.parametrize(
    "source,expected,unit",
    [
        ("$2,000.00", "2000.00", "USD"),
        ("2.000,00€", "2000.00", "EUR"),
        ("£0.00", "0.00", "GBP"),
        ("N/A", None, None),
        ("bad", None, None),
        (None, None, None),
    ],
)
def test_tournament_prize_evidence(tmp_path, source, expected, unit):
    from decimal import Decimal

    parser = iPoker(config=golden.build_config(tmp_path), autostart=False)
    win = f"<win>{source}</win>" if source is not None else ""
    parser.whole_file = f"<currency>USD</currency><tournamentcode>123</tournamentcode>{win}"
    data = parser._parse_tournament_data(parser.whole_file)
    assert data["hero_winnings"] == (Decimal(expected) if expected is not None else None)
    assert data["hero_winnings_currency"] == unit


def test_partial_complete_and_restart_import_does_not_multiply_prize(tmp_path):
    config = golden.build_config(tmp_path)
    db = Database(config)
    db.recreate_tables()
    source = ROOT / "regression-test-files/tour/iPoker/Flop/NLHE-USD-MTT-5r-201112.Sample.xml"
    raw = source.read_bytes()
    partial = tmp_path / "partial.xml"
    partial.write_bytes(raw.split(b"</game>", 1)[0] + b"</game></session>")
    try:
        for path in (partial, source, source):
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database = db
            importer.addImportFile(str(path), "auto")
            importer.runImport()
            reader = Database(config)
            try:
                cursor = reader.get_cursor()
                cursor.execute(
                    "SELECT tp.rank, tp.winnings, tp.winningsCurrency, COUNT(DISTINCT h.id) "
                    "FROM TourneysPlayers tp JOIN Players p ON p.id=tp.playerId "
                    "JOIN Tourneys t ON t.id=tp.tourneyId LEFT JOIN Hands h ON h.tourneyId=t.id "
                    "WHERE p.name='Hero' GROUP BY tp.id, tp.rank, tp.winnings, tp.winningsCurrency",
                )
                rows = [tuple(row) for row in cursor.fetchall()]
                assert len(rows) == 1
                assert rows[0][:3] == (8, 11392, "USD")
                if path == partial:
                    assert rows[0][3] == 1
                else:
                    # The 289 source blocks contain two repeated gamecodes.
                    # The database stores one hand per distinct gamecode.
                    assert rows[0][3] == 287
            finally:
                reader.close_connection()
    finally:
        db.close_connection()


@pytest.mark.parametrize(
    "win,expected,currency", [(b"0", 0, "EUR"), (b"N/A", None, None), (b"invalid", None, None), (None, None, None)]
)
def test_unknown_prize_is_distinct_from_zero_in_sql(tmp_path, win, expected, currency):
    config = golden.build_config(tmp_path)
    db = Database(config)
    db.recreate_tables()
    source = ROOT / "regression-test-files/tour/iPoker/Flop/NLHE-EUR-SNG-0.50.iPoker.it.txt"
    path = tmp_path / "prize.txt"
    replacement = b"" if win is None else b"<win>" + win + b"</win>"
    path.write_bytes(re.sub(rb"<win>[^<]*</win>", replacement, source.read_bytes(), count=1))
    try:
        hands = iPoker(config, in_path=str(path), autostart=True).getProcessedHands()
        assert hands and hands[0].hero_winnings == expected
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT tp.winnings, tp.winningsCurrency FROM TourneysPlayers tp "
            "JOIN Players p ON p.id=tp.playerId WHERE p.name='Player3'",
        )
        assert [tuple(row) for row in cursor.fetchall()] == [(expected, currency)]
    finally:
        db.close_connection()


def test_twister_keeps_explicit_prize_for_nonfirst_finisher(tmp_path):
    from decimal import Decimal
    from types import SimpleNamespace

    parser = iPoker(config=golden.build_config(tmp_path), autostart=False)
    parser.hero = "Hero"
    hand = SimpleNamespace(players=[(1, "Hero"), (2, "Other")], hero_winnings=120)
    parser._initialize_tournament_data(hand)
    parser._process_tournament_players(hand, {"rank": "2", "multiplier": Decimal(4)})
    assert hand.ranks["Hero"] == 2
    assert hand.winnings == {"Hero": 120, "Other": None}
    assert hand.prizepool == 120


@pytest.mark.parametrize("entry", ["Freeroll", "Pts 11.00+Pts 0.00"])
def test_unlabelled_prize_uses_session_currency_not_entry_unit(tmp_path, entry):
    from decimal import Decimal

    parser = iPoker(config=golden.build_config(tmp_path), autostart=False)
    parser.whole_file = (
        f"<currency>EUR</currency><buyin>{entry}</buyin>"
        "<win>0.80</win><tournamentcode>123</tournamentcode>"
    )
    data = parser._parse_tournament_data(parser.whole_file)
    assert data["hero_winnings"] == Decimal("0.80")
    assert data["hero_winnings_currency"] == "EUR"


def test_tournament_results_leave_bounties_cashout_and_other_players_separate(tmp_path):
    from decimal import Decimal
    from types import SimpleNamespace

    parser = iPoker(config=golden.build_config(tmp_path), autostart=False)
    parser.hero = "Hero"
    hand = SimpleNamespace(
        players=[(1, "Hero"), (2, "Other")],
        hero_winnings=800,
        koWinnings={"Hero": 250},
        cashOutAmounts={"Other": Decimal("1.25")},
        collectees={"Other": Decimal("9.50")},
    )
    parser._initialize_tournament_data(hand)
    parser._process_tournament_players(hand, {"rank": "2", "multiplier": Decimal(0)})
    assert hand.winnings == {"Hero": 800, "Other": None}
    assert hand.ranks["Hero"] == 2
    assert hand.koWinnings == {"Hero": 250}
    assert hand.cashOutAmounts == {"Other": Decimal("1.25")}
    assert hand.collectees == {"Other": Decimal("9.50")}
