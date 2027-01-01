"""Synthetic Third Street ledgers for #1616 and #1501."""

from decimal import Decimal as D

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules, fixed_limit_timeline
from fpdb_3_legacy.stud_cfi import (
    stud_bring_in_responses,
    stud_cfi_decisions,
    stud_door_comparison,
    stud_third_street_wagers,
    summarize_stud_cfi,
)


def timeline(actions, stacks=None, *, rules=None, fourth=()):
    rules = rules or FixedLimitRules(D("1"), 4, stud_bring_in=D(".25"))
    return fixed_limit_timeline(
        {"BLINDSANTES": [], "THIRD": actions, "FOURTH": fourth},
        ("BLINDSANTES", "THIRD", "FOURTH"),
        stacks or {p: D("10") for p in ("P", "A", "B", "C")},
        {0: D("1"), 1: D("1")},
        4,
        rules_by_street={0: rules, 1: rules},
    )


@pytest.mark.parametrize("stack,expected", [(".99", False), ("1", True), ("1.01", True)])
def test_full_completion_right_is_independent_of_observed_action(stack, expected):
    stacks = {"P": D("10"), "A": D(stack), "B": D("10")}
    prefix = [("P", "bringin", D(".25"))]
    decisions = []
    for action in [("A", "folds"), ("A", "calls", D(".25")), ("A", "completes", D("1"), D("1"))]:
        decisions.append(timeline(prefix + [action], stacks)[(0, 2)])
    assert decisions[0] == decisions[1] == decisions[2]
    decision = decisions[0]
    assert decision.can_complete is expected
    assert decision.completion_target == D("1")
    assert decision.completion_required == D("1")
    assert decision.completion_reason == ("completion_open" if expected else "stack_cannot_complete")
    assert decision.rule_provenance is None


def test_limp_preserves_completion_and_prior_caller_needs_only_remainder():
    result = timeline(
        [
            ("P", "bringin", D(".25")),
            ("A", "calls", D(".25")),
            ("B", "completes", D("1"), D("1")),
            ("P", "calls", D(".75")),
            ("A", "calls", D(".75")),
        ]
    )
    assert result[(0, 3)].can_complete is True
    assert result[(0, 4)].can_complete is False
    assert result[(0, 5)].can_complete is False
    # Before the completion, the poster and caller have both already paid .25.
    before = timeline([("P", "bringin", D(".25")), ("A", "calls", D(".25")), ("P", "completes", D(".75"), D("1"))])[
        (0, 3)
    ]
    assert before.completion_required == D(".75")
    assert before.can_complete is True


def test_short_all_in_does_not_reopen_completion_for_prior_caller():
    rules = FixedLimitRules(D("1"), 4, all_in_full_bet_fraction=D(".5"), stud_bring_in=D(".25"))
    result = timeline(
        [
            ("P", "bringin", D(".25")),
            ("A", "calls", D(".25")),
            ("B", "raises", D(".60"), D(".60"), D(".25"), True),
            ("C", "calls", D(".60")),
            ("A", "calls", D(".35")),
        ],
        {"P": D("10"), "A": D("10"), "B": D(".60"), "C": D("10")},
        rules=rules,
    )
    fresh, prior = result[(0, 4)], result[(0, 5)]
    assert (fresh.can_complete, fresh.completion_required) == (True, D("1"))
    assert prior.action_reopened is False
    assert (prior.can_complete, prior.completion_required, prior.completion_reason) == (
        False, D(".75"), "action_not_reopened"
    )


def test_short_poster_and_short_completion_are_distinct():
    result = timeline(
        [
            ("P", "bringin", D(".10")),
            ("A", "calls", D(".25")),
            ("B", "raises", D(".60"), D(".60"), D(".25"), True),
            ("C", "calls", D(".60")),
        ],
        {"P": D(".10"), "A": D("10"), "B": D(".60"), "C": D("10")},
    )
    assert result[(0, 2)].live_price == D(".25")
    assert result[(0, 2)].can_complete is True
    assert result[(0, 3)].completion_required == D("1")
    assert result[(0, 4)].live_price == D(".60")
    assert result[(0, 4)].completion_target == D("1")
    assert result[(0, 4)].completion_required == D("1")
    assert "P" not in result[(0, 4)].responders


def test_completion_requires_responder_and_profile_and_street_resets():
    no_responder = timeline([("P", "bringin", D(".25")), ("A", "calls", D(".25"))], {"P": D(".25"), "A": D("10")})[
        (0, 2)
    ]
    assert no_responder.can_complete is False
    assert no_responder.completion_reason == "no_responsive_opponent"
    unknown = timeline(
        [("P", "bringin", D(".25")), ("A", "folds")], rules=FixedLimitRules(D("0"), 4, stud_bring_in=D(".25"))
    )[(0, 2)]
    assert unknown.can_complete is None
    later = timeline([("P", "bringin", D(".25")), ("A", "completes", D("1"), D("1"))], fourth=[("B", "checks")])[(1, 3)]
    assert later.can_complete is False
    assert later.live_price == 0


def test_missing_bring_in_amount_does_not_invent_completion_rights():
    result = timeline(
        [("P", "bringin"), ("A", "calls", D(".25")), ("B", "raises", D("1"), D("1"))],
        fourth=[("C", "checks")],
    )
    before = result[(0, 2)]
    assert before.live_price == D(".25")
    assert before.can_complete is None
    assert before.can_raise is None
    assert before.completion_target == D("1")
    assert before.completion_required is None
    assert before.completion_reason == "bring_in_amount_unknown"
    assert before.forced_post_amount_unknown
    assert result[(0, 3)].can_complete is None
    assert result[(1, 4)].can_complete is False


def test_missing_bring_in_and_nominal_price_do_not_create_an_open_bet():
    result = timeline(
        [("P", "bringin"), ("A", "checks")], rules=FixedLimitRules(D("1"), 4)
    )
    decision = result[(0, 2)]
    assert decision.can_bet is None
    assert decision.can_complete is None
    assert not decision.can_check


def test_completion_is_unavailable_after_street_reset_without_a_bring_in_profile():
    result = fixed_limit_timeline(
        {"BLINDSANTES": [], "THIRD": [("P", "bringin", D(".25")), ("A", "completes", D("1"), D("1"))],
         "FOURTH": [("B", "checks")]},
        ("BLINDSANTES", "THIRD", "FOURTH"),
        {p: D("10") for p in ("P", "A", "B")}, {0: D("1"), 1: D("1")}, 4,
        rules_by_street={0: FixedLimitRules(D("1"), 4, stud_bring_in=D(".25")), 1: FixedLimitRules(D("1"), 4)},
    )
    assert result[(0, 2)].can_complete is True
    fourth = result[(1, 3)]
    assert fourth.can_complete is False
    assert fourth.completion_reason == "no_live_bring_in"
    assert fourth.completion_target is None
    assert fourth.can_bet is True


@pytest.mark.parametrize("counts", [True, False])
@pytest.mark.parametrize("kind", ["completes", "raises"])
def test_completion_cap_policy_does_not_change_subsequent_raise(counts, kind):
    rules = FixedLimitRules(D("1"), 3, stud_bring_in=D(".25"), completion_counts_toward_cap=counts)
    result = timeline(
        [
            ("P", "bringin", D(".25")),
            ("A", "calls", D(".25")),
            ("B", kind, D("1"), D("1")),
            ("C", "raises", D("2"), D("2")),
            ("P", "calls", D("1.75")),
        ],
        rules=rules,
    )
    assert result[(0, 4)].full_bets_used == int(counts)
    assert result[(0, 4)].can_complete is False
    assert result[(0, 5)].full_bets_used == int(counts) + 1
    assert result[(0, 5)].live_price == D("2")


def test_observed_completion_does_not_prove_legal_opportunity():
    decisions = stud_cfi_decisions(
        [("P", "bringin", D(".25")), ("A", "completes", D("1"), D("1"))],
        variant="7stud",
        street_index=0,
        action_nos=[1, 2],
        full_completion_legal={(0, 2): None},
    )
    assert decisions[0].completed is True
    assert decisions[0].opportunity is None
    assert summarize_stud_cfi(decisions).value is None


@pytest.mark.parametrize(
    "action,defended,reraised", [("folds", False, False), ("calls", True, False), ("raises", True, True)]
)
def test_s02_poster_response_uses_exact_actor_and_price(action, defended, reraised):
    actions = [
        ("P", "bringin", D(".25")),
        ("A", "raises", D(".75"), D("1")),
        ("P", action, D(".75"), D("2") if reraised else D("1")),
    ]
    rights = timeline(actions)
    responses = stud_bring_in_responses(
        actions, variant="7stud", street_index=0, action_nos=[1, 2, 3], small_bet=D("1"), decisions=rights
    )
    assert len(responses) == 1
    response = responses[0]
    assert (response.player, response.opener, response.action_index, response.to_call) == ("P", "A", 3, D(".75"))
    assert (response.defended, response.reraised, response.reraise_legal) == (defended, reraised, True)


def test_s01_s03_first_in_limp_and_poster_open_are_separate():
    post = ("P", "bringin", D(".25"))
    complete = ("B", "completes", D("1"), D("1"))
    first = stud_cfi_decisions([post, ("A", "folds"), complete], variant="7stud")
    limped = stud_cfi_decisions([post, ("A", "calls", D(".25")), complete], variant="7stud")
    poster = stud_cfi_decisions([post, ("P", "completes", D(".75"), D("1"))], variant="7stud")
    assert [(d.player, d.completed) for d in first] == [("A", False), ("B", True)]
    assert [(d.player, d.completed) for d in limped] == [("A", False)]
    assert poster == ()
    assert (
        stud_bring_in_responses([post, ("P", "completes", D(".75"), D("1"))], variant="7stud", small_bet=D("1")) == ()
    )


def test_s05_s06_live_ties_folded_cards_and_unknown_doors():
    doors = {"Hero": "K", "Ace": "A", "King": "K", "Low": "7"}
    folded = stud_door_comparison("Hero", doors, remaining=("Hero", "Low"), folded=("Ace", "King"), variant="7stud")
    assert (folded.highest_remaining, folded.higher, folded.tied, folded.dead_doors) == (
        True,
        (),
        (),
        (("Ace", "A"), ("King", "K")),
    )
    live = stud_door_comparison("Hero", doors, remaining=("Hero", "Ace", "King", "Low"), folded=(), variant="7stud")
    assert (live.highest_remaining, live.higher, live.tied) == (False, ("Ace",), ("King",))
    tied = stud_door_comparison("Hero", doors, remaining=("Hero", "King"), folded=("Ace",), variant="7stud")
    assert tied.highest_remaining is True and tied.tied == ("King",)
    doors["Ace"] = None
    unknown = stud_door_comparison("Hero", doors, remaining=("Hero", "Ace"), folded=(), variant="7stud")
    assert unknown.highest_remaining is None and unknown.unknown == ("Ace",)
    razz = stud_door_comparison("Hero", doors | {"Ace": "A"}, remaining=("Hero", "Ace"), folded=(), variant="razz")
    assert razz.higher == ("Ace",) and razz.highest_remaining is False


def test_native_suited_doors_preserve_live_ties_and_dead_ranks():
    doors = {"P": "Kh", "A": "Ac", "B": "Kd", "C": "10s", "D": "??"}
    result = stud_door_comparison("P", doors, remaining=("P", "A", "B", "D"), folded=("C",), variant="7stud")
    assert (result.actor_door, result.higher, result.tied, result.unknown, result.dead_doors) == (
        "K",
        ("A",),
        ("B",),
        ("D",),
        (("C", "T"),),
    )


@pytest.mark.parametrize("small_bet,target", [(None, D("1")), (D("1"), None)])
def test_unknown_completion_does_not_become_no_defence(small_bet, target):
    actions = [("P", "bringin", D(".25")), ("A", "raises", D(".75"), target), ("P", "calls", D(".75"))]
    assert stud_bring_in_responses(actions, variant="7stud", small_bet=small_bet) is None


def test_short_all_in_counted_as_full_does_not_charge_completion_twice():
    rules = FixedLimitRules(D("1"), 3, D(".5"), stud_bring_in=D(".25"))
    result = timeline(
        [
            ("P", "bringin", D(".25")),
            ("A", "raises", D(".8"), D(".8"), True),
            ("B", "raises", D("1"), D("1")),
            ("C", "raises", D("2"), D("2")),
            ("P", "calls", D("1.75")),
        ],
        {"P": D("10"), "A": D(".8"), "B": D("10"), "C": D("10")},
        rules=rules,
    )
    assert result[(0, 3)].full_bets_used == 1
    assert result[(0, 4)].full_bets_used == 1
    assert result[(0, 5)].full_bets_used == 2


def test_s04_short_ante_poster_and_two_deep_callers():
    rules = FixedLimitRules(D("1"), 4, stud_bring_in=D(".25"))
    result = fixed_limit_timeline(
        {
            "BLINDSANTES": [("P", "ante", D(".10")), ("A", "ante", D(".10")), ("B", "ante", D(".10"))],
            "THIRD": [("P", "bringin", D(".25")), ("A", "calls", D(".25")), ("B", "calls", D(".25"))],
        },
        ("BLINDSANTES", "THIRD"),
        {"P": D(".20"), "A": D("10"), "B": D("10")},
        {0: D("1")},
        4,
        rules_by_street={0: rules},
    )
    first, second = result[(0, 5)], result[(0, 6)]
    assert (first.player, first.live_price, first.to_call, first.responders) == ("A", D(".25"), D(".25"), ("B",))
    assert (second.player, second.live_price, second.to_call, second.responders) == ("B", D(".25"), D(".25"), ("A",))
    assert not any(d.player == "P" for d in result.values())


def test_defence_reraise_right_and_intervening_call_are_independent():
    actions = [
        ("P", "bringin", D(".25")),
        ("A", "completes", D("1"), D("1")),
        ("B", "calls", D("1")),
        ("P", "calls", D(".75")),
    ]
    rights = timeline(actions, {"P": D("1"), "A": D("10"), "B": D("10")})
    (response,) = stud_bring_in_responses(
        actions, variant="stud8", small_bet=D("1"), action_nos=[1, 2, 3, 4], decisions=rights
    )
    assert (response.defended, response.reraised, response.reraise_legal) == (True, False, False)
    assert response.intervening_callers == ("B",)
    raised = actions[:3] + [("B", "raises", D("2"), D("2")), ("P", "folds")]
    assert stud_bring_in_responses(raised, variant="stud8", small_bet=D("1")) == ()


def test_wager_ledger_distinguishes_poster_limp_completion_short_and_raise():
    actions = [
        ("P", "bringin", D(".25")),
        ("A", "calls", D(".25")),
        ("B", "raises", D(".75"), D("1")),
        ("C", "raises", D("2"), D("2")),
    ]
    events = stud_third_street_wagers(actions, variant="7stud", small_bet=D("1"), action_nos=[1, 2, 3, 4])
    assert [(e.player, e.kind, e.first_in) for e in events] == [
        ("P", "forced_bring_in", False),
        ("A", "call_bring_in", False),
        ("B", "completion", False),
        ("C", "raise", False),
    ]
    opening = stud_third_street_wagers(
        [actions[0], ("P", "completes", D(".75"), D("1"))], variant="7stud", small_bet=D("1")
    )
    assert opening[-1].kind == "poster_opening" and not opening[-1].first_in
    short = stud_third_street_wagers([actions[0], ("A", "raises", D(".6"), D(".6"))], variant="7stud", small_bet=D("1"))
    assert short[-1].kind == "short_increase"


def test_missing_bring_in_preserves_definitive_actor_and_responder_blocks():
    result = timeline(
        [("P", "bringin", True), ("A", "calls", D(".25"))],
        {"P": D(".25"), "A": D("10")},
    )
    decision = result[(0, 2)]
    assert decision.can_complete is False
    assert decision.completion_reason == "no_responsive_opponent"
    assert decision.can_raise is False


def test_missing_bring_in_does_not_reopen_a_prior_caller():
    result = timeline([
        ("P", "bringin"), ("A", "calls", D(".25")),
        ("B", "raises", D(".60"), D(".60"), D(".25"), True),
        ("C", "calls", D(".60")), ("A", "calls", D(".35")),
    ], {"P": D("10"), "A": D("10"), "B": D(".60"), "C": D("10")},
        rules=FixedLimitRules(D("1"), 4, stud_bring_in=D(".25"), all_in_full_bet_fraction=D("1")))
    decision = result[(0, 5)]
    assert decision.can_raise is False
    assert decision.reason == "action_not_reopened"
