"""Source-labelled Winamax preflop HUD decisions (#1447)."""

import hashlib
import os
import tempfile
from pathlib import Path
from shutil import copyfile

import pytest

from fpdb_3_legacy import stats_preflop as hud
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "walk": ROOT / "tests/fixtures/hands/winamax/nlhe_cash.txt",
    "three_bet": ROOT / "regression-test-files/cash/Winamax/Flop/NLHE-5max-play-0.10-0.20-201208.txt",
}
DIGESTS = {
    "walk": "d6de26f80be46423f9f0d58744cf3bca315801ede0cd88c8a4bce51b365e592d",
    "three_bet": "0711bcd1b1aef0a2893ed55fcf2fee28081cb39419a8a87f2d499f1edaba56ba",
}
PREFLOP = {
    "walk": [("bobino72", "folds"), ("Lefoll49", "folds")],
    "three_bet": [("Player0", "raises"), ("Player1", "raises"), ("Hero", "folds"), ("Player0", "calls")],
}
# Each pair is (eligible players, players who acted). The walk has no
# decision for the big blind. In the second hand the button opens, the
# small blind three-bets, the big blind folds and the button calls.
LABELS = {
    "walk": {
        "vpip": ({"bobino72", "Lefoll49"}, set()),
        "pfr": ({"bobino72", "Lefoll49"}, set()),
        "rfi": ({"bobino72", "Lefoll49"}, set()),
        "steal": ({"bobino72", "Lefoll49"}, set()),
        "three_bet": (set(), set()), "four_bet": (set(), set()), "squeeze": (set(), set()),
        "open_limp": ({"bobino72", "Lefoll49"}, set()),
        "gp_limp": ({"bobino72", "Lefoll49"}, set()),
    },
    "three_bet": {
        "vpip": ({"Hero", "Player0", "Player1"}, {"Player0", "Player1"}),
        "pfr": ({"Hero", "Player0", "Player1"}, {"Player0", "Player1"}),
        "rfi": ({"Player0"}, {"Player0"}), "steal": ({"Player0"}, {"Player0"}),
        "three_bet": ({"Player1"}, {"Player1"}), "four_bet": ({"Player0"}, set()),
        "squeeze": (set(), set()), "open_limp": ({"Player0"}, set()), "gp_limp": ({"Player0"}, set()),
    },
}
METRICS = {
    "vpip": ("vpip_opp", "vpip"), "pfr": ("pfr_opp", "pfr"),
    "rfi": ("rfi_opp_0", "rfi_0"), "steal": ("steal_opp", "steal"),
    "three_bet": ("tb_opp_0", "tb_0"), "four_bet": ("fb_opp_0", "fb_0"),
    "squeeze": ("sqz_opp_0", "sqz_0"),
    "open_limp": ("open_limp_opp", "open_limp"), "gp_limp": ("gp_limp_opp", "gp_limp"),
}
FORMATTERS = {
    "vpip": hud.vpip, "pfr": hud.pfr, "rfi": hud.rfi_total, "steal": hud.steal,
    "three_bet": hud.three_B, "four_bet": hud.four_B, "squeeze": hud.squeeze,
    "open_limp": hud.open_limp, "gp_limp": hud.gp_limp,
}


def _rows(db, query, params=()):
    cursor = db.get_cursor()
    try:
        cursor.execute(query, params)
        return cursor.fetchall()
    finally:
        cursor.close()


def _check(db, case):
    [(hand_id,)] = _rows(db, "SELECT id FROM Hands")
    actions = _rows(db, "SELECT p.name, a.actionType FROM HandsActions a JOIN Players p ON p.id=a.playerId "
                        "WHERE a.street=0 ORDER BY a.actionNo")
    assert list(actions) == PREFLOP[case]
    players = dict(_rows(db, "SELECT id, name FROM Players"))
    expected_names = {"bobino72", "Lefoll49", "betsenvrac"} if case == "walk" else {"Hero", "Player0", "Player1"}
    assert set(players.values()) == expected_names
    for grouped, stats in ((False, db.get_stats_from_hand(hand_id)),
                           (True, db.get_stats_from_hands([hand_id])[hand_id])):
        # A walked big blind has no opportunity even when the row is returned.
        expected_rows = expected_names
        assert {players[pid] for pid in stats} == expected_rows, (grouped, {players[pid] for pid in stats})
        for pid in stats:
            name = players[pid]
            for metric, (opp, done) in METRICS.items():
                eligible, successes = LABELS[case][metric]
                expected = (int(name in eligible), int(name in successes))
                assert (stats[pid][opp], stats[pid][done]) == expected, (case, name, metric)
                shown = FORMATTERS[metric](stats, pid)
                if expected[0]:
                    assert shown[0] == expected[1] and shown[4] == f"({expected[1]}/1)"
                else:
                    assert shown[1] == "-"
    return hand_id, players


def _situations(db, hand_id):
    # The persisted row ID identifies each decision across projection checks.
    query = "SELECT id, actionNo, facingPlayer, facingAmount FROM HandsSituations WHERE handId=? AND street=0 ORDER BY actionNo"
    rows = _rows(db, query.replace("?", db.sql.query["placeholder"]), (hand_id,))
    return {action: (row_id, actor, amount) for row_id, action, actor, amount in rows}


def _check_facing_actor_mutation(db, hand_id):
    before = _situations(db, hand_id)
    # The opener raises at action 3 and the small blind three-bets at action 4.
    assert before[4][1:] == ("Player0", 30)
    assert before[5][1:] == ("Player1", 180)
    cursor = db.get_cursor()
    try:
        cursor.execute(
            "UPDATE HandsSituations SET facingPlayer=CASE WHEN actionNo=4 THEN ? ELSE ? END "
            "WHERE handId=? AND street=0 AND actionNo IN (4, 5)".replace("?", db.sql.query["placeholder"]),
            ("Player1", "Player0", hand_id),
        )
    finally:
        cursor.close()
    after = _situations(db, hand_id)
    mismatched_ids = {row_id for action, (row_id, actor, _) in after.items() if actor != before[action][1]}
    assert mismatched_ids == {before[4][0], before[5][0]}
    assert {action: row[2] for action, row in after.items()} == {action: row[2] for action, row in before.items()}


def _exercise(tmp_path, case, config):
    assert hashlib.sha256(SOURCES[case].read_bytes()).hexdigest() == DIGESTS[case]
    db = Database(config)
    db.recreate_tables()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    source = tmp_path / "source.txt"
    duplicate = tmp_path / "duplicate.txt"
    copyfile(SOURCES[case], source)
    copyfile(source, duplicate)
    try:
        importer.addImportFile(str(source), "Winamax")
        assert importer.runImport()[0] == 1
        importer.addImportFile(str(duplicate), "Winamax")
        assert importer.runImport()[:2] == (0, 1)
        db.commit()
        _check(db, case)
        db.rebuild_cache(None, None, "HudCache")
        db.commit()
        db.disconnect()
        db = Database(config)
        hand_id, players = _check(db, case)
        if case == "three_bet":
            _check_facing_actor_mutation(db, hand_id)
            situations = _situations(db, hand_id)
            # Swap the opening opportunity and outcome to the small blind.
            # The aggregate remains 1/1 but both seat identities are wrong.
            cursor = db.get_cursor()
            try:
                query = ("UPDATE HandsPlayers SET raiseFirstInChance=CASE WHEN playerId=? THEN TRUE ELSE FALSE END, "
                         "raisedFirstIn=CASE WHEN playerId=? THEN TRUE ELSE FALSE END WHERE handId=?")
                cursor.execute(query.replace("?", db.sql.query["placeholder"]),
                               (next(pid for pid, name in players.items() if name == "Player1"),) * 2 + (hand_id,))
            finally:
                cursor.close()
            db.commit()
            db.rebuild_cache(None, None, "HudCache")
            changed = db.get_stats_from_hand(hand_id)
            mismatches = {players[pid] for pid, row in changed.items()
                          if (row["rfi_opp_0"], row["rfi_0"]) !=
                          (int(players[pid] == "Player0"), int(players[pid] == "Player0"))}
            assert mismatches == {"Player0", "Player1"}
            # The opening decision and the falsely attributed opportunity have distinct IDs.
            changed_ids = {situations[action][0] for action, name in ((3, "Player0"), (4, "Player1"))
                           if name in mismatches}
            assert changed_ids == {situations[3][0], situations[4][0]}
            assert sum(row["rfi_opp_0"] for row in changed.values()) == 1
            assert sum(row["rfi_0"] for row in changed.values()) == 1
    finally:
        importer.database = None
        importer.close()
        db.disconnect()


@pytest.mark.parametrize("case", SOURCES)
def test_native_winamax_hud_after_duplicate_rebuild_and_reopen(tmp_path, case):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    _exercise(tmp_path, case, config)


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mariadb", "mysql"])
@pytest.mark.parametrize("case", SOURCES)
def test_native_winamax_hud_disposable_server(tmp_path, backend, case):
    if os.name != "posix":
        pytest.skip("disposable server initialization requires POSIX")
    requested = set(filter(None, os.environ.get("FPDB_WINAMAX_HUD_ENGINES", "").split(",")))
    if backend not in requested:
        pytest.skip("local disposable engine not requested")
    with (
        tempfile.TemporaryDirectory(prefix="fpdb-whud-", dir="/tmp") as directory,
        _server(backend, Path(directory), os.environ.get("FPDB_WINAMAX_MYSQL_BINARY")) as params,
    ):
        config = build_config(tmp_path, config_file="HUD_config.xml.example")
        config.get_db_parameters = lambda: params
        _exercise(tmp_path, case, config)
