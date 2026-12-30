"""Reconcile explicit tournament returns using the original chip lines."""

import re
from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import PokerStars, parse

from fpdb_3_legacy.native_stars_tournament import (
    capture_stars_tournament_chips,
    compare_stars_tournament_chips,
)

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/tour/Stars"


@pytest.mark.parametrize(
    ("file", "index", "gross", "returned", "paid"),
    [
        ("Draw/LBad-USD-MTT8-201011.txt", 6, 440, 40, 400),
        ("Draw/2-7 Single Draw-NL-USD-2max-STT-1.40-201212.ante.all.in.txt", 0, 126, 124, 2),
        ("Flop/NLHE-6max-MTT-EUR-4.50-0.50-202607.uncalled.shove.and.walk.txt", 0, 75, 25, 50),
        ("Flop/NLHE-Play-STT-20110405.txt", 2, 3310, 10, 3300),
    ],
)
def test_native_tournament_return_is_counted_once(file, index, gross, returned, paid):
    source = re.split(r"\n\s*\n", (ROOT / file).read_text(encoding="utf-8-sig"))[index]
    evidence = capture_stars_tournament_chips(source)
    assert evidence.status == "captured"
    assert evidence.total == paid
    assert sum(amount for _, amount in evidence.returns) == returned
    hand = parse(PokerStars, source)
    result = compare_stars_tournament_chips(hand, evidence)
    assert result.status == "totals_balanced"
    assert result.ledger is not None
    amounts = result.ledger.amounts
    assert (amounts.gross, amounts.returned, amounts.paid, amounts.residual) == (gross, returned, paid, 0)

    name, _ = evidence.returns[0]
    hand.pot.returned[name] += 1
    assert compare_stars_tournament_chips(hand, evidence).reason == "seat_return_mismatch"


def test_draw_header_does_not_accept_unverified_games():
    source = (ROOT / "Draw/LBad-USD-MTT8-201011.txt").read_text(encoding="utf-8-sig")
    source = re.split(r"\n\s*\n", source)[6]
    assert capture_stars_tournament_chips(source.replace("Badugi Limit", "Razz Limit", 1)).status == "unsupported"


@pytest.mark.parametrize(
    ("file", "index", "paid"),
    [
        ("Draw/LBad-USD-MTT8-201011.txt", 6, 400),
        ("Draw/2-7 Single Draw-NL-USD-2max-STT-1.40-201212.ante.all.in.txt", 0, 2),
    ],
)
def test_draw_chip_returns_survive_sql_and_cache_rebuild(tmp_path, file, index, paid):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    source = re.split(r"\n\s*\n", (ROOT / file).read_text(encoding="utf-8-sig"))[index]
    evidence = capture_stars_tournament_chips(source)
    assert evidence.status == "captured"
    path = tmp_path / "draw.txt"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "PokerStars")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        expected_profit = (
            {"Hero": -100, "Player0": 100}
            if paid == 2
            else {
                "Player12": 30000,
                "Player8": -10000,
                "Player10": -10000,
                "Player3": -10000,
                "Player9": 0,
                "Player1": 0,
                "Player19": 0,
            }
        )
        profits = dict(
            db.connection.execute(
                "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
                "WHERE hp.handId=?",
                (hand_id,),
            ).fetchall()
        )
        assert profits == expected_profit
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            restored = hand_factory(hand_id, config, db)
            assert restored is not None
            restored.assembleHand()
            result = compare_stars_tournament_chips(restored, evidence)
            assert result.status == "totals_balanced", result
            assert result.ledger is not None
            assert result.ledger.amounts.paid == paid
        # Reopening and rebuilding must not rewrite persisted player profits.
        assert (
            dict(
                db.connection.execute(
                    "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
                    "WHERE hp.handId=?",
                    (hand_id,),
                ).fetchall()
            )
            == expected_profit
        )
        if paid == 2:
            # A second inconsistent stored debit makes the return ambiguous.
            returned_to = evidence.returns[0][0]
            db.connection.execute(
                "UPDATE HandsPlayers SET committed=committed+100 WHERE handId=? "
                "AND playerId=(SELECT id FROM Players WHERE name<>?)",
                (hand_id, returned_to),
            )
            restored = hand_factory(hand_id, config, db)
            assert restored is not None
            restored.assembleHand()
            result = compare_stars_tournament_chips(restored, evidence)
            assert result.reason == "seat_return_mismatch"
    finally:
        db.close_connection()
