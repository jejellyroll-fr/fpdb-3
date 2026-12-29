"""Certify verified-source previews against isolated server databases."""

from pathlib import Path

import pytest

from fpdb_3_legacy.historical_rule_reconstruction import reconstruct_historical_rule
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.statistical_repair import preview, preview_batches
from fpdb_3_legacy.verified_repair_preview import (
    HistoricalSource,
    verified_source_assessor,
    verified_source_batch_assessor,
)
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_raise_eligibility import _Config


def _sources(db, fixture):
    parser = PokerStars(config=_Config())
    parser.obs = fixture.read_text()
    parser.index = 0
    parser.readFile = lambda: True
    hands = {str(hand.handid): hand for raw in parser.allHandsAsList() if (hand := parser.processHand(raw))}
    cursor = db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    return {hand_id: HistoricalSource(hands[str(number)], complete=True) for hand_id, number in cursor.fetchall()}


def _change(db, sql, hand_id):
    cursor = db.get_cursor()
    cursor.execute(sql.replace("?", db.sql.query["placeholder"]), (hand_id,))
    db.commit()


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_verified_preview_on_disposable_server(tmp_path, backend):
    root = Path(__file__).resolve().parents[1]
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    config, db = open_disposable_server(tmp_path, backend, root)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        db.recreate_tables()
        importer.addImportFile(str(fixture), "PokerStars")
        assert importer.runImport()[0] == 78
        db.commit()
        sources = _sources(db, fixture)
        rules = ["squeeze", "opener_four_bet", "direct_cbet", "check_raise_v2"]
        batch = verified_source_batch_assessor(sources.get, reconstruct_historical_rule)
        findings = [finding for page in preview_batches(db, rules, sources, assess_batch=batch)
                    for finding in page.findings]
        assert len(findings) == len(sources) * len(rules)
        for rule in rules[:-1]:
            assert {f.status for f in findings if f.rule == rule} == {"unchanged"}
        check_raise = [f.status for f in findings if f.rule == "check_raise_v2"]
        assert "unchanged" in check_raise
        assert set(check_raise) <= {"unchanged", "unsupported"}
        hand_id = next(iter(sources))
        assessor = verified_source_assessor(sources.get, reconstruct_historical_rule)
        _change(db, "UPDATE HandsPlayers SET street0_SqueezeChance = NOT street0_SqueezeChance WHERE handId = ?", hand_id)
        assert preview(db, ["squeeze"], [hand_id], assess=assessor).findings[0].status == "repairable"
        _change(db, "UPDATE HandsActions SET amount = amount + 1 WHERE handId = ? AND actionNo = 2", hand_id)
        assert preview(db, ["squeeze"], [hand_id], assess=assessor).findings[0].status == "reimport_required"
    finally:
        try:
            db.rollback()
            db.drop_tables()
            db.commit()
        finally:
            importer.close()
            db.disconnect()
