"""Check native WPN and iPoker decisions in actual HUD reads."""

from contextlib import closing

import pytest
from test_financial_native_decisions_1447 import IPOKER_ACTIONS, WPN, WPN_ACTIONS
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy import stats_preflop as hud_stats
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

# Source-labelled hand-level opportunities and outcomes. In WPN, Player0
# limps, Player1 raises, Player2 is the first caller, then Players3/4 and
# Player0 can squeeze. In iPoker, seat 1 opens from the cutoff, seat 3 calls
# and seat 5 raises. Seat 1 then faces the 3-bet.
LABELS = {
    "WinningPoker": {
        "rfi": ({"Hero", "Player0"}, set()),
        "steal": (set(), set()),
        "three_bet": ({"Player2", "Player3", "Player4", "Player0"}, set()),
        "four_bet": (set(), set()),
        "squeeze": ({"Player3", "Player4", "Player0"}, set()),
        "open_limp": ({"Hero", "Player0"}, {"Player0"}),
        "gp_limp": ({"Hero", "Player0"}, {"Player0"}),
    },
    "iPoker": {
        "rfi": ({"opp_seat1"}, {"opp_seat1"}),
        "steal": ({"opp_seat1"}, {"opp_seat1"}),
        "three_bet": ({"opp_seat3", "opp_seat5"}, {"opp_seat5"}),
        "four_bet": ({"opp_seat1"}, set()),
        "squeeze": ({"opp_seat5"}, {"opp_seat5"}),
        "open_limp": ({"opp_seat1"}, set()),
        "gp_limp": ({"opp_seat1"}, set()),
    },
}

# This iPoker fixture is five-card pot-limit Omaha. Its raise legality has
# no verified sizing policy, so affected decisions must remain unknown.
UNVERIFIED_IPOKER = {
    ("three_bet", "opp_seat3"): (None, 0),
    ("three_bet", "opp_seat5"): (None, None),
    ("four_bet", "opp_seat1"): (None, 0),
    ("squeeze", "opp_seat5"): (None, None),
}

METRICS = {
    "rfi": ("rfi_opp_0", "rfi_0"),
    "steal": ("steal_opp", "steal"),
    "three_bet": ("tb_opp_0", "tb_0"),
    "four_bet": ("fb_opp_0", "fb_0"),
    "squeeze": ("sqz_opp_0", "sqz_0"),
    "open_limp": ("open_limp_opp", "open_limp"),
    "gp_limp": ("gp_limp_opp", "gp_limp"),
}

METRIC_FORMATTERS = {
    "rfi": hud_stats.rfi_total,
    "steal": hud_stats.steal,
    "three_bet": hud_stats.three_B,
    "four_bet": hud_stats.four_B,
    "squeeze": hud_stats.squeeze,
    "open_limp": hud_stats.open_limp,
    "gp_limp": hud_stats.gp_limp,
}


def check_stats(stats, players, room, voluntary, raises):
    for player, name in players.items():
        for metric, basic_formatter, opp, done, expected in (
            ("vpip", hud_stats.vpip, "vpip_opp", "vpip", name in voluntary),
            ("pfr", hud_stats.pfr, "pfr_opp", "pfr", name in raises),
        ):
            assert (stats[player][opp], stats[player][done]) == (1, int(expected)), (metric, name)
            displayed = basic_formatter(stats, player)
            assert displayed[0] == float(expected)
            assert displayed[4] == f"({int(expected)}/1)"
        for metric, (opp, done) in METRICS.items():
            eligible, successes = LABELS[room][metric]
            expected = (int(name in eligible), int(name in successes))
            if room == "iPoker":
                expected = UNVERIFIED_IPOKER.get((metric, name), expected)
            assert (stats[player][opp], stats[player][done]) == expected, (metric, name)
            displayed = METRIC_FORMATTERS[metric](stats, player)
            if expected[0]:
                assert displayed[0] == expected[1]
                assert displayed[4] == f"({expected[1]}/1)"
            else:
                assert displayed[1] == ("NA" if expected[0] is None else "-")


def rows(db, query):
    with closing(db.get_cursor()) as cursor:
        cursor.execute(query)
        return cursor.fetchall()


def execute(db, query, params):
    with closing(db.get_cursor()) as cursor:
        cursor.execute(query.replace("?", db.sql.query["placeholder"]), params)


def check_mutation(db, hand_id, players, room):
    # Move an opportunity between seats without changing the table total.
    if room == "WinningPoker":
        metric, first, second = "squeeze", "Player3", "Player2"
        query = (
            "UPDATE HandsPlayers SET street0_SqueezeChance=CASE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN TRUE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN FALSE "
            "ELSE street0_SqueezeChance END WHERE handId=?"
        )
        execute(db, query, (second, first, hand_id))
    else:
        metric, first, second = "rfi", "opp_seat1", "opp_seat3"
        query = (
            "UPDATE HandsPlayers SET raiseFirstInChance=CASE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN TRUE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN FALSE "
            "ELSE raiseFirstInChance END, raisedFirstIn=CASE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN TRUE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN FALSE "
            "ELSE raisedFirstIn END WHERE handId=?"
        )
        execute(db, query, (second, first, second, first, hand_id))
    db.rebuild_cache(None, None, "HudCache")
    changed = db.get_stats_from_hand(hand_id)
    opp, done = METRICS[metric]
    eligible, successes = LABELS[room][metric]
    mismatches = {
        name
        for player, name in players.items()
        if (changed[player][opp], changed[player][done]) != (int(name in eligible), int(name in successes))
    }
    assert mismatches == {first, second}
    assert sum(row[opp] for row in changed.values()) == len(eligible)
    assert sum(row[done] for row in changed.values()) == len(successes)


@pytest.mark.parametrize("room", ["WinningPoker", "iPoker"])
def test_native_preflop_hud_before_and_after_rebuild(tmp_path, room):
    if room == "WinningPoker":
        source, filename, actions = WPN.read_text(encoding="utf-8"), "HH20161002 G741631166.txt", WPN_ACTIONS
    else:
        source, filename, actions = RIT_FILE, "session.xml", IPOKER_ACTIONS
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
        check_stored_hud(db, room, actions)
    finally:
        db.close_connection()


def check_stored_hud(db, room, actions):
    # Each source actor has a legal opening opportunity in these fixtures.
    # Outcomes come from the ordered native action lines, not the HUD classifier.
    names = {name for name, *_ in actions}
    voluntary = {name for name, action, *_ in actions if action in {"calls", "raises"}}
    raises = {name for name, action, *_ in actions if action == "raises"}
    [(hand_id,)] = rows(db, "SELECT id FROM Hands")
    players = dict(rows(db, "SELECT id, name FROM Players"))
    assert set(players.values()) == names
    for rebuilt in (False, True):
        if rebuilt:
            db.rebuild_cache(None, None, "HudCache")
        single = db.get_stats_from_hand(hand_id)
        grouped = db.get_stats_from_hands([hand_id])[hand_id]
        assert set(single) == set(grouped) == set(players)
        for stats in (single, grouped):
            check_stats(stats, players, room, voluntary, raises)
    check_mutation(db, hand_id, players, room)
