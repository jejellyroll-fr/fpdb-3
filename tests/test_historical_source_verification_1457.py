"""Compare parsed source with actual disposable SQLite rows."""

from collections import Counter
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.historical_source_verification import _cents, compare_saved_nlhe_source
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers import analytics_golden as golden
from tests.test_raise_eligibility import _Config


def assert_verified_seat_mismatch(db, hand_id, hand):
    verified = hand._verified_source_seats
    try:
        hand._verified_source_seats = dict(verified)
        hand._verified_source_seats[hand.players[0][1]] = 999
        assert compare_saved_nlhe_source(db, hand_id, hand).reason == "unverified_source_seats"
    finally:
        hand._verified_source_seats = verified


def test_fractional_cents_are_not_silently_truncated():
    assert _cents("1.001") is None


def assert_game_identity_mutations(db, cursor, hand_id, hand):
    for query in (
        "UPDATE Gametypes SET bigBlind = bigBlind + 1 WHERE id = (SELECT gametypeId FROM Hands WHERE id = ?)",
        "UPDATE Gametypes SET type = 'tour' WHERE id = (SELECT gametypeId FROM Hands WHERE id = ?)",
    ):
        cursor.execute(query, (hand_id,))
        assert compare_saved_nlhe_source(db, hand_id, hand).reason == "game_identity_mismatch"
        db.rollback()


def test_saved_source_matches_clean_import_and_detects_mutations(tmp_path):
    root = Path(__file__).resolve().parents[1]
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    config = golden.build_config(tmp_path, config_file=root / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        importer.addImportFile(str(fixture), "PokerStars")
        assert importer.runImport()[0] == 78
        parser = PokerStars(config=_Config())
        parser.obs = fixture.read_text(encoding="utf-8")
        parser.index = 0
        parser.readFile = lambda: True
        cursor = db.get_cursor()
        cursor.execute("SELECT id, siteHandNo FROM Hands")
        ids = {str(number): hand_id for hand_id, number in cursor.fetchall()}
        hands = [parser.processHand(raw) for raw in parser.allHandsAsList()]
        results = [compare_saved_nlhe_source(db, ids[str(hand.handid)], hand) for hand in hands]
        assert len(results) == 78
        assert all(result.matched for result in results), Counter(result.reason for result in results)
        hand = hands[0]
        hand_id = ids[str(hand.handid)]
        cursor.execute("UPDATE HandsActions SET amount = amount + 1 WHERE handId = ? AND actionNo = 2", (hand_id,))
        result = compare_saved_nlhe_source(db, hand_id, hand)
        assert not result.matched and result.reason == "action_mismatch" and result.action_no == 2
        cursor.execute("DELETE FROM HandsActions WHERE handId = ? AND actionNo = 2", (hand_id,))
        assert compare_saved_nlhe_source(db, hand_id, hand).reason == "action_count_mismatch"
        db.rollback()
        assert compare_saved_nlhe_source(db, hand_id, hand).matched
        assert compare_saved_nlhe_source(db, hand_id, hands[1]).reason == "hand_identity_mismatch"
        cursor.execute("UPDATE HandsPlayers SET startCash = startCash + 1 WHERE handId = ?", (hand_id,))
        assert compare_saved_nlhe_source(db, hand_id, hand).reason == "seat_or_stack_mismatch"
        db.rollback()
        cursor.execute("UPDATE HandsActions SET allIn = NULL WHERE handId = ? AND actionNo = 2", (hand_id,))
        assert compare_saved_nlhe_source(db, hand_id, hand).reason == "incomplete_saved_action"
        db.rollback()
        assert compare_saved_nlhe_source(db, hand_id, hand).matched
        assert_game_identity_mutations(db, cursor, hand_id, hand)
        seats = hand._source_seats
        hand._source_seats = ()
        assert compare_saved_nlhe_source(db, hand_id, hand).reason == "unverified_source_seats"
        hand._source_seats = seats
        assert_verified_seat_mismatch(db, hand_id, hand)
    finally:
        importer.close()
        db.disconnect()
