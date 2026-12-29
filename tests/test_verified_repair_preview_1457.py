"""Exercise the verified-source adapter through the real read-only preview."""

from copy import copy
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.historical_rule_reconstruction import reconstruct_historical_rule
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.statistical_repair import preview, preview_batches
from fpdb_3_legacy.verified_repair_preview import (
    HistoricalSource,
    verified_source_assessor,
    verified_source_batch_assessor,
)
from tests.helpers import analytics_golden as golden
from tests.test_raise_eligibility import _Config


def _assert_batch_preview(db, sources, reconstruct, changes):
    calls = []

    def resolve(hand_id):
        calls.append(hand_id)
        return sources.get(hand_id)

    batch_assessor = verified_source_batch_assessor(resolve, reconstruct)
    pages = list(preview_batches(db, ["squeeze", "opener_four_bet", "direct_cbet", "check_raise_v2"], sources, assess_batch=batch_assessor))
    assert len(calls) == len(sources) == len(set(calls))
    assert {f.status for page in pages for f in page.findings if f.rule == "squeeze"} == {"unchanged"}
    assert {f.status for page in pages for f in page.findings if f.rule == "opener_four_bet"} == {"unchanged"}
    assert {f.status for page in pages for f in page.findings if f.rule == "direct_cbet"} == {"unchanged"}
    check_raise = [f.status for page in pages for f in page.findings if f.rule == "check_raise_v2"]
    assert check_raise.count("unchanged") > 0
    assert set(check_raise) <= {"unchanged", "unsupported"}
    assert db.connection.total_changes == changes


def _assert_unverifiable_sources(db, sources, reconstruct):
    hand_id = next(iter(sources))
    original = sources[hand_id].hand
    unsupported = copy(original)
    unsupported.gametype = {**original.gametype, "limitType": "pl"}
    unverified = copy(original)
    unverified._source_seats = ()
    for hand, status in ((unsupported, "unsupported"), (unverified, "insufficient_evidence")):
        def resolve(_id, hand=hand):
            return HistoricalSource(hand, complete=True)

        single = verified_source_assessor(resolve, reconstruct)
        batch = verified_source_batch_assessor(resolve, reconstruct)
        assert preview(db, ["squeeze"], [hand_id], assess=single).findings[0].status == status
        pages = list(preview_batches(db, ["squeeze"], [hand_id], assess_batch=batch))
        assert pages[0].findings[0].status == status


def _assert_rejected_sources(db, cursor, sources, reconstruct):
    assessor = verified_source_assessor(sources.get, reconstruct)
    hand_id = next(iter(sources))
    cursor.execute("UPDATE HandsPlayers SET street0_SqueezeChance = 1 - street0_SqueezeChance "
                   "WHERE handId = ?", (hand_id,))
    changes = db.connection.total_changes
    plan = preview(db, ["squeeze"], [hand_id], assess=assessor)
    assert plan.findings[0].status == "repairable"
    assert db.connection.total_changes == changes
    def unknown_rule(hand, rule):
        values = reconstruct(hand, rule)
        player = next(iter(values))
        values[player][rule.fields[-1]] = None
        return values

    unknown = verified_source_assessor(sources.get, unknown_rule)
    assert preview(db, ["squeeze"], [hand_id], assess=unknown).findings[0].status == "unsupported"
    db.rollback()
    cursor.execute("UPDATE HandsPlayers SET street0_4BChance = 1 - street0_4BChance WHERE handId = ?", (hand_id,))
    assert preview(db, ["opener_four_bet"], [hand_id], assess=assessor).findings[0].status == "repairable"
    db.rollback()
    cursor.execute("UPDATE HandsPlayers SET street1CheckRaiseChanceV2 = 1 - street1CheckRaiseChanceV2 "
                   "WHERE handId = ?", (hand_id,))
    assert preview(db, ["check_raise_v2"], [hand_id], assess=assessor).findings[0].status == "repairable"
    db.rollback()

    incomplete = verified_source_assessor(lambda _id: HistoricalSource(sources[hand_id].hand), reconstruct)
    assert preview(db, ["squeeze"], [hand_id], assess=incomplete).findings[0].status == "replay_required"
    cursor.execute("UPDATE HandsPlayers SET enum_f_cbet_action = 'F' WHERE handId = ?", (hand_id,))
    assert preview(db, ["direct_cbet"], [hand_id], assess=assessor).findings[0].status == "repairable"
    db.rollback()

    cursor.execute("UPDATE HandsActions SET amount = amount + 1 WHERE handId = ? AND actionNo = 2", (hand_id,))
    assert preview(db, ["squeeze"], [hand_id], assess=assessor).findings[0].status == "reimport_required"
    db.rollback()


def test_verified_preview_compares_saved_rows_without_writing(tmp_path):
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
        hands = {str(hand.handid): hand for raw in parser.allHandsAsList() if (hand := parser.processHand(raw))}
        cursor = db.get_cursor()
        cursor.execute("SELECT id, siteHandNo FROM Hands")
        sources = {hand_id: HistoricalSource(hands[str(number)], complete=True) for hand_id, number in cursor.fetchall()}

        reconstruct = reconstruct_historical_rule
        assessor = verified_source_assessor(sources.get, reconstruct)
        changes = db.connection.total_changes
        plan = preview(db, ["squeeze"], sources, assess=assessor)
        assert len(plan.findings) == 78
        assert all(f.status == "unchanged" for f in plan.findings)
        assert db.connection.total_changes == changes
        _assert_batch_preview(db, sources, reconstruct, changes)
        _assert_unverifiable_sources(db, sources, reconstruct)

        _assert_rejected_sources(db, cursor, sources, reconstruct)
    finally:
        importer.close()
        db.disconnect()
