"""Check player-level blind accounting after SQL import and DB replay (#1591)."""

from __future__ import annotations

from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy import Hand
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.replay_render import build_replay_model
from tools.make_demo_db import write_config

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    ("PLO-5max-EUR-2.00-4.00-201412.sb.oop.txt", {"Incognito 2": 2, "Incognito 4": 2, "Hero": 4}, {"Incognito 2": 2}),
    ("5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt", {"Player2": 2, "Player4": 2, "Player0": 4}, {"Player2": 2}),
    ("PLO-5max-EUR-1.00-2.00-201611.post.both.txt", {"Player4": 3, "Player2": 1, "Player3": 2}, {"Player4": 1}),
)

# Net live contributions after subsequent betting and uncalled returns, in cents.
COMMITTED = {
    CASES[0][0]: {"Hero": 1200, "Incognito 3": 1200, "Incognito 4": 200},
    CASES[1][0]: {"Player0": 23324, "Player2": 400, "Player3": 23324, "Player4": 200},
    CASES[2][0]: {"Player1": 200, "Player2": 100, "Player3": 200, "Player4": 200},
}


def _reorder(text):
    start = text.index("*** ANTE/BLINDS ***")
    end = text.index("Dealt to ", start)
    block = text[start:end].splitlines(keepends=True)
    posts = block[1:]
    return text[:start] + block[0] + "".join(
        [line for line in posts if " out of position" in line]
        + [line for line in posts if " out of position" not in line]
    ) + text[end:]


def _import(config, path):
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    importer.setCallHud(False)
    importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
    importer.addImportFile(str(path), "auto")
    try:
        result = importer.runImport()
        assert result[4] == 0, result
        return result[:2]
    finally:
        importer.close()


@pytest.mark.integration
@pytest.mark.parametrize("filename,debits,dead", CASES)
def test_stored_blinds_and_replay_are_order_independent(tmp_path, filename, debits, dead):
    text = (ROOT / "regression-test-files/cash/Winamax/Flop" / filename).read_text(encoding="utf8").split("\n\n")[0] + "\n"
    observations = []
    for label, variant in (("native", text), ("synthetic", _reorder(text))):
        directory = tmp_path / label
        directory.mkdir()
        config = Config(file=str(write_config(directory, ROOT / "HUD_config.xml.example")))
        params = config.get_db_parameters()
        params.update({"db-server": "sqlite", "db-backend": Database.SQLITE,
                       "db-databaseName": str(directory / "cert.sqlite3"), "db-path": ""})
        config.get_db_parameters = lambda params=params: params
        settings = config.get_import_parameters()
        settings.update({"cacheSessions": True, "callFpdbHud": False})
        config.get_import_parameters = lambda settings=settings: settings
        path = directory / "hand.txt"
        path.write_text(variant, encoding="utf8")
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()
        assert _import(config, path) == (1, 0)
        assert _import(config, path) == (0, 1)
        db = Database(config)
        try:
            with closing(db.get_cursor()) as cursor:
                cursor.execute("SELECT id FROM Hands")
                [(hand_id,)] = cursor.fetchall()
                cursor.execute("SELECT p.name, hp.common, hp.committed, hp.winnings, hp.totalProfit "
                               "FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
                               "WHERE hp.handId=? ORDER BY p.name", (hand_id,))
                players = [tuple(row) for row in cursor.fetchall()]
            assert {name: committed for name, _, committed, _, _ in players if committed} == COMMITTED[filename]
            assert set(COMMITTED[filename]) <= {name for name, *_ in players}
            for name, common, committed, _winnings, _profit in players:
                assert common == dead.get(name, 0) * 100
                assert committed >= (debits.get(name, 0) - dead.get(name, 0)) * 100
            hand = Hand.hand_factory(hand_id, config, db)
            assert hand is not None
            # The desktop replayer builds directly from hand_factory's DB
            # reconstruction, without recomputing the original import stats.
            model = build_replay_model(hand, info="")
            forced = [index for index, step in enumerate(model.steps) if step.action_street == "BLINDSANTES"]
            assert forced
            before, after = model.states[0], model.states[forced[-1]]
            actual = {name: before.players[name].stack - after.players[name].stack for name in before.players}
            assert {name: value for name, value in actual.items() if value} == {
                name: Decimal(amount) for name, amount in debits.items()
            }
            observations.append(players)
        finally:
            db.disconnect()
    assert observations[0] == observations[1]
