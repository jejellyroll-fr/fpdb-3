"""The HUD Stats Guide must describe the stats the code supports (issue #751)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy.modern_hud_preferences import stat_catalog
from fpdb_3_legacy.stats_guide_data import GUIDE

ROOT = Path(__file__).resolve().parent.parent
BY_NAME = {(e["origin"], e["name"]): e for e in GUIDE["stats"]}


def _entry(name: str) -> dict:
    return next(e for e in GUIDE["stats"] if e["name"] == name and e["origin"] == "native")


def test_guide_lists_every_catalog_entry_and_nothing_else() -> None:
    catalog = stat_catalog.build_catalog()
    expected = {(("native" if e.origin == "classic" else e.origin), e.name) for e in catalog}
    assert set(BY_NAME) == expected


def test_every_entry_has_description_formula_and_sql() -> None:
    for entry in GUIDE["stats"]:
        for field in ("description", "formula", "sql"):
            assert entry[field].strip(), f"{entry['name']} has no {field}"


def test_picker_choices_all_resolve_to_a_documented_stat() -> None:
    catalog = stat_catalog.build_catalog()
    for _label, key in catalog.choices():
        entry = catalog.get(key)
        origin = "native" if entry.origin == "classic" else entry.origin
        assert (origin, entry.name) in BY_NAME


def test_wmsd_and_wmsf_are_distinct() -> None:
    wmsd, wmsf = _entry("wmsd"), _entry("WMsF")
    assert "sawShowdown" in wmsd["sql"] and "wonAtSD" in wmsd["sql"]
    assert "street1Seen" in wmsf["sql"] and "wonWhenSeenStreet1" in wmsf["sql"]
    assert "W$wsF" in wmsf["xml_titles"] and "W$wsF" not in wmsd["xml_titles"]
    assert "W$SD" in wmsd["xml_titles"]


def test_similar_names_stay_distinct() -> None:
    assert _entry("three_B")["abbr"] == "3B"
    assert BY_NAME[("registry", "three_bet")]["abbr"] == "3Bet"
    assert _entry("a_freq2")["abbr"] == "a2"
    assert "turn" in _entry("a_freq2")["description"].lower()


def test_estimates_and_deprecated_stats_are_flagged() -> None:
    assert _entry("overbet_frequency")["status"] == "estimate"
    assert _entry("resteal")["status"] == "estimate"
    assert _entry("iso")["status"] == "deprecated"


def test_ring_columns_carry_the_legacy_xml_titles() -> None:
    columns = {row["col_name"]: row for row in GUIDE["ring_columns"]}
    assert columns["wmsf"]["xml_title"] == "W$wsF"
    assert "wonWhenSeenStreet1" in columns["wmsf"]["sql"]
    assert "wonAtSD" in columns["wmsd"]["sql"]


def test_nullable_check_raise_sql_is_documented() -> None:
    from tools.gen_stats_guide import _column_of, _hud_aliases  # noqa: PLC0415

    aliases = _hud_aliases()
    for street in range(1, 5):
        for alias, field in ((f"ccr_opp_{street}", "Chance"), (f"cr_{street}", "Done")):
            column = f"street{street}CheckRaise{field}V2"
            assert _column_of(aliases[alias]) == column
            assert "THEN NULL" in aliases[alias]


def test_generated_files_are_not_stale() -> None:
    spec = importlib.util.spec_from_file_location("gen_stats_guide", ROOT / "tools" / "gen_stats_guide.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_stats_guide"] = module
    spec.loader.exec_module(module)
    data = module.build()
    assert module._render_module(data) == (ROOT / "fpdb_3_legacy" / "stats_guide_data.py").read_text(
        encoding="utf-8"
    ), "run .venv/bin/python tools/gen_stats_guide.py"
    assert module._render_markdown(data) == (ROOT / "docs" / "hud-stats-guide.md").read_text(encoding="utf-8")


def test_guide_search_matches_abbreviation_and_xml_title() -> None:
    from fpdb_3_legacy import GuiStatsInfo as gui  # noqa: PLC0415

    assert gui._matches(_entry("WMsF"), "W$wsF")
    assert gui._matches(_entry("a_freq2"), "a2")
    assert not gui._matches(_entry("wmsd"), "W$wsF")
    assert sum(len(v) for v in gui._grouped_stats().values()) == len(GUIDE["stats"])


@pytest.mark.parametrize("name", ["vpip", "pfr", "wtsd"])
def test_core_stats_have_a_percentage_formula(name: str) -> None:
    assert "× 100" in _entry(name)["formula"]


def test_every_native_stat_has_a_title_and_a_detailed_description() -> None:
    for entry in GUIDE["stats"]:
        if entry["origin"] != "native":
            continue
        assert entry["title"].strip() and entry["detail"].strip(), entry["name"]
        assert len(entry["detail"]) > len(entry["description"]) or entry["name"] in {"playername", "blank"}, entry[
            "name"
        ]


def test_ratio_stats_spell_out_their_formula() -> None:
    for entry in GUIDE["stats"]:
        if entry["origin"] == "native" and "/" in entry["formula"] and entry["status"] != "deprecated":
            assert entry["formula_words"], entry["name"]
            assert "`" not in entry["formula_words"], entry["name"]


def test_wwsf_is_documented_as_an_alias_of_wmsf() -> None:
    assert _entry("wwsf")["alias_of"] == "WMsF"
    assert "Alias" in _entry("wwsf")["note"]
    assert _entry("fold_to_cbet_flop")["alias_of"] == "f_cb1"


def test_cb_ip_and_cb_oop_are_flagged_as_not_split_by_position() -> None:
    from fpdb_3_legacy import Stats  # noqa: PLC0415

    row = {"saw_f": 50, "street1inposition": 20, "cb_1": 9, "cb_opp_1": 30}
    overall = Stats.cb1({1: row}, 1)[0]
    for name in ("cb_ip", "cb_oop"):
        assert Stats.do_stat({1: row}, 1, name)[0] == pytest.approx(overall)
        assert _entry(name)["status"] == "estimate"
        assert "cancels" in _entry(name)["note"]


def test_every_stat_says_which_games_and_variants_it_applies_to() -> None:
    for entry in GUIDE["stats"]:
        assert set(entry["applies"]["variants"]) == {"hold", "stud", "draw"}, entry["name"]
        if entry["status"] not in ("deprecated", "input-missing"):
            assert entry["applies"]["games"], entry["name"]


def test_street_stats_name_the_street_of_each_game_family() -> None:
    cb1 = _entry("cb1")["applies"]["variants"]
    assert cb1 == {"hold": "yes, on the flop", "stud": "yes, on 4th street", "draw": "yes, after the first draw"}
    assert _entry("vpip")["applies"]["variants"]["stud"] == "yes, on 3rd street"
    assert _entry("a_freq4")["applies"]["variants"] == {"hold": "", "stud": "yes, on 7th street", "draw": ""}


def test_stats_derived_from_flop_game_street_names_have_no_stud_or_draw_data() -> None:
    # calcBetFacing and calcBetAmounts key on "FLOP": stud and draw hands never fill them.
    for name in ("f_bet_made", "f_bet_facing", "f_spr", "amt_bet_f"):
        variants = _entry(name)["applies"]["variants"]
        assert variants["hold"] and not variants["stud"] and not variants["draw"], name


def test_tournament_only_and_variant_only_stats() -> None:
    chipev = BY_NAME[("registry", "chipev_tourney")]["applies"]["games"]
    assert len(chipev) == 1 and chipev[0].startswith("Tournaments")
    assert "MTT and SnG" in chipev[0]
    starthands = _entry("starthands")["applies"]["variants"]
    assert starthands["hold"] and not starthands["stud"] and not starthands["draw"]
    analytics_draw = BY_NAME[("analytics", "draw_decision_distribution")]["applies"]["variants"]
    assert analytics_draw == {"hold": "", "stud": "", "draw": "yes"}
    for entry in GUIDE["stats"]:
        if entry["origin"] == "analytics" and entry["name"] in {
            "pat_1",
            "pat_2",
            "pat_3",
            "avg_draw_1",
            "avg_draw_2",
            "avg_draw_3",
            "d1_1",
            "d1_2",
            "d1_3",
            "d2_1",
            "d2_2",
            "d2_3",
            "d3p_1",
            "d3p_2",
            "d3p_3",
            "d3_1",
            "d3_2",
            "d3_3",
            "d4_1",
            "d4_2",
            "d4_3",
            "d5_1",
            "d5_2",
            "d5_3",
            "unknown_draw_1",
            "unknown_draw_2",
            "unknown_draw_3",
        }:
            assert entry["applies"]["variants"] == {"hold": "", "stud": "", "draw": "yes"}, entry["name"]


def test_draw_scalar_guide_picker_uses_compact_titles() -> None:
    average = BY_NAME[("analytics", "avg_draw_1")]
    exchange = BY_NAME[("analytics", "d3p_2")]

    assert average["title"] == "Mean exchange, draw 1"
    assert average["detail"] == "Mean known number of cards exchanged at the first draw."
    assert exchange["title"] == "Exchange 3+, draw 2"


def test_stud_final_street_analytics_are_seven_card_only_and_use_player_hand_units() -> None:
    for name in (
        "stud7_final_street_call_win_frequency_v1",
        "stud7_final_street_call_showdown_coverage_v1",
    ):
        entry = BY_NAME[("analytics", name)]
        variants = entry["applies"]["variants"]
        assert variants["hold"] == ""
        assert variants["draw"] == ""
        assert "Seven Card Stud High" in variants["stud"]
        assert "Seven Card Stud Hi/Lo" in variants["stud"]
        assert "Razz" in variants["stud"]
        assert "excludes Five Card Stud" in variants["stud"]
        assert "Distinct player-hands" in entry["formula_words"]
        assert "decisions matching" not in entry["formula"]


def test_corpus_covers_every_game_family() -> None:
    hands = GUIDE["corpus"]["hands"]
    for base in ("hold", "stud", "draw"):
        assert sum(n for kind, n in hands.items() if kind.endswith(":" + base)) > 100, base


def test_no_stat_reads_an_input_the_hud_queries_do_not_select() -> None:
    # #790: eight stats and two more read keys no query selects (wrong name or case).
    assert [e["name"] for e in GUIDE["stats"] if e["status"] == "input-missing"] == []
    for name in ("bet_frequency_flop", "raise_frequency_turn", "cold_call", "fold_vs_4bet", "float_bet"):
        assert "not selected" not in _entry(name)["sql"], name


def _generator():
    spec = importlib.util.spec_from_file_location("gen_stats_guide", ROOT / "tools" / "gen_stats_guide.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_stats_guide"] = module
    spec.loader.exec_module(module)
    return module


def test_free_text_escaping_neutralizes_html_tags() -> None:
    """A free-text field must never reach the Markdown as a raw HTML tag (#1137).

    Qt's Markdown importer treats ``<name>`` as a raw HTML tag and drops it,
    swallowing the lines around it: the blank stat's ``<blank>`` tooltip ate
    four bullets and truncated every following heading to its code identifier,
    which broke the reader's section anchors.
    """
    module = _generator()
    assert module._esc("<blank>") == "&lt;blank&gt;"
    assert module._esc("a & b < c > d") == "a &amp; b &lt; c &gt; d"


def test_the_generated_guide_carries_no_raw_html_tag_outside_code_spans() -> None:
    import re

    text = (ROOT / "docs" / "hud-stats-guide.md").read_text(encoding="utf-8")
    outside_code = re.sub(r"`[^`\n]*`", "", text)
    assert not re.search(r"<[A-Za-z][^>\n]*>", outside_code), "a raw HTML-looking tag reached the guide"
