"""Retain both native Winamax split lines when checking the parsed ledger."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from test_winamax_blind_accounting_1591 import Config

from fpdb_3_legacy.native_winamax_awards import capture_winamax_stud_awards, compare_winamax_stud_awards
from fpdb_3_legacy.WinamaxToFpdb import Winamax

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
)


def test_native_equal_awards_remain_separate_and_expose_parser_difference():
    text = SOURCE.read_text(encoding="utf-8")
    evidence = capture_winamax_stud_awards(text)
    assert evidence.status == "captured"
    assert [(line.seat, line.amount, line.side) for line in evidence.lines] == [(2, 11400, "HI"), (2, 11400, "LO")]
    (hand,) = Winamax(config=Config(), in_path=str(SOURCE), autostart=True).getProcessedHands()
    parsed_hand: Any = hand
    result = compare_winamax_stud_awards(parsed_hand, evidence)
    # The existing parser treats 50 EUR as an uncalled return. Its second
    # collected line is reduced, while the history explicitly reports 114 twice.
    assert (result.status, result.reason) == ("conflicting", "native_award_mismatch")
    assert result.differences == ((2, 22800, 17800, 2, 2),)
    assert parsed_hand.pot.returned["Player0"] == Decimal("50.00")
    parsed_hand.collected = [("Player0", "114"), ("Player0", "114")]
    assert compare_winamax_stud_awards(hand, evidence).status == "balanced"
    # Collapsing equal payments loses line identity even with the same total.
    parsed_hand.collected = [("Player0", "228")]
    assert compare_winamax_stud_awards(hand, evidence).differences == ((2, 22800, 22800, 2, 1),)


def test_missing_or_changed_native_lines_do_not_become_balanced():
    text = SOURCE.read_text(encoding="utf-8")
    assert capture_winamax_stud_awards("").status == "unsupported"
    missing = text.replace("Player0 collected 114€ from pot(LO)", "")
    assert capture_winamax_stud_awards(missing).status == "insufficient"
    changed = text.replace("Seat 2: Player0 won 114€", "Seat 2: Player0 won 113€", 1)
    assert capture_winamax_stud_awards(changed).reason == "native_summary_mismatch"
    tournament = text.replace("Winamax Poker - CashGame", "Winamax Poker - Tournament", 1)
    assert capture_winamax_stud_awards(tournament).status == "unsupported"
    assert capture_winamax_stud_awards(text.replace("\n", "\r\n")).lines == capture_winamax_stud_awards(text).lines


def test_paired_missing_award_is_detected():
    text = SOURCE.read_text(encoding="utf-8")
    text = text.replace("Player0 collected 114€ from pot(LO)", "").replace("Seat 2: Player0 won 114€", "", 1)
    assert capture_winamax_stud_awards(text).reason == "native_total_mismatch"
    assert capture_winamax_stud_awards(text.replace("Total pot 228€ | Rake 2€", "")).status == "insufficient"


def test_native_award_conflict_survives_duplicate_reload_and_cache_rebuild(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    evidence = capture_winamax_stud_awards(SOURCE.read_text(encoding="utf-8"))
    assert [(line.seat, line.amount, line.side) for line in evidence.lines] == [(2, 11400, "HI"), (2, 11400, "LO")]
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    database = Database(config)
    database.recreate_tables()
    database.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(SOURCE), "Winamax")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    database = Database(config)
    try:
        [(hand_id,)] = database.connection.execute("SELECT id FROM Hands").fetchall()
        for rebuilt in (False, True):
            if rebuilt:
                database.rebuild_cache(None, None, "HudCache")
            hand = hand_factory(hand_id, config, database)
            hand.assembleHand()
            result = compare_winamax_stud_awards(hand, evidence)
            # The source labels both payments as awards. The stored ledger
            # classifies EUR 50 as a return, so award attribution is unresolved.
            assert (result.status, result.reason) == ("conflicting", "native_award_mismatch")
            assert result.differences == ((2, 22800, 17800, 2, 1),)
            assert sum(Decimal(str(amount)) for _, amount in hand.collected) == Decimal("178")
            assert sum(hand.pot.returned.values()) == Decimal("50")
    finally:
        database.close_connection()
