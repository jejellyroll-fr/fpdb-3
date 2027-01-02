"""Lowball ranking survives SQL reload and an unavailable external evaluator.

Set FPDB_1581_TEST_ENGINES=postgresql,mariadb,mysql to include disposable
local SQL servers. Their binaries and Python drivers must be installed.
"""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy import derived_stats_allin
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.helpers.declared_history import NATIVE_POKERSTARS

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/triple_draw.txt"


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_1581_TEST_ENGINES", "").split(","))])
def lowball_server(request):
    """Use only disposable servers for the optional cross-backend checks."""
    with ExitStack() as stack:
        if request.param == "sqlite":
            yield None
            return
        from tools.wave9_database_parity import _server

        directory = stack.enter_context(
            tempfile.TemporaryDirectory(prefix="fpdb-low-", dir="/tmp" if os.name == "posix" else None)
        )
        yield stack.enter_context(_server(request.param, Path(directory)))


def _snapshot(folder, source, server=None):
    folder.mkdir()
    config = build_config(folder, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    if server is not None:
        config.get_db_parameters().update(server)
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
        assert importer.runImport()[0] == 1
    finally:
        importer.close()

    db = Database(config)
    cursor = db.get_cursor()
    try:
        def rows(sql):
            cursor.execute(sql)
            return sorted(tuple(row) for row in cursor.fetchall())

        stove = rows("""SELECT p.name, s.streetId, s.boardId, s.hiLo, s.rankId, s.value, s.cards
                        FROM HandsStove s JOIN Players p ON p.id = s.playerId""")
        money = rows("""SELECT p.name, hp.totalProfit, hp.rake, hp.handString
                        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId""")
        pots = rows("""SELECT p.name, s.potId, s.boardId, s.hiLo, s.pot, s.collected, s.rake
                       FROM HandsPots s JOIN Players p ON p.id = s.playerId""")
        hand_money = rows("SELECT finalPot FROM Hands")
        cursor.execute("SELECT id FROM Hands")
        ((hand_id,),) = cursor.fetchall()
        hand = hand_factory(hand_id, config, db)
        hand.prepInsert(db)
        hand.assembleHand()
        rebuilt = sorted(tuple(row[1:8]) for row in hand.handsstove)
        cursor.execute("SELECT playerId, streetId, boardId, hiLo, rankId, value, cards FROM HandsStove")
        stored = sorted(tuple(row) for row in cursor.fetchall())
        assert rebuilt == stored
        return stove, money, pots, hand_money
    finally:
        cursor.close()
        db.disconnect()


def test_unrestricted_lowball_sql_without_external_engine(tmp_path, monkeypatch, lowball_server):
    source = tmp_path / "synthetic.txt"
    source.write_text(FIXTURE.read_text(encoding="utf-8").replace("35839001292", "98000001581", 1),
                      encoding="utf-8")
    enabled = _snapshot(tmp_path / "enabled", source, lowball_server)
    monkeypatch.setattr(derived_stats_allin, "pokereval", None)
    disabled = _snapshot(tmp_path / "disabled", source, lowball_server)
    assert enabled == disabled
    stove, money, pots, hand_money = disabled
    assert any(row[3] == "l" and row[5] > 0 for row in stove)
    assert hand_money == [(211,)]
    assert sum(row[1] for row in money) == -10
    assert sum(row[2] for row in money) == 10
    assert pots == []  # This single-pot history has no separate pot layers.
