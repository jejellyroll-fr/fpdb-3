"""Persisted squeeze opportunities on explicitly requested disposable servers."""

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.native_wave2_sql import _config, _rows
from tests.test_preflop_betting_rights_regression import _fixed_limit_squeeze_history, _squeeze_history

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
@pytest.mark.parametrize("stack,expected", [("0.20", 0), ("0.30", 0), ("10", 1), ("fixed-limit", 0)])
def test_persist_squeeze_chance(tmp_path, backend, stack, expected):
    # _config requires an explicitly requested disposable server and rejects
    # non-loopback or non-certification databases before connecting.
    config = _config(tmp_path, backend, True)
    database = Database(config)
    try:
        database.recreate_tables()
        history = _fixed_limit_squeeze_history() if stack == "fixed-limit" else _squeeze_history(stack)
        path = tmp_path / "synthetic.txt"
        path.write_text(history, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database = database
        importer.setCallHud(False)
        importer.addImportFile(str(path), "PokerStars")
        try:
            result = importer.runImport()
            assert result[0] == 1 and result[4] == 0, result
        finally:
            importer.close()
    finally:
        database.disconnect()

    database = Database(config)
    try:
        player_query = """SELECT hp.street0_3BChance,hp.street0_SqueezeChance
            FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId
            JOIN Hands h ON h.id=hp.handId WHERE h.siteHandNo=? AND p.name=?"""
        assert _rows(database, player_query, ("99000000011", "Big")) == [(expected, expected)]
        database.rebuild_cache(None, None, "HudCache")
        cache_query = """SELECT hc.street0_3BChance,hc.street0_SqueezeChance
            FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId
            JOIN Hands h ON h.id=hp.handId JOIN HudCache hc ON hc.playerId=p.id
            WHERE h.siteHandNo=? AND p.name=?"""
        assert _rows(database, cache_query, ("99000000011", "Big")) == [(expected, expected)]
    finally:
        database.disconnect()
