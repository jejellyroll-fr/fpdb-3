from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import (
    classify_heads_up_draw_bet,
    fold_vs_pat,
    summarize_heads_up_draw_decisions,
)


def context(own, opponent, *, to_call=0, facing=None, active=("Villain",), bettor="Villain"):
    return SimpleNamespace(
        cards_drawn=own,
        opponent_cards_drawn=(("Villain", opponent),),
        active_opponents=active,
        to_call=to_call,
        facing_action=facing,
        facing_player=bettor,
        can_check=to_call == 0,
        draw_number=1,
        opponent_draw_rounds=(("Villain", 1),),
    )


@pytest.mark.parametrize(
    ("own", "other", "cell", "pat_vs_draw"),
    [(0, 0, "equal", False), (0, 1, "advantage", True), (1, 0, "disadvantage", False), (1, 2, "advantage", False), (2, 1, "disadvantage", False), (2, 2, "equal", False), (3, 4, "advantage", False)],
)
def test_exact_heads_up_exchange_counts(own, other, cell, pat_vs_draw):
    result = classify_heads_up_draw_bet(context(own, other), "bets")
    assert result.eligible is True
    assert result.cell == cell
    assert result.pat_vs_draw is pat_vs_draw
    assert result.bet is True


def test_checked_to_choice_counts_bet_and_check_in_denominator():
    assert classify_heads_up_draw_bet(context(1, 2), "checks").eligible is True
    assert classify_heads_up_draw_bet(context(1, 2), "checks").bet is False


@pytest.mark.parametrize("count", [None])
def test_unknown_opponent_count_is_excluded(count):
    result = classify_heads_up_draw_bet(context(1, count), "bets")
    assert result.eligible is False
    assert result.reason == "opponent_draw_unknown"


def test_missing_or_different_opponent_round_is_unknown():
    ctx = context(1, 2)
    ctx = SimpleNamespace(**{**ctx.__dict__, "opponent_draw_rounds": (("Villain", 2),)})
    result = classify_heads_up_draw_bet(ctx, "bets")
    assert result.eligible is False
    assert result.reason == "opponent_round_unknown_or_mismatched"


def test_facing_bet_is_not_an_open_bet_opportunity():
    result = classify_heads_up_draw_bet(context(1, 2, to_call=50, facing="bets"), "calls")
    assert result.eligible is False
    assert result.reason == "facing_wager"


def test_multiway_is_not_collapsed_to_heads_up():
    result = classify_heads_up_draw_bet(context(1, 2, active=("Villain", "Third")), "bets")
    assert result.eligible is False
    assert result.reason == "not_heads_up"


def test_fold_vs_known_pat_bettor_only():
    ctx = context(1, 0, to_call=50, facing="bets")
    assert fold_vs_pat(ctx, "folds").bet is True
    assert fold_vs_pat(ctx, "calls").bet is False
    assert fold_vs_pat(context(1, 2, to_call=50, facing="bets"), "folds").eligible is False


def test_research_summary_reconciles_exact_hu_fixture_matrix():
    # One action per cell. Bets: D1/D2, D2/D1, D3/D4 and PAT/D1.
    matrix = [
        (context(0, 0), "checks"),
        (context(0, 1), "bets"),
        (context(1, 0), "checks"),
        (context(1, 2), "bets"),
        (context(2, 1), "checks"),
        (context(2, 2), "bets"),
        (context(3, 4), "bets"),
        (context(1, None), "checks"),
    ]
    summary = summarize_heads_up_draw_decisions(matrix)
    assert summary["bet_draw_advantage"] == {"numerator": 3, "denominator": 7, "unknown": 1}
    assert summary["bet_draw_disadvantage"] == {"numerator": 0, "denominator": 7, "unknown": 1}
    assert summary["bet_equal_draw"] == {"numerator": 1, "denominator": 7, "unknown": 1}
    assert summary["bet_pat_vs_draw"] == {"numerator": 1, "denominator": 7, "unknown": 1}
