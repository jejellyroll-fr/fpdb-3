"""Independent Wave 7 oracle cases for aggregate counts and rate states.

Expected rows are hand-authored in ``draw_advantage_wave7_oracle.csv``. They
are intentionally not derived from classifier or estimator output.
"""

from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import (
    classify_heads_up_draw_bet,
    estimate_draw_rate,
    summarize_heads_up_draw_decisions,
)
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
)

WAVE6 = Path(__file__).parent / "fixtures" / "draw_advantage_wave6_oracle.csv"
WAVE7 = Path(__file__).parent / "fixtures" / "draw_advantage_wave7_oracle.csv"


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _legacy_rows() -> dict[str, dict[str, str]]:
    return {row["fixture_id"]: row for row in _read(WAVE6)}


def _int(value: str) -> int | None:
    if not value or value == "unknown":
        return None
    return int(value)


def _bool(value: str) -> bool | None:
    return {"true": True, "false": False, "unknown": None, "": None}[value]


def _pairs(value: str) -> tuple[tuple[str, int | None], ...]:
    if not value:
        return ()
    return tuple(
        (name, int(count) if count.isdigit() else None)
        for name, count in (pair.split(":", 1) for pair in value.split("|"))
    )


def _names(value: str) -> tuple[str, ...]:
    return tuple(value.split("|")) if value else ()


def _context(row: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(
        player_id="P0",
        variant=row["variant"],
        draw_number=_int(row["draw_round"]),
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
        can_fold=True,
    )


def _response_context(row: dict[str, str]) -> SimpleNamespace:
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
        cards_drawn=_int(row["hero_draw"]),
        opponent_cards_drawn=_pairs(row["opponents_draws"]),
        opponent_draw_rounds=_pairs(row["opponent_rounds"]),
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


def _expected(row: dict[str, str]) -> dict[str, int]:
    return {
        key: int(row[key])
        for key in ("numerator", "denominator", "unknown", "unsupported")
    }


def test_wave7_oracle_lists_all_seven_separate_statistical_contracts() -> None:
    metrics = {row["metric"] for row in _read(WAVE7)}
    assert metrics == {
        "bet_draw_advantage",
        "bet_draw_disadvantage",
        "bet_equal_draw",
        "bet_pat_vs_draw",
        "fold_vs_pat",
        "raise_pat_vs_draw",
        "check_raise_draw_disadvantage",
    }


@pytest.mark.parametrize(
    ("case_id", "fixture_id"),
    [
        ("opening_equal", "O01"),
        ("opening_advantage", "O02"),
        ("opening_disadvantage", "O03"),
        ("pat_vs_draw", "O02"),
    ],
)
def test_wave7_opening_rows_match_independent_aggregate_oracle(
    case_id: str, fixture_id: str
) -> None:
    expected = next(row for row in _read(WAVE7) if row["case_id"] == case_id)
    source = _legacy_rows()[fixture_id]
    summary = summarize_heads_up_draw_decisions([(_context(source), source["action"])])

    observed = summary["27_td"][expected["metric"]]
    assert observed == _expected(expected)
    rate = estimate_draw_rate(observed)
    assert rate.state == expected["state"]
    assert rate.rate == float(expected["rate"])


def test_fold_vs_pat_40_40_20_hand_authored_response_population() -> None:
    expected = next(
        row for row in _read(WAVE7) if row["case_id"] == "fold_pat_mix_40_40_20"
    )
    rows = _legacy_rows()
    decisions = [
        (_context(rows[fixture_id]), rows[fixture_id]["action"])
        for fixture_id, repeat in (("F02", 40), ("F01", 40), ("F05", 20))
        for _ in range(repeat)
    ]

    observed = summarize_heads_up_draw_decisions(decisions)["27_td"]["fold_vs_pat"]
    assert observed == _expected(expected)
    rate = estimate_draw_rate(observed)
    assert rate.state == expected["state"]
    assert rate.rate == float(expected["rate"])


@pytest.mark.parametrize(
    ("case_id", "fixture_id", "classifier"),
    [
        ("raise_pat_vs_draw", "R01", classify_raise_pat_vs_draw),
        (
            "check_raise_disadvantage",
            "C01",
            classify_check_raise_draw_disadvantage,
        ),
    ],
)
def test_wave7_response_positive_rows_match_independent_oracle(
    case_id: str, fixture_id: str, classifier
) -> None:
    expected = next(row for row in _read(WAVE7) if row["case_id"] == case_id)
    source = _legacy_rows()[fixture_id]
    result = classifier(_response_context(source), source["action"])

    assert result.eligible is True
    assert result.numerator is True
    assert result.rule_version == "oracle-fixed-limit-v1"
    assert _expected(expected) == {
        "numerator": 1,
        "denominator": 1,
        "unknown": 0,
        "unsupported": 0,
    }


@pytest.mark.parametrize(
    ("case_id", "variant", "expected_reason"),
    [
        ("missing_variant", "", "draw_variant_unknown"),
        ("unsupported_variant", "unsupported_variant", "variant_unsupported"),
    ],
)
def test_missing_and_explicitly_unsupported_variant_keep_distinct_states(
    case_id: str, variant: str, expected_reason: str
) -> None:
    expected = next(row for row in _read(WAVE7) if row["case_id"] == case_id)
    source = _legacy_rows()["O02"]
    context = _context(source)
    context.variant = variant

    result = classify_heads_up_draw_bet(context, source["action"])
    assert result.eligible is False
    assert result.reason == expected_reason

    rate = estimate_draw_rate(_expected(expected))
    assert rate.state == expected["state"]
    assert rate.rate is None


def test_minimum_sample_applies_after_count_aggregation_without_erasing_rate() -> None:
    expected = next(row for row in _read(WAVE7) if row["case_id"] == "below_sample")
    counts = _expected(expected)

    rate = estimate_draw_rate(counts, min_sample=3)
    assert rate.state == expected["state"]
    assert rate.rate is None
    assert rate.numerator == 1
    assert rate.denominator == 2

