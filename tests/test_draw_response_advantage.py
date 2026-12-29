from __future__ import annotations

from types import SimpleNamespace

from fpdb_3_legacy.draw_advantage import fold_vs_pat
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
    summarize_draw_raise_responses,
)


def decision(
    *,
    hero_draw: int | None = 0,
    bettor_draw: int | None = 2,
    round_no: int | None = 1,
    bettor_round: int | None = 1,
    facing: str | None = "bets",
    facing_player: str | None = "Villain",
    action_no: int | None = 4,
    can_raise: bool | None = True,
    active=("Villain",),
    prior=(),
    to_call: int | None = 1,
):
    return SimpleNamespace(
        player_id="Hero",
        variant="27_td",
        draw_number=round_no,
        cards_drawn=hero_draw,
        opponent_cards_drawn=(("Villain", bettor_draw),),
        opponent_draw_rounds=(("Villain", bettor_round),),
        active_opponents=active,
        opponents_able_to_respond=active,
        facing_action=facing,
        facing_player=facing_player,
        action_no=action_no,
        can_raise=can_raise,
        rule_version="fixture-fixed-limit-v1",
        can_call=True,
        can_fold=True,
        to_call=to_call,
        prior_actions=tuple(prior),
    )


def test_raise_pat_vs_draw_requires_explicit_pat_and_positive_same_round_draw() -> None:
    result = classify_raise_pat_vs_draw(decision(), "raises")
    assert (result.eligible, result.numerator, result.reason) == (True, True, None)

    no_pat = classify_raise_pat_vs_draw(decision(hero_draw=None), "raises")
    assert no_pat.eligible is False
    assert no_pat.reason == "unknown_hero_draw_count"

    zero_discard_without_pat_provenance = classify_raise_pat_vs_draw(decision(hero_draw=None), "raises")
    assert zero_discard_without_pat_provenance.reason == "unknown_hero_draw_count"


def test_raise_pat_vs_draw_excludes_wrong_round_bettor_identity_and_non_pat() -> None:
    wrong_round = classify_raise_pat_vs_draw(decision(bettor_round=2), "raises")
    assert wrong_round.reason == "unknown_bettor_round"

    wrong_actor = classify_raise_pat_vs_draw(decision(facing_player="Other"), "raises")
    assert wrong_actor.reason == "unsupported_bettor_not_active"

    drew_one = classify_raise_pat_vs_draw(decision(hero_draw=1), "raises")
    assert drew_one.reason == "unsupported_hero_not_pat"


def test_raise_pat_vs_draw_requires_known_legal_raise_and_opening_bet() -> None:
    closed = classify_raise_pat_vs_draw(decision(can_raise=False), "calls")
    assert closed.reason == "unsupported_raise_not_legal"

    unknown = classify_raise_pat_vs_draw(decision(can_raise=None), "calls")
    assert unknown.reason == "unknown_raise_eligibility"

    facing_raise = classify_raise_pat_vs_draw(decision(facing="raises"), "raises")
    assert facing_raise.reason == "unsupported_not_facing_opening_bet"


def test_multiway_pat_raise_is_attributed_to_opening_bettor_after_callers() -> None:
    prior = (
        DrawBettingAction(1, "Villain", "bets"),
        DrawBettingAction(2, "Caller1", "calls"),
        DrawBettingAction(3, "Caller2", "calls"),
    )
    ctx = decision(active=("Villain", "Caller1", "Caller2"), prior=prior, action_no=4)
    for action, numerator in (("folds", False), ("calls", False), ("raises", True)):
        result = classify_raise_pat_vs_draw(ctx, action)
        assert result.eligible and result.numerator is numerator
    ctx.can_raise = None
    assert classify_raise_pat_vs_draw(ctx, "raises").reason == "unknown_raise_eligibility"
    ctx.can_raise = False
    assert classify_raise_pat_vs_draw(ctx, "calls").reason == "unsupported_raise_not_legal"


def test_multiway_pat_raise_rejects_missing_or_changed_betting_prefix() -> None:
    active = ("Villain", "Caller")
    ctx = decision(active=active)
    assert classify_raise_pat_vs_draw(ctx, "raises").reason == "unsupported_missing_opening_bet"
    ctx.prior_actions = (DrawBettingAction(1, "Caller", "bets"), DrawBettingAction(2, "Villain", "calls"))
    assert classify_raise_pat_vs_draw(ctx, "raises").reason == "unsupported_missing_opening_bet"
    ctx.prior_actions = (DrawBettingAction(1, "Villain", "bets"), DrawBettingAction(2, "Caller", "raises"))
    assert classify_raise_pat_vs_draw(ctx, "raises").reason == "unsupported_missing_opening_bet"
    ctx.prior_actions = (DrawBettingAction(1, "Villain", "bets"), DrawBettingAction(4, "Caller", "calls"))
    assert classify_raise_pat_vs_draw(ctx, "raises").reason == "unknown_action_prefix"


def test_check_raise_requires_initial_check_then_bet_and_hero_draw_disadvantage() -> None:
    prior = (
        DrawBettingAction(1, "Hero", "checks"),
        DrawBettingAction(2, "Villain", "bets"),
    )
    result = classify_check_raise_draw_disadvantage(
        decision(hero_draw=3, bettor_draw=2, action_no=3, prior=prior),
        "raises",
    )
    assert (result.eligible, result.numerator, result.reason) == (True, True, None)

    hero_has_advantage = classify_check_raise_draw_disadvantage(
        decision(hero_draw=2, bettor_draw=3, action_no=3, prior=prior),
        "raises",
    )
    assert hero_has_advantage.reason == "unsupported_hero_not_at_draw_disadvantage"


def test_check_raise_allows_intervening_call_but_counts_hero_once() -> None:
    prior = (
        DrawBettingAction(1, "Hero", "checks"),
        DrawBettingAction(2, "Villain", "bets"),
        DrawBettingAction(3, "ThirdPlayer", "calls"),
    )
    result = classify_check_raise_draw_disadvantage(
        decision(
            hero_draw=3,
            bettor_draw=2,
            action_no=4,
            active=("Villain", "ThirdPlayer"),
            prior=prior,
        ),
        "raises",
    )
    assert (result.eligible, result.numerator) == (True, True)


def test_check_raise_rejects_missing_prefix_wrong_bettor_or_no_reopening() -> None:
    no_check = classify_check_raise_draw_disadvantage(
        decision(hero_draw=3, action_no=3, prior=(DrawBettingAction(2, "Villain", "bets"),)),
        "raises",
    )
    assert no_check.reason == "unsupported_missing_initial_check"

    no_reopen = classify_check_raise_draw_disadvantage(
        decision(
            hero_draw=3,
            can_raise=False,
            action_no=3,
            prior=(
                DrawBettingAction(1, "Hero", "checks"),
                DrawBettingAction(2, "Villain", "bets"),
            ),
        ),
        "calls",
    )
    assert no_reopen.reason == "unsupported_raise_not_legal"

    missing_eligibility = classify_check_raise_draw_disadvantage(
        decision(
            hero_draw=3,
            can_raise=None,
            action_no=3,
            prior=(
                DrawBettingAction(1, "Hero", "checks"),
                DrawBettingAction(2, "Villain", "bets"),
            ),
        ),
        "calls",
    )
    assert missing_eligibility.reason == "unknown_raise_eligibility"


def test_check_raise_prefix_is_strict_and_action_numbers_are_unique() -> None:
    duplicate = classify_check_raise_draw_disadvantage(
        decision(
            hero_draw=3,
            action_no=4,
            prior=(
                DrawBettingAction(1, "Hero", "checks"),
                DrawBettingAction(2, "Villain", "bets"),
                DrawBettingAction(2, "ThirdPlayer", "calls"),
            ),
        ),
        "raises",
    )
    assert duplicate.reason == "unknown_action_prefix"

    future = classify_check_raise_draw_disadvantage(
        decision(
            hero_draw=3,
            action_no=3,
            prior=(
                DrawBettingAction(1, "Hero", "checks"),
                DrawBettingAction(2, "Villain", "bets"),
                DrawBettingAction(3, "ThirdPlayer", "calls"),
            ),
        ),
        "raises",
    )
    assert future.reason == "unknown_action_prefix"


def test_raise_denominator_is_legal_response_not_every_raise_event() -> None:
    observed_pat_raise = decision(bettor_draw=0, can_raise=None)
    observed_draw_raise = decision(bettor_draw=2, can_raise=None)
    fold_metric_response = fold_vs_pat(observed_pat_raise, "raises")
    raise_metric_opportunity = classify_raise_pat_vs_draw(observed_draw_raise, "raises")

    assert fold_metric_response.eligible is True
    assert fold_metric_response.bet is False
    assert raise_metric_opportunity.eligible is False
    assert raise_metric_opportunity.numerator is False
    assert raise_metric_opportunity.reason == "unknown_raise_eligibility"

    result = classify_raise_pat_vs_draw(observed_draw_raise, "raises")
    assert result.eligible is False
    assert result.numerator is False
    assert result.reason == "unknown_raise_eligibility"


def test_invalid_draw_count_or_missing_rule_version_stays_unknown() -> None:
    invalid = classify_raise_pat_vs_draw(decision(hero_draw=6), "raises")
    assert invalid.reason == "unknown_hero_draw_count"

    missing_provenance = decision()
    missing_provenance.rule_version = None
    no_profile = classify_raise_pat_vs_draw(missing_provenance, "raises")
    assert no_profile.reason == "unknown_rule_provenance"

    badugi_invalid_context = decision(hero_draw=0, bettor_draw=5)
    badugi_invalid_context.variant = "badugi"
    badugi_invalid = classify_raise_pat_vs_draw(badugi_invalid_context, "raises")
    assert badugi_invalid.reason == "unknown_bettor_draw_count"

    badugi_valid_context = decision(hero_draw=0, bettor_draw=4)
    badugi_valid_context.variant = "badugi"
    badugi_valid = classify_raise_pat_vs_draw(badugi_valid_context, "raises")
    assert (badugi_valid.eligible, badugi_valid.numerator) == (True, True)

    for variant in ("badacey", "badeucey"):
        five_card_context = decision(hero_draw=0, bettor_draw=5)
        five_card_context.variant = variant
        five_card_result = classify_raise_pat_vs_draw(five_card_context, "raises")
        assert (five_card_result.eligible, five_card_result.numerator) == (True, True)

        six_card_context = decision(hero_draw=0, bettor_draw=6)
        six_card_context.variant = variant
        six_card_result = classify_raise_pat_vs_draw(six_card_context, "raises")
        assert six_card_result.reason == "unknown_bettor_draw_count"


def test_summary_keeps_rule_versions_separate_and_counts_one_decision() -> None:
    first = decision()
    second = decision()
    second.rule_version = "fixture-fixed-limit-v2"

    summary = summarize_draw_raise_responses(((first, "raises"), (second, "calls")))

    assert summary["27_td"]["fixture-fixed-limit-v1"]["raise_pat_vs_draw"] == {
        "numerator": 1,
        "denominator": 1,
        "unknown": 0,
        "unsupported": 0,
    }
    assert summary["27_td"]["fixture-fixed-limit-v2"]["raise_pat_vs_draw"] == {
        "numerator": 0,
        "denominator": 1,
        "unknown": 0,
        "unsupported": 0,
    }


def test_multiway_opening_bet_ignores_draw_declarations():
    prior = (
        DrawBettingAction(1, "Villain", "stands pat"),
        DrawBettingAction(2, "ThirdPlayer", "discards"),
        DrawBettingAction(3, "Villain", "bets"),
        DrawBettingAction(4, "ThirdPlayer", "calls"),
    )
    context = decision(hero_draw=0, bettor_draw=2, action_no=5,
                       active=("Villain", "ThirdPlayer"), prior=prior)
    result = classify_raise_pat_vs_draw(context, "raises")
    assert result.eligible and result.numerator
