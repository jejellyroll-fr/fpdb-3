"""Check explicit Betfair main and side awards through storage and rebuild."""

from copy import copy
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from fpdb_3_legacy.BetfairToFpdb import Betfair
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.native_betfair_pots import betfair_pot_rows, restore_betfair_pot_rows
from tests.helpers.analytics_golden import build_config

SOURCE = (Path(__file__).resolve().parents[1] / "regression-test-files/cash/Betfair/Flop/"
          "PLO-6max-USD-0.05-0.10-200909.All.in.river.splitpot.txt")


def test_native_betfair_pot_awards_survive_reload(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(SOURCE), "Betfair")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        query = ("SELECT potId, pot, collected, rake FROM HandsPots "
                 "WHERE handId=? ORDER BY potId")
        expected = [(0, 500, 444, 56), (1, 626, 626, 0)]
        assert db.connection.execute(query, (hid,)).fetchall() == expected
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        assert restored.collectees == {"Player4": Decimal("10.70")}
        assert restore_betfair_pot_rows(restored, restored._stored_betfair_pots).status == "balanced", (
            restored.totalpot, restored.rake, restored.playerIds, restored._stored_betfair_pots,
        )
        assert [(r[1], r[5], r[6], r[7]) for r in restored.handspots] == expected
        rows = cast(tuple[tuple[Any, ...], ...], restored._stored_betfair_pots)
        assert restore_betfair_pot_rows(restored, rows).status == "balanced"
        bad = list(rows)
        bad[0] = (*bad[0][:5], bad[0][5] + 1, bad[0][6] - 1, bad[0][7])
        assert restore_betfair_pot_rows(restored, bad).status == "conflicting"
        db.rebuild_cache(None, None, "HudCache")
        assert db.connection.execute(query, (hid,)).fetchall() == expected

        # Equal grand totals must not hide a cent moved between pot layers.
        db.connection.execute("UPDATE HandsPots SET pot=pot-1, rake=rake-1 WHERE handId=? AND potId=0", (hid,))
        db.connection.execute("UPDATE HandsPots SET pot=pot+1, rake=rake+1 WHERE handId=? AND potId=1", (hid,))
        db.connection.commit()
        corrupted = hand_factory(hid, config, db)
        assert corrupted is not None
        corrupted.assembleHand()
        assert db.connection.execute(query, (hid,)).fetchall() == [(0, 499, 444, 55), (1, 627, 626, 1)]
        assert restore_betfair_pot_rows(corrupted, corrupted._stored_betfair_pots).status == "conflicting"

        # A stored winner must also be eligible for that reconstructed layer.
        ineligible = copy(restored)
        ineligible.pot = copy(restored.pot)
        ineligible.pot.pots = [(gross, set(eligible) - {"Player4"}) for gross, eligible in restored.pot.pots]
        assert restore_betfair_pot_rows(ineligible, rows).status == "conflicting"
        invalid_id = list(rows)
        invalid_id[1] = (2, *invalid_id[1][1:])
        assert restore_betfair_pot_rows(restored, invalid_id).status == "conflicting"
    finally:
        db.close_connection()


def test_native_betfair_incomplete_or_conflicting_awards_are_not_allocated(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = SOURCE.read_text(encoding="utf-8")
    hand = Betfair(config=config, in_path=str(SOURCE), autostart=False).processHand(source)
    hand.playerIds = {name: seat for seat, name, *_ in hand.players}
    assert len(betfair_pot_rows(hand)) == 2
    for changed in (source.replace("$4.44 from main pot", "$4.45 from main pot"),
                    source.replace("side pot #1", "side pot #2"),
                    source.replace("from main pot", "from pot")):
        hand.handText = changed
        assert not betfair_pot_rows(hand)
