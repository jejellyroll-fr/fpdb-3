"""Check the real HUD read and display paths against ordered source decisions."""

from collections import Counter, defaultdict
from pathlib import Path

import pytest

from fpdb_3_legacy import stats_preflop as hud_stats
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tools.corpus.decision_reference import decisions
from tools.corpus.preflop_reference import reference

FIXTURE = (
    Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
)

# Opportunity and done fields for each metric.
METRICS = {
    "vpip": ("vpip_opp", "vpip"),
    "pfr": ("pfr_opp", "pfr"),
    "rfi": ("rfi_opp_0", "rfi_0"),
    "steal": ("steal_opp", "steal"),
    "three_bet": ("tb_opp_0", "tb_0"),
    "four_bet": ("fb_opp_0", "fb_0"),
    "squeeze": ("sqz_opp_0", "sqz_0"),
    "open_limp": ("open_limp_opp", "open_limp"),
    "gp_limp": ("gp_limp_opp", "gp_limp"),
}
FORMATTERS = {
    "vpip": hud_stats.vpip,
    "pfr": hud_stats.pfr,
    "rfi": hud_stats.rfi_total,
    "steal": hud_stats.steal,
    "three_bet": hud_stats.three_B,
    "four_bet": hud_stats.four_B,
    "squeeze": hud_stats.squeeze,
    "open_limp": hud_stats.open_limp,
    "gp_limp": hud_stats.gp_limp,
}


def source_counts():
    counts = defaultdict(Counter)
    segments = FIXTURE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]
    assert len(segments) == 78
    for segment in segments:
        source = "PokerStars Game #" + segment
        decision = decisions(source)
        assert decision["status"] == "available"
        for name, flags in decision["flags"].items():
            for metric, pair in flags.items():
                for index, value in enumerate(pair):
                    counts[name][metric, index] += int(value)
        for name, row in reference(source)["rows"].items():
            for metric in ("rfi", "open_limp"):
                for index, value in enumerate(row[metric]):
                    counts[name][metric, index] += int(value)
            for index, value in enumerate(row["open_limp"]):
                counts[name]["gp_limp", index] += int(value)
    assert sum(row["rfi", 0] for row in counts.values()) == 236
    assert sum(row["open_limp", 0] for row in counts.values()) == 230
    assert sum(row["open_limp", 1] for row in counts.values()) == 32
    return counts


def check_hud(stats, player, expected):
    for metric, (opportunity, done) in METRICS.items():
        eligible, successes = expected[metric, 0], expected[metric, 1]
        assert (stats[player][opportunity], stats[player][done]) == (eligible, successes), metric
        displayed = FORMATTERS[metric](stats, player)
        if eligible:
            assert displayed[0] == pytest.approx(successes / eligible), metric
            assert displayed[4] == f"({successes}/{eligible})", metric
        else:
            assert displayed[1] == "-", metric


def check_compensated_hud_mutation(grouped, names, expected):
    eligible = [player for player, row in grouped.items() if row["rfi_opp_0"] > 0]
    assert len(eligible) >= 2
    mutated = {player: dict(row) for player, row in grouped.items()}
    first, second = eligible[:2]
    mutated[first]["rfi_opp_0"] -= 1
    mutated[second]["rfi_opp_0"] += 1
    assert sum(row["rfi_opp_0"] for row in mutated.values()) == sum(row["rfi_opp_0"] for row in grouped.values())
    for player in (first, second):
        with pytest.raises(AssertionError, match="rfi"):
            check_hud(mutated, player, expected[names[player]])


@pytest.mark.parametrize("declare_native", [True, False], ids=["declared", "undeclared"])
def test_source_decisions_reach_single_and_grouped_hud_before_and_after_rebuild(tmp_path, declare_native):
    expected = source_counts()
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        # Exercise the same fixture with and without a controlled declaration.
        declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE) if declare_native else None
        importer.addImportFile(
            str(FIXTURE), "PokerStars", source_declaration=declaration
        )
        assert importer.runImport()[0] == 78
    finally:
        importer.close()
    db = Database(config)
    try:
        hands = [row[0] for row in db.connection.execute("SELECT id FROM Hands ORDER BY id")]
        names = dict(db.connection.execute("SELECT id, name FROM Players"))
        assert len(hands) == 78
        assert set(names.values()) == set(expected)
        resolved = db.connection.execute("SELECT sourceResolved FROM Hands").fetchall()
        assert [bool(row[0]) for row in resolved] == [declare_native] * 78
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            grouped = db.get_stats_from_hands(hands)
            if not declare_native:
                assert all(not grouped.get(hand, {}) for hand in hands)
                assert all(not db.get_stats_from_hand(hand) for hand in hands)
                continue
            assert set(grouped) == set(hands)
            check_compensated_hud_mutation(grouped[hands[0]], names, expected)
            for hand in hands:
                single = db.get_stats_from_hand(hand)
                assert set(single) == set(grouped[hand])
                for player in single:
                    check_hud(single, player, expected[names[player]])
                    check_hud(grouped[hand], player, expected[names[player]])
    finally:
        db.close_connection()
