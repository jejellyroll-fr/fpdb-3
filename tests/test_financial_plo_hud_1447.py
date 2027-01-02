"""Certify four-card Omaha HUD counters from labelled synthetic action histories."""

from pathlib import Path

import pytest

from fpdb_3_legacy import stats_preflop as hud
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

FIXTURES = Path(__file__).parent / "fixtures" / "analytics" / "plo"

# Each pair contains the players with an opportunity and those who took it.
# Labels follow the source action order, with button Cara, SB Dave, BB Erin.
CASES = {
    "01_plo_rfi_open.txt": {
        "voluntary": {"Boris"},
        "raises": {"Boris"},
        "rfi": ({"Frank", "Anna", "Boris"}, {"Boris"}),
        "steal": ({"Boris"}, {"Boris"}),
        "three_bet": ({"Cara", "Dave", "Erin"}, set()),
        "four_bet": (set(), set()),
        "squeeze": (set(), set()),
        "open_limp": ({"Frank", "Anna", "Boris"}, set()),
        "gp_limp": ({"Frank", "Anna", "Boris"}, set()),
    },
    "02_plo_facing_open_3bet.txt": {
        "voluntary": {"Frank", "Boris"},
        "raises": {"Frank", "Boris"},
        "rfi": ({"Frank"}, {"Frank"}),
        "steal": (set(), set()),
        "three_bet": ({"Anna", "Boris"}, {"Boris"}),
        "four_bet": ({"Frank"}, set()),
        "squeeze": (set(), set()),
        "open_limp": ({"Frank"}, set()),
        "gp_limp": ({"Frank"}, set()),
    },
    "11_plo_squeeze.txt": {
        "voluntary": {"Frank", "Anna", "Boris"},
        "raises": {"Frank", "Boris"},
        "rfi": ({"Frank"}, {"Frank"}),
        "steal": (set(), set()),
        "three_bet": ({"Anna", "Boris"}, {"Boris"}),
        "four_bet": ({"Frank"}, set()),
        "squeeze": ({"Boris"}, {"Boris"}),
        "open_limp": ({"Frank"}, set()),
        "gp_limp": ({"Frank"}, set()),
    },
    "12_plo_blind_defence_3bet.txt": {
        "voluntary": {"Boris", "Erin"},
        "raises": {"Boris", "Erin"},
        "rfi": ({"Frank", "Anna", "Boris"}, {"Boris"}),
        "steal": ({"Boris"}, {"Boris"}),
        "three_bet": ({"Cara", "Dave", "Erin"}, {"Erin"}),
        "four_bet": ({"Boris"}, set()),
        "squeeze": (set(), set()),
        "open_limp": ({"Frank", "Anna", "Boris"}, set()),
        "gp_limp": ({"Frank", "Anna", "Boris"}, set()),
    },
    "four_bet": {
        "voluntary": {"Frank", "Boris"},
        "raises": {"Frank", "Boris"},
        "rfi": ({"Frank"}, {"Frank"}),
        "steal": (set(), set()),
        "three_bet": ({"Anna", "Boris"}, {"Boris"}),
        "four_bet": ({"Frank"}, {"Frank"}),
        "squeeze": (set(), set()),
        "open_limp": ({"Frank"}, set()),
        "gp_limp": ({"Frank"}, set()),
    },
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
FORMATTERS = {
    "rfi": hud.rfi_total, "steal": hud.steal, "three_bet": hud.three_B, "four_bet": hud.four_B,
    "squeeze": hud.squeeze, "open_limp": hud.open_limp, "gp_limp": hud.gp_limp,
}


def check(stats, names, expected, unknown=None):
    for player, name in names.items():
        for metric, basic_formatter, opp, done, success in (
            ("vpip", hud.vpip, "vpip_opp", "vpip", name in expected["voluntary"]),
            ("pfr", hud.pfr, "pfr_opp", "pfr", name in expected["raises"]),
        ):
            assert (stats[player][opp], stats[player][done]) == (1, int(success)), (metric, name)
            assert basic_formatter(stats, player)[4] == f"({int(success)}/1)"
        for metric, (opp, done) in METRICS.items():
            eligible, successes = expected[metric]
            pair = (int(name in eligible), int(name in successes))
            if unknown and name in unknown.get(metric, ()):
                expected_action = None if name in unknown.get(metric + "_action", ()) else 0
                assert (stats[player][opp], stats[player][done]) == (None, expected_action), (metric, name)
                assert FORMATTERS[metric](stats, player)[1] == "NA", (metric, name)
                continue
            assert (stats[player][opp], stats[player][done]) == pair, (metric, name)
            display = FORMATTERS[metric](stats, player)
            if pair[0]:
                assert display[4] == f"({pair[1]}/1)", (metric, name)
            else:
                assert display[1] == "-", (metric, name)


def check_mutations(db, hand_id, names, expected):
    # Move one RFI opportunity between seats, keeping the aggregate fixed.
    eligible = sorted(expected["rfi"][0])[0]
    excluded = sorted(set(names.values()) - expected["rfi"][0])[0]
    db.connection.execute(
        "UPDATE HandsPlayers SET raiseFirstInChance=CASE "
        "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN 0 "
        "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN 1 "
        "ELSE raiseFirstInChance END WHERE handId=?",
        (eligible, excluded, hand_id),
    )
    db.connection.commit()
    db.rebuild_cache(None, None, "HudCache")
    mutated = db.get_stats_from_hand(hand_id)
    mismatches = {
        name for player, name in names.items() if mutated[player]["rfi_opp_0"] != int(name in expected["rfi"][0])
    }
    assert mismatches == {eligible, excluded}
    assert sum(row["rfi_opp_0"] for row in mutated.values()) == len(expected["rfi"][0])

    # Restore the opportunity before testing independent action mutations.
    db.connection.execute(
        "UPDATE HandsPlayers SET raiseFirstInChance=CASE "
        "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN 1 "
        "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN 0 "
        "ELSE raiseFirstInChance END WHERE handId=?",
        (eligible, excluded, hand_id),
    )
    db.connection.commit()
    (raiser,) = expected["rfi"][1]
    for mutation in ("numerator_only", "missing_event", "wrong_actor"):
        db.connection.execute(
            "UPDATE HandsPlayers SET raisedFirstIn=CASE "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN ? "
            "WHEN playerId=(SELECT id FROM Players WHERE name=?) THEN ? "
            "ELSE raisedFirstIn END WHERE handId=?",
            (
                raiser,
                int(mutation == "numerator_only"),
                excluded,
                int(mutation != "missing_event"),
                hand_id,
            ),
        )
        db.connection.commit()
        db.rebuild_cache(None, None, "HudCache")
        changed = db.get_stats_from_hand(hand_id)
        wrong = {name for player, name in names.items() if changed[player]["rfi_0"] != int(name == raiser)}
        assert (
            wrong
            == {
                "numerator_only": {excluded},
                "missing_event": {raiser},
                "wrong_actor": {raiser, excluded},
            }[mutation]
        )


@pytest.mark.parametrize("fixture", CASES)
def test_plo_source_labels_survive_storage_and_rebuild(tmp_path, fixture):
    source_path = FIXTURES / fixture
    if fixture == "four_bet":
        source = (FIXTURES / "02_plo_facing_open_3bet.txt").read_text(encoding="utf-8")
        # Frank opens to 3.50, Boris raises to 12, Frank raises to 30,
        # and Boris folds. The uncalled 18 is returned, leaving 25.50.
        replacements = {
            "Frank: folds\nUncalled bet ($8.50) returned to Boris": (
                "Frank: raises $18.00 to $30.00\nBoris: folds\nUncalled bet ($18.00) returned to Frank"
            ),
            "Boris collected $8.50 from pot": "Frank collected $25.50 from pot",
            "Total pot $8.50": "Total pot $25.50",
            "Seat 2: Boris collected ($8.50)": "Seat 2: Boris folded before Flop",
            "Seat 6: Frank folded before Flop": "Seat 6: Frank collected ($25.50)",
        }
        for old, new in replacements.items():
            assert source.count(old) == 1
            source = source.replace(old, new)
        source_path = tmp_path / "four_bet.txt"
        source_path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            # The fixture uses an explicit test skin rather than inferring it from text.
            importer.addImportFile(
                str(source_path), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
            )
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        names = dict(db.connection.execute("SELECT id, name FROM Players"))
        assert set(names.values()) == {"Anna", "Boris", "Cara", "Dave", "Erin", "Frank"}
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            single = db.get_stats_from_hand(hand_id)
            grouped = db.get_stats_from_hands([hand_id])[hand_id]
            assert set(single) == set(grouped) == set(names)
            check(single, names, CASES[fixture])
            check(grouped, names, CASES[fixture])

        check_mutations(db, hand_id, names, CASES[fixture])
    finally:
        db.close_connection()


@pytest.mark.parametrize("cards", [5, 6])
def test_native_omaha_preflop_labels(tmp_path, cards):
    native_dir = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop"
    # Player4 limps first, Player0 folds and Player1 raises. Hero folds,
    # then both blinds and Player4 call. The limped pot has no steal or RFI
    # opportunity for the raiser.
    five_card = {
        "voluntary": {"Player4", "Player1", "Player2", "Player3"},
        "raises": {"Player1"},
        "rfi": ({"Player4"}, set()),
        "steal": (set(), set()),
        "three_bet": ({"Hero", "Player2", "Player3", "Player4"}, set()),
        "four_bet": (set(), set()),
        "squeeze": ({"Player3", "Player4"}, set()),
        "open_limp": ({"Player4"}, {"Player4"}),
        "gp_limp": ({"Player4"}, {"Player4"}),
    }
    # Player0 limps, Player1 folds, Player2 raises and Player3 makes a
    # full all-in 3-bet. Hero raises after that. No cold call precedes
    # the 3-bet, and the original opener does not face a 3-bet decision
    # before Hero's raise.
    six_card = {
        "voluntary": {"Player0", "Player2", "Player3", "Hero"},
        "raises": {"Player2", "Player3", "Hero"},
        "rfi": ({"Player0"}, set()),
        "steal": (set(), set()),
        "three_bet": ({"Player3"}, {"Player3"}),
        "four_bet": (set(), set()),
        "squeeze": (set(), set()),
        "open_limp": ({"Player0"}, {"Player0"}),
        "gp_limp": ({"Player0"}, {"Player0"}),
    }
    source = (
        native_dir
        / {
            5: "5-Card-PLO-6max-USD-0.50-1.00-201305.shows.one.txt",
            6: "6-Card-PLO-6max-USD-0.05-0.10-202111.cash.out.txt",
        }[cards]
    )
    expected = five_card if cards == 5 else six_card
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(
            str(source), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        )
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        names = dict(db.connection.execute("SELECT id, name FROM Players"))
        expected_names = {"Player0", "Player1", "Player2", "Player3", "Hero"}
        if cards == 5:
            expected_names.add("Player4")
        assert set(names.values()) == expected_names
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            # Five- and six-card pot-limit raise rights have no verified sizing policy.
            unknown = (
                {"three_bet": {"Hero", "Player2", "Player3", "Player4"}, "squeeze": {"Player3", "Player4"}}
                if cards == 5 else {"three_bet": {"Player3"}, "three_bet_action": {"Player3"}}
            )
            check(db.get_stats_from_hand(hand_id), names, expected, unknown)
            check(db.get_stats_from_hands([hand_id])[hand_id], names, expected, unknown)
    finally:
        db.close_connection()
