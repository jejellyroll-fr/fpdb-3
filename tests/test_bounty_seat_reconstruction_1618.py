"""Preserve independently stored bounty values for each seat on reload."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy import Stats
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.replay_hud_windows import _ReplayedHand
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/cash"


SOURCES = [
    ("KingsClub", ROOT / "KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"),
    ("Merge", ROOT / "Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"),
]


@pytest.mark.parametrize(("start", "end", "expected"), [
    (None, None, None), (0, None, 0), (12.50, None, 12.50), (12.50, 0, 0), (12.50, 1875, 18.75),
])
def test_missing_and_zero_bounties_remain_distinct(start, end, expected):
    from decimal import Decimal
    from types import SimpleNamespace

    from fpdb_3_legacy.stats_knockout import _current_bounty

    hand = SimpleNamespace(players=[[1, "Hero", 100, None, start]], endBounty={"Hero": end})
    result = _current_bounty(hand, "Hero")
    assert result == (Decimal(str(expected)) if expected is not None else None)


def _exercise(tmp_path, config, site, source, rotation):
    copy = tmp_path / source.name
    shutil.copy(source, copy)
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(copy), site)
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    cursor = db.get_cursor()
    placeholder = db.sql.query["placeholder"]
    try:
        cursor.execute("SELECT id FROM Hands")
        ((hand_id,),) = cursor.fetchall()
        cursor.execute(
            "SELECT hp.playerId, p.name FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
            f"WHERE hp.handId={placeholder} ORDER BY hp.seatNo", (hand_id,),
        )
        seats = cursor.fetchall()
        assert len(seats) >= 4
        values = [(None, None), (0, 0), (1, 1), (1250, 1875), (1250, None), (None, 0)]
        expected = {}
        for index, (player_id, name) in enumerate(seats):
            start, end = values[(index + rotation) % len(values)]
            cursor.execute(
                "UPDATE HandsPlayers SET startBounty=?, endBounty=? WHERE handId=? AND playerId=?".replace("?", placeholder),
                (start, end, hand_id, player_id),
            )
            expected[name] = (start, end)
        db.commit()
    finally:
        cursor.close()
        db.disconnect()
    db = Database(config)
    try:
        restored = hand_factory(hand_id, config, db)
        assert restored is not None
        restored.totalPot()
        restored.stats.getStats(restored)
        actual = {name: (row["startBounty"], row["endBounty"]) for name, row in restored.stats.handsplayers.items()}
        assert actual == expected
    finally:
        db.disconnect()


@pytest.mark.parametrize("site,source", SOURCES)
@pytest.mark.parametrize("rotation", [0, 1, 2])
def test_bounty_values_remain_seat_specific_after_reload(tmp_path, site, source, rotation):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    _exercise(tmp_path, config, site, source, rotation)


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mariadb", "mysql"])
def test_bounty_values_on_disposable_server(tmp_path, backend):
    if os.name != "posix" or backend not in os.environ.get("FPDB_BOUNTY_ENGINES", "").split(","):
        pytest.skip("local disposable engine not requested")
    with (
        tempfile.TemporaryDirectory(prefix="fpdb-bounty-", dir="/tmp") as directory,
        _server(backend, Path(directory), os.environ.get("FPDB_BOUNTY_MYSQL_BINARY")) as params,
    ):
        config = build_config(tmp_path, config_file="HUD_config.xml.example")
        config.get_db_parameters = lambda: params
        for site, source in SOURCES:
            for rotation in range(3):
                _exercise(tmp_path, config, site, source, rotation)


@pytest.mark.parametrize("name,expected", [
    ("tournament_ko.txt", {"Player1": (None, None), "Player2": (None, None), "Player3": (None, None)}),
    ("tournament_pko.txt", {"Hero": (1000, 1500), "Villain": (1000, 1000)}),
])
def test_synthetic_native_format_ko_and_pko_replay(tmp_path, name, expected):
    source = Path(__file__).parent / "fixtures/hands/pokerstars/holdem" / name
    copy = tmp_path / name
    shutil.copy(source, copy)
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    for counts in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(copy), "PokerStars")
            assert importer.runImport()[:2] == counts
        finally:
            importer.close()
    db = Database(config)
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        ((hand_id,),) = cursor.fetchall()
        cursor.execute(
            "SELECT p.name, hp.startBounty, hp.endBounty FROM HandsPlayers hp "
            "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?", (hand_id,),
        )
        assert {name: (start, end) for name, start, end in cursor.fetchall()} == expected
        hand = hand_factory(hand_id, config, db)
        hand.totalPot()
        hand.stats.getStats(hand)
        assert {n: (r["startBounty"], r["endBounty"]) for n, r in hand.stats.handsplayers.items()} == expected
        if name == "tournament_pko.txt":
            players = {i: {"screen_name": p[1]} for i, p in enumerate(hand.players)}
            hero = next(i for i, p in enumerate(hand.players) if p[1] == "Hero")
            assert Stats.do_stat(players, player=hero, stat="bounty", hand_instance=hand)[0] == 15
            before = Stats.do_stat(players, player=hero, stat="bounty", hand_instance=_ReplayedHand(hand))
            assert before[0] == 10
            hand.endBounty["Hero"] *= 2
            assert Stats.do_stat(players, player=hero, stat="bounty", hand_instance=_ReplayedHand(hand)) == before
            hand.endBounty["Hero"] = 0
            assert Stats.do_stat(players, player=hero, stat="bounty", hand_instance=hand)[0] == 0
            assert Stats.do_stat(players, player=hero, stat="bounty", hand_instance=_ReplayedHand(hand)) == before
    finally:
        cursor.close()
        db.disconnect()
