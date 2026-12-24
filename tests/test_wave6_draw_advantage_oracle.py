"""Independent, hand-authored Wave 6 oracle over raw decision facts.

Expected cells/counters live in the CSV, not in production functions. Every
row is synthetic unless it explicitly names a repository fixture projection.
"""

from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import (
    classify_heads_up_draw_bet,
    fold_vs_pat,
    summarize_heads_up_draw_decisions,
)
from fpdb_3_legacy.draw_advantage_matrix import (
    DecisionComparison,
    MultiwayOutcome,
    classify_multiway,
    pairwise_matrix_cells,
    summarize_decisions,
)
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
)

LEDGER = Path(__file__).parent / "fixtures" / "draw_advantage_wave6_oracle.csv"
WAVE7_LEDGER = Path(__file__).parent / "fixtures" / "draw_advantage_wave7_oracle.csv"


def _rows() -> list[dict[str, str]]:
    with LEDGER.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _int(value: str) -> int | None:
    if not value or value == "unknown":
        return None
    return int(value)


def _bool(value: str) -> bool | None:
    return {"true": True, "false": False, "unknown": None, "": None}[value]


def _pairs(value: str) -> tuple[tuple[str, int | None], ...]:
    if not value:
        return ()
    output = []
    for pair in value.split("|"):
        player, raw = pair.split(":", 1)
        output.append((player, int(raw) if raw.isdigit() else None))
    return tuple(output)


def _names(value: str) -> tuple[str, ...]:
    if not value or value == "-":
        return ()
    return tuple(value.split("|"))


def _context(row: dict[str, str]) -> SimpleNamespace:
    own_round = _int(row["draw_round"])
    return SimpleNamespace(
        player_id="P0",
        variant=row["variant"],
        draw_number=own_round,
        cards_drawn=_int(row["hero_draw"]),
        opponent_cards_drawn=_pairs(row["opponents_draws"]),
        opponent_draw_rounds=_pairs(row["opponent_rounds"]),
        active_opponents=_names(row["active_opponents"]),
        opponents_able_to_respond=_names(row["responders"]),
        can_check=_bool(row["can_check"]),
        can_bet=_bool(row["can_bet"]),
        can_raise=_bool(row["can_raise"]),
        to_call=_int(row["to_call"]),
        facing_action=row["facing_action"] or None,
        facing_player=row["facing_player"] or None,
        facing_all_in=_bool(row["facing_all_in"]),
        can_call=True,
        can_fold=row["expected_exclusion"] != "fold_not_legal",
    )


def test_ledger_is_explicit_about_provenance_and_unique_decision_ids() -> None:
    rows = _rows()
    assert len(rows) == 56
    assert {row["source_kind"] for row in rows} == {
        "synthetic",
        "native_fixture_projection",
        "native_fixture_control",
    }
    measured = [row["decision_id"] for row in rows if row["metric"] != "draw_provenance"]
    assert all(measured)
    assert len(measured) == len(set(measured))
    assert next(row for row in rows if row["fixture_id"] == "N01")["fixture_ref"].endswith("#first-draw-betting")
    assert next(row for row in rows if row["fixture_id"] == "N02")["fixture_ref"].endswith("#second-draw-betting")


@pytest.mark.parametrize("fixture_id", [f"O{i:02d}" for i in range(1, 22)] + ["O23"])
def test_opening_classifier_matches_hand_authored_cell_oracles(fixture_id: str) -> None:
    row = next(item for item in _rows() if item["fixture_id"] == fixture_id)
    result = classify_heads_up_draw_bet(_context(row), row["action"])

    assert result.eligible is (row["expected_eligible"] == "true"), fixture_id
    if result.eligible:
        assert result.cell == row["expected_cell"], fixture_id
        assert result.bet is (row["expected_bet"] == "true"), fixture_id
        assert result.pat_vs_draw is (row["expected_pat_vs_draw"] == "true"), fixture_id
    else:
        assert result.reason == row["expected_exclusion"], fixture_id



@pytest.mark.parametrize("fixture_id", ["O24", "O25", "O26"])
def test_native_variant_exchange_bounds_are_variant_specific(fixture_id: str) -> None:
    row = next(item for item in _rows() if item["fixture_id"] == fixture_id)
    result = classify_heads_up_draw_bet(_context(row), row["action"])

    assert result.eligible is (row["expected_eligible"] == "true"), fixture_id
    if result.eligible:
        assert result.cell == row["expected_cell"], fixture_id
    else:
        assert result.reason == row["expected_exclusion"], fixture_id


def test_opening_classifier_rejects_variant_overdraw_as_unknown() -> None:
    row = next(item for item in _rows() if item["fixture_id"] == "O22")
    result = classify_heads_up_draw_bet(_context(row), row["action"])

    # 2-7 Triple Draw deals five cards; an exchange count of six is corrupt.
    # The shared opening classifier rejects this impossible count as UNKNOWN.
    assert result.eligible is False
    assert result.reason == "own_draw_invalid"


@pytest.mark.parametrize("fixture_id", [f"F{i:02d}" for i in range(1, 15)])
def test_fold_vs_pat_matches_hand_authored_response_oracles(fixture_id: str) -> None:
    row = next(item for item in _rows() if item["fixture_id"] == fixture_id)
    result = fold_vs_pat(_context(row), row["action"])

    # Wave 7 supersedes the old F05 expectation: an observed raise is a
    # non-fold response even when the profile cannot prove raise rights.
    if fixture_id == "F05":
        with WAVE7_LEDGER.open(newline="", encoding="utf-8") as handle:
            wave7 = next(
                item
                for item in csv.DictReader(handle)
                if item["case_id"] == "fold_raise_unknown"
            )
        assert result.eligible is True
        assert result.bet is False
        assert int(wave7["denominator"]) == 1
        assert int(wave7["unknown"]) == 0
        return

    assert result.eligible is (row["expected_eligible"] == "true"), fixture_id
    if result.eligible:
        assert result.bet is (row["expected_bet"] == "true"), fixture_id
    else:
        assert result.reason == row["expected_exclusion"], fixture_id


@pytest.mark.parametrize("fixture_id", [f"M{i:02d}" for i in range(1, 8)] + ["N01", "N02"])
def test_exact_multiway_matrix_matches_independent_ledger(fixture_id: str) -> None:
    row = next(item for item in _rows() if item["fixture_id"] == fixture_id)
    opponents = dict(_pairs(row["opponents_draws"]))
    hero = _int(row["hero_draw"])

    observed = classify_multiway(hero, opponents, row["variant"])
    assert observed is MultiwayOutcome(row["expected_matrix"]), fixture_id

    pair_cells = pairwise_matrix_cells(hero, opponents, row["variant"])
    assert "|".join(cell.outcome.value for cell in pair_cells) == row["expected_pair_outcomes"], fixture_id


def test_matrix_pairs_collapse_to_one_decision_and_reject_join_fanout() -> None:
    row = next(item for item in _rows() if item["fixture_id"] == "M02")
    one_decision = DecisionComparison(
        row["decision_id"],
        _int(row["hero_draw"]),
        dict(_pairs(row["opponents_draws"])),
        row["variant"],
    )
    assert sum(summarize_decisions([one_decision]).values()) == 1
    with pytest.raises(ValueError, match="duplicate decision_id"):
        summarize_decisions([one_decision, one_decision])


def test_opening_rates_keep_2_7_and_a5_in_separate_variant_buckets() -> None:
    rows = {row["fixture_id"]: row for row in _rows()}
    decisions = [
        (_context(rows["O02"]), rows["O02"]["action"]),
        (_context(rows["O23"]), rows["O23"]["action"]),
    ]
    summary = summarize_heads_up_draw_decisions(decisions)

    assert set(summary) == {"27_td", "a5_td"}
    assert summary["27_td"]["bet_draw_advantage"]["numerator"] == 1
    assert summary["a5_td"]["bet_draw_disadvantage"]["numerator"] == 1


def _response_context(row: dict[str, str]) -> SimpleNamespace:
    hero_draw = _int(row["hero_draw"])
    bettor_draws = _pairs(row["opponents_draws"])
    bettor_rounds = _pairs(row["opponent_rounds"])
    prior = ()
    if row["metric"] == "check_raise_draw_disadvantage":
        prior = (
            DrawBettingAction(1, "P0", "checks"),
            DrawBettingAction(2, "V0", "bets"),
            DrawBettingAction(3, "V1", "calls"),
        )
    return SimpleNamespace(
        player_id="P0",
        variant=row["variant"],
        draw_number=_int(row["draw_round"]),
        cards_drawn=hero_draw,
        opponent_cards_drawn=bettor_draws,
        opponent_draw_rounds=bettor_rounds,
        active_opponents=_names(row["active_opponents"]),
        opponents_able_to_respond=_names(row["responders"]),
        facing_player=row["facing_player"] or None,
        facing_action=row["facing_action"] or None,
        to_call=_int(row["to_call"]),
        action_no=15,
        prior_actions=prior,
        can_raise=_bool(row["can_raise"]),
        can_call=True,
        can_fold=True,
        rule_version="oracle-fixed-limit-v1",
    )


@pytest.mark.parametrize("fixture_id", ["R01", "R02", "R03", "C01", "C02", "C03"])
def test_raise_response_metrics_match_hand_authored_legal_oracles(fixture_id: str) -> None:
    row = next(item for item in _rows() if item["fixture_id"] == fixture_id)
    context = _response_context(row)
    classify = (
        classify_raise_pat_vs_draw
        if row["metric"] == "raise_pat_vs_draw"
        else classify_check_raise_draw_disadvantage
    )
    result = classify(context, row["action"])

    assert result.eligible is (row["expected_eligible"] == "true"), fixture_id
    if result.eligible:
        assert result.numerator is (row["expected_bet"] == "true"), fixture_id
        assert result.rule_version == "oracle-fixed-limit-v1"
    else:
        assert result.reason is not None
        assert result.reason.endswith(row["expected_exclusion"]), fixture_id


def test_zero_discard_native_control_is_not_a_pat_or_triple_draw_opportunity() -> None:
    row = next(item for item in _rows() if item["fixture_id"] == "N03")
    assert row["source_kind"] == "native_fixture_control"
    assert row["variant"] == "5card_draw"
    assert row["hero_draw"] == "unknown"
    assert row["expected_exclusion"] == "zero_discard_not_pat"


def test_current_round_count_wins_over_any_future_card_annotation() -> None:
    row = next(item for item in _rows() if item["fixture_id"] == "O02")
    context = _context(row)
    context.future_opponent_cards_drawn = (("V0", 0),)

    result = classify_heads_up_draw_bet(context, row["action"])

    assert result.cell == "advantage"  # current round is PAT vs D1
    assert result.pat_vs_draw is True
    assert result.bet is True


def test_opening_summary_counts_one_decision_and_unknown_separately() -> None:
    rows = {row["fixture_id"]: row for row in _rows()}
    unknown_decision = (_context(rows["O15"]), rows["O15"]["action"])
    measured_decision = (_context(rows["O02"]), rows["O02"]["action"])
    summary = summarize_heads_up_draw_decisions([unknown_decision, measured_decision])

    counters = summary["27_td"]["bet_draw_advantage"]
    assert counters == {"numerator": 1, "denominator": 1, "unknown": 1, "unsupported": 0}


def test_the_oracle_contains_no_real_player_names() -> None:
    text = LEDGER.read_text(encoding="utf-8")
    assert "rumble1111" not in text
    assert "cypis28" not in text
    assert "bakter9" not in text
    assert "Eisenherz73" not in text
