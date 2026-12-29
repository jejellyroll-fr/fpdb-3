"""Compare ordered preflop decisions with the public native fixture lines."""

from pathlib import Path

import pytest
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

WPN = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)

# Ordered native actions and the additional amount owed in source cents.
# Forced blind posts are excluded. The same player can act more than once.
WPN_ACTIONS = [
    ("Hero", "folds", None, 0),
    ("Player0", "calls", None, 0),
    ("Player1", "raises", None, 0),
    ("Player2", "calls", "raises", 8000),
    ("Player3", "calls", "raises", 6000),
    ("Player4", "calls", "raises", 4000),
    ("Player0", "calls", "raises", 4000),
]
IPOKER_ACTIONS = [
    ("opp_seat1", "raises", None, 0),
    ("opp_seat3", "calls", "raises", 700),
    ("opp_seat5", "raises", "raises", 600),
    ("hero_seat6", "folds", "raises", 2800),
    ("opp_seat1", "folds", "raises", 2300),
    ("opp_seat3", "calls", "raises", 2300),
]


@pytest.mark.parametrize(
    ("room", "filename", "source", "expected", "raised", "swap"),
    [
        (
            "WinningPoker",
            "HH20161002 G741631166.txt",
            WPN.read_text(encoding="utf-8"),
            WPN_ACTIONS,
            {"Player1"},
            ("Player2", "Player3"),
        ),
        ("iPoker", "session.xml", RIT_FILE, IPOKER_ACTIONS, {"opp_seat1", "opp_seat5"}, ("opp_seat1", "opp_seat5")),
    ],
)
def test_native_decisions_survive_storage_and_detect_actor_swap(
    tmp_path, room, filename, source, expected, raised, swap
):
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), room)
        assert importer.runImport()[0] == 1
    finally:
        importer.close()

    db = Database(config)
    try:

        def actions():
            return db.connection.execute(
                "SELECT p.name, a.actionType, a.facingActionType, a.facingAmount "
                "FROM HandsActions a JOIN Players p ON p.id=a.playerId "
                "WHERE a.street=0 ORDER BY a.actionNo"
            ).fetchall()

        def check_actions():
            assert actions() == expected, "source_action_identity"

        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            check_actions()
            counters = db.connection.execute(
                "SELECT p.name, hp.street0VPI, hp.street0Aggr FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
            ).fetchall()
            names = {name for name, *_ in expected}
            voluntary = {name for name, verb, *_ in expected if verb in {"calls", "raises"}}
            expected_counters = {
                name: (int(name in voluntary), int(name in raised)) for name in names
            }
            assert {name: (vpip, pfr) for name, vpip, pfr in counters} == expected_counters
            cached = db.connection.execute(
                "SELECT p.name, SUM(hc.street0VPI), SUM(hc.street0Aggr) "
                "FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
            ).fetchall()
            assert {name: (vpip, pfr) for name, vpip, pfr in cached} == expected_counters

        first, second = swap
        db.connection.execute(
            "UPDATE HandsActions SET playerId=CASE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN (SELECT id FROM Players WHERE name=?) "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN (SELECT id FROM Players WHERE name=?) "
            "ELSE playerId END WHERE street=0",
            (first, second, second, first),
        )
        with pytest.raises(AssertionError, match="source_action_identity"):
            check_actions()
    finally:
        db.close_connection()
