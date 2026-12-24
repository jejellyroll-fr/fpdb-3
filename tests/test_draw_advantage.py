from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import (
    classify_heads_up_draw_bet,
    estimate_draw_rate,
    fold_vs_pat,
    summarize_heads_up_draw_decisions,
)


def context(
    own,
    opponent,
    *,
    to_call=0,
    facing=None,
    active=("Villain",),
    bettor="Villain",
    variant="27_td",
    facing_all_in=False,
):
    return SimpleNamespace(
        cards_drawn=own,
        opponent_cards_drawn=(("Villain", opponent),),
        active_opponents=active,
        to_call=to_call,
        facing_action=facing,
        facing_player=bettor,
        facing_all_in=facing_all_in,
        can_check=to_call == 0,
        draw_number=1,
        opponent_draw_rounds=(("Villain", 1),),
        variant=variant,
        opponents_able_to_respond=active,
        can_bet=True,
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


def test_heads_up_draw_bet_rejects_counts_outside_variant_hand_size():
    own_overdraw = classify_heads_up_draw_bet(context(6, 2), "bets")
    opponent_overdraw = classify_heads_up_draw_bet(context(2, 6), "bets")
    badugi_overdraw = classify_heads_up_draw_bet(context(5, 2, variant="badugi"), "bets")
    unsupported_variant = classify_heads_up_draw_bet(context(1, 2, variant="unknown"), "bets")

    assert not own_overdraw.eligible and own_overdraw.reason == "own_draw_invalid"
    assert not opponent_overdraw.eligible and opponent_overdraw.reason == "opponent_draw_invalid"
    assert not badugi_overdraw.eligible and badugi_overdraw.reason == "own_draw_invalid"
    assert not unsupported_variant.eligible and unsupported_variant.reason == "variant_unsupported"
    assert classify_heads_up_draw_bet(context(4, 3, variant="badugi"), "bets").eligible


def test_checked_to_choice_counts_bet_and_check_in_denominator():
    assert classify_heads_up_draw_bet(context(1, 2), "checks").eligible is True
    assert classify_heads_up_draw_bet(context(1, 2), "checks").bet is False


@pytest.mark.parametrize("action_type", ["bets", "checks"])
@pytest.mark.parametrize(
    ("can_bet", "eligible", "reason"),
    [(True, True, None), (False, False, "cannot_bet"), (None, False, "bet_eligibility_unknown")],
)
def test_opening_bet_and_check_share_the_pre_action_bet_gate(action_type, can_bet, eligible, reason):
    ctx = context(1, 2)
    ctx = SimpleNamespace(**{**ctx.__dict__, "can_bet": can_bet})

    result = classify_heads_up_draw_bet(ctx, action_type)

    assert result.eligible is eligible
    assert result.reason == reason


@pytest.mark.parametrize("count", [None])
def test_unknown_opponent_count_is_excluded(count):
    result = classify_heads_up_draw_bet(context(1, count), "bets")
    assert result.eligible is False
    assert result.reason == "opponent_draw_unknown"


def test_opponent_count_must_belong_to_the_sole_active_opponent():
    ctx = context(1, 2)
    ctx = SimpleNamespace(
        **{
            **ctx.__dict__,
            "opponent_cards_drawn": (("Other Player", 2),),
            "opponent_draw_rounds": (("Other Player", 1),),
        }
    )
    result = classify_heads_up_draw_bet(ctx, "bets")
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


def test_missing_bet_or_responder_eligibility_stays_unknown():
    ctx = context(1, 2)
    missing_bet = SimpleNamespace(**{key: value for key, value in ctx.__dict__.items() if key != "can_bet"})
    assert classify_heads_up_draw_bet(missing_bet, "checks").reason == "bet_eligibility_unknown"
    missing_responder = SimpleNamespace(
        **{key: value for key, value in ctx.__dict__.items() if key != "opponents_able_to_respond"}
    )
    assert classify_heads_up_draw_bet(missing_responder, "bets").reason == "response_eligibility_unknown"


def test_missing_check_or_call_eligibility_stays_unknown():
    ctx = context(1, 2)
    missing_check = SimpleNamespace(**{key: value for key, value in ctx.__dict__.items() if key != "can_check"})
    missing_call = SimpleNamespace(**{**ctx.__dict__, "to_call": None})
    assert classify_heads_up_draw_bet(missing_check, "bets").reason == "check_eligibility_unknown"
    assert classify_heads_up_draw_bet(missing_call, "bets").reason == "call_amount_unknown"


@pytest.mark.parametrize("own, other", [(-1, 2), (1, -1)])
def test_negative_exchange_counts_remain_unknown(own, other):
    result = classify_heads_up_draw_bet(context(own, other), "bets")
    assert result.eligible is False
    assert result.reason in {"own_draw_unknown", "opponent_draw_unknown"}


def test_fold_vs_known_pat_bettor_only():
    ctx = context(1, 0, to_call=50, facing="bets")
    assert fold_vs_pat(ctx, "folds").bet is True
    assert fold_vs_pat(ctx, "calls").bet is False
    assert fold_vs_pat(context(1, 2, to_call=50, facing="bets"), "folds").eligible is False


def test_fold_vs_pat_includes_a_fold_or_call_to_a_known_pat_short_all_in_bet():
    all_in_bet = context(1, 0, to_call=50, facing="bets", facing_all_in=True)

    assert fold_vs_pat(all_in_bet, "folds").eligible is True
    assert fold_vs_pat(all_in_bet, "calls").eligible is True


def test_fold_vs_pat_excludes_fold_facing_a_short_all_in_raise():
    short_all_in_raise = context(1, 0, to_call=50, facing="raises", facing_all_in=True)

    result = fold_vs_pat(short_all_in_raise, "folds")

    assert result.eligible is False
    assert result.reason == "facing_action_not_opening_bet"


@pytest.mark.parametrize(
    ("action_type", "legal_field", "reason"),
    [("folds", "can_fold", "fold_not_legal"), ("calls", "can_call", "call_not_legal")],
)
def test_fold_vs_pat_rejects_an_explicitly_illegal_fold_or_call(action_type, legal_field, reason):
    ctx = context(1, 0, to_call=50, facing="bets")
    ctx = SimpleNamespace(**{**ctx.__dict__, legal_field: False})

    result = fold_vs_pat(ctx, action_type)

    assert result.eligible is False
    assert result.reason == reason


@pytest.mark.parametrize(
    ("can_raise", "eligible", "reason"),
    [(True, True, None), (False, False, "raise_not_legal"), (None, True, None)],
)
def test_observed_raise_to_pat_bet_counts_as_fold_metric_response(can_raise, eligible, reason):
    ctx = context(1, 0, to_call=50, facing="bets")
    ctx = SimpleNamespace(**{**ctx.__dict__, "can_raise": can_raise})

    result = fold_vs_pat(ctx, "raises")

    assert result.eligible is eligible
    assert result.reason == reason


@pytest.mark.parametrize("can_raise", [True, None])
def test_fold_vs_pat_counts_observed_folds_calls_and_raises_with_unknown_raise_rights(can_raise):
    # 40 folds, 40 calls and 20 raises. Raise legality is a separate
    # opportunity property; an observed raise still belongs in this response
    # denominator when the room-specific right is unknown.
    decisions = []
    for action_type, count in (("folds", 40), ("calls", 40), ("raises", 20)):
        for _ in range(count):
            ctx = context(1, 0, to_call=50, facing="bets")
            if action_type == "raises":
                ctx = SimpleNamespace(**{**ctx.__dict__, "can_raise": can_raise})
            decisions.append((ctx, action_type))

    counts = summarize_heads_up_draw_decisions(decisions)["27_td"]["fold_vs_pat"]

    assert counts == {"numerator": 40, "denominator": 100, "unknown": 0, "unsupported": 0}
    estimate = estimate_draw_rate(counts)
    assert estimate.rate == 0.4


def test_explicitly_impossible_observed_response_is_unknown_not_unsupported():
    impossible_raise = context(1, 0, to_call=50, facing="bets")
    impossible_raise = SimpleNamespace(**{**impossible_raise.__dict__, "can_raise": False})
    impossible_fold = context(1, 0, to_call=50, facing="bets")
    impossible_fold = SimpleNamespace(**{**impossible_fold.__dict__, "can_fold": False})
    impossible_call = context(1, 0, to_call=50, facing="bets")
    impossible_call = SimpleNamespace(**{**impossible_call.__dict__, "can_call": False})

    counts = summarize_heads_up_draw_decisions(
        [(impossible_raise, "raises"), (impossible_fold, "folds"), (impossible_call, "calls")]
    )["27_td"]["fold_vs_pat"]

    assert counts == {"numerator": 0, "denominator": 0, "unknown": 3, "unsupported": 0}
    assert estimate_draw_rate(counts).state == "unknown"


def test_fold_vs_pat_summary_excludes_fold_facing_a_raise():
    # Main A: Hero calls the known pat player's opening bet. This is one
    # eligible non-fold response. Main B: Hero folds to a raise after opening;
    # that must not be another Fold-vs-Pat opening-bet opportunity.
    call_to_open = context(1, 0, to_call=50, facing="bets")
    fold_to_raise = context(1, 0, to_call=100, facing="raises")

    summary = summarize_heads_up_draw_decisions(
        [(call_to_open, "calls"), (fold_to_raise, "folds")]
    )

    assert summary["27_td"]["fold_vs_pat"] == {
        "numerator": 0,
        "denominator": 1,
        "unknown": 0,
        "unsupported": 1,
    }


def test_fold_vs_pat_rejects_multiway_and_inactive_bettor():
    multiway = context(1, 0, to_call=50, facing="bets", active=("Villain", "Third"))
    assert fold_vs_pat(multiway, "folds").reason == "not_heads_up"
    inactive = context(1, 0, to_call=50, facing="bets", bettor="Gone")
    assert fold_vs_pat(inactive, "folds").reason == "bettor_not_active"


def test_fold_vs_pat_requires_the_facing_bettors_own_pat_observation():
    ctx = context(1, 0, to_call=50, facing="bets")
    mismatched = SimpleNamespace(
        **{**ctx.__dict__, "opponent_cards_drawn": (("Other Player", 0),)}
    )
    result = fold_vs_pat(mismatched, "folds")
    assert result.eligible is False
    assert result.reason == "bettor_draw_unknown"

    duplicated = SimpleNamespace(
        **{**ctx.__dict__, "opponent_cards_drawn": (("Villain", 0), ("Villain", 1))}
    )
    duplicate_result = fold_vs_pat(duplicated, "folds")
    assert duplicate_result.eligible is False
    assert duplicate_result.reason == "bettor_draw_ambiguous"

    counts = summarize_heads_up_draw_decisions([(duplicated, "folds")])["27_td"]["fold_vs_pat"]
    assert counts == {"numerator": 0, "denominator": 0, "unknown": 1, "unsupported": 0}


def test_negative_bettor_count_is_unknown_not_pat():
    result = fold_vs_pat(context(1, -1, to_call=50, facing="bets"), "folds")
    assert result.eligible is False
    assert result.reason == "bettor_draw_unknown"


def test_missing_facing_action_is_unknown_not_an_unsupported_non_bet():
    ctx = context(1, 0, to_call=50, facing=None)
    result = fold_vs_pat(ctx, "folds")
    assert result.eligible is False
    assert result.reason == "facing_action_unknown"


def test_opening_decisions_without_a_facing_action_are_unsupported_not_unknown():
    opening = context(1, 0)
    assert fold_vs_pat(opening, "checks").reason == "not_response"
    assert fold_vs_pat(opening, "folds").reason == "not_facing_bet"

    summary = summarize_heads_up_draw_decisions([(opening, "checks"), (opening, "bets")])
    counts = summary["27_td"]["fold_vs_pat"]

    assert counts == {"numerator": 0, "denominator": 0, "unknown": 0, "unsupported": 2}
    assert estimate_draw_rate(counts).state == "unsupported"


def test_research_summary_uses_conditional_denominators_and_variant_buckets():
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
    # Independent ledger: only cell decisions enter each denominator.
    expected = {
        "bet_draw_advantage": {"numerator": 3, "denominator": 3, "unknown": 1, "unsupported": 0},
        "bet_draw_disadvantage": {"numerator": 0, "denominator": 2, "unknown": 1, "unsupported": 0},
        "bet_equal_draw": {"numerator": 1, "denominator": 2, "unknown": 1, "unsupported": 0},
        "bet_pat_vs_draw": {"numerator": 1, "denominator": 1, "unknown": 1, "unsupported": 0},
    }
    assert {name: summary["27_td"][name] for name in expected} == expected


def test_unknown_opening_right_excludes_bets_and_checks_symmetrically():
    known_bet = context(1, 2)
    unknown_check = SimpleNamespace(**{**context(1, 2).__dict__, "can_bet": None})
    unknown_bet = SimpleNamespace(**{**context(2, 1).__dict__, "can_bet": None})

    summary = summarize_heads_up_draw_decisions(
        [(known_bet, "bets"), (unknown_check, "checks"), (unknown_bet, "bets")]
    )

    assert summary["27_td"]["bet_draw_advantage"] == {
        "numerator": 1,
        "denominator": 1,
        "unknown": 2,
        "unsupported": 0,
    }
    assert summary["27_td"]["bet_draw_disadvantage"] == {
        "numerator": 0,
        "denominator": 0,
        "unknown": 2,
        "unsupported": 0,
    }


def test_summary_never_pools_variants():
    summary = summarize_heads_up_draw_decisions(
        [(context(1, 2, variant="27_td"), "bets"), (context(1, 2, variant="a5_td"), "checks")]
    )
    assert summary["27_td"]["bet_draw_advantage"]["denominator"] == 1
    assert summary["a5_td"]["bet_draw_advantage"]["denominator"] == 1
    assert set(summary) == {"27_td", "a5_td"}


@pytest.mark.parametrize(
    ("counts", "minimum", "state"),
    [
        ({"numerator": 0, "denominator": 0, "unknown": 1, "unsupported": 0}, 1, "unknown"),
        ({"numerator": 0, "denominator": 0, "unknown": 0, "unsupported": 1}, 1, "unsupported"),
        ({"numerator": 0, "denominator": 1, "unknown": 0, "unsupported": 0}, 2, "below_sample"),
    ],
)
def test_unknown_unsupported_and_low_sample_rates_are_not_zero(counts, minimum, state):
    estimate = estimate_draw_rate(counts, min_sample=minimum)
    assert estimate.state == state
    assert estimate.rate is None


def test_zero_rate_is_returned_only_for_an_adequate_known_sample():
    estimate = estimate_draw_rate(
        {"numerator": 0, "denominator": 2, "unknown": 1, "unsupported": 1},
        min_sample=2,
    )
    assert estimate.state == "ok"
    assert estimate.rate == 0


def test_fold_vs_pat_summary_counts_only_headsup_responses_to_known_pat():
    valid_pat_fold = context(1, 0, to_call=50, facing="bets")
    valid_pat_call = context(1, 0, to_call=50, facing="bets")
    non_pat_fold = context(1, 2, to_call=50, facing="bets")
    unknown_pat_fold = context(1, None, to_call=50, facing="bets")
    multiway_pat_fold = context(1, 0, to_call=50, facing="bets", active=("Villain", "Third"))

    summary = summarize_heads_up_draw_decisions(
        [
            (valid_pat_fold, "folds"),
            (valid_pat_call, "calls"),
            (non_pat_fold, "folds"),
            (unknown_pat_fold, "folds"),
            (multiway_pat_fold, "folds"),
        ]
    )

    assert summary["27_td"]["fold_vs_pat"] == {
        "numerator": 1,
        "denominator": 2,
        "unknown": 1,
        "unsupported": 2,
    }


@pytest.mark.parametrize(
    ("own", "other", "variant", "reason", "state"),
    [
        (6, 1, "27_td", "own_draw_invalid", "unknown"),
        (1, 6, "27_td", "opponent_draw_invalid", "unknown"),
        (1, 2, None, "draw_variant_unknown", "unknown"),
        (1, 2, "stud_hi", "variant_unsupported", "unsupported"),
    ],
)
def test_invalid_or_unresolved_opening_draw_evidence_has_truthful_coverage_state(
    own, other, variant, reason, state
):
    result = classify_heads_up_draw_bet(context(own, other, variant=variant), "bets")
    assert result.reason == reason

    variant_key = str(variant or "UNKNOWN")
    counts = summarize_heads_up_draw_decisions([(context(own, other, variant=variant), "bets")])[variant_key][
        "bet_draw_advantage"
    ]
    expected_coverage = {"unknown": 1, "unsupported": 0} if state == "unknown" else {
        "unknown": 0,
        "unsupported": 1,
    }
    assert counts == {"numerator": 0, "denominator": 0, **expected_coverage}
    assert estimate_draw_rate(counts).state == state
