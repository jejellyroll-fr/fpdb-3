"""Synthetic D03–D09 and D13 controls for #1500, #1548 and #1556.

These are constructed decisions and policies, not room rule evidence. Expected
counts below are hand tabulated from the named choices.
"""

from collections import Counter
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import estimate_draw_rate
from fpdb_3_legacy.draw_advantage_matrix import (
    DecisionComparison,
    classify_multiway,
    display_exchange_group,
    pairwise_matrix_cells,
    summarize_decisions,
)
from fpdb_3_legacy.draw_response_advantage import DrawBettingAction
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules, fixed_limit_timeline
from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import DRAW_METRICS, _decision_ledger_rows, _hand_decisions

VERSION = "synthetic-fixed-limit-v1"
POLICY = FixedLimitRules(
    D("1"),
    4,
    all_in_full_bet_fraction=D("0.5"),
    heads_up_timing="never",
    partial_all_in_counts_toward_cap=False,
    cumulative_short_all_ins=False,
    rule_provenance=VERSION,
)


def context(case, own, opponents, decision, *, facing=None, prior=(), round_no=1):
    """Project a pre-action state and independently supplied draw observations."""
    return SimpleNamespace(
        hand_id=case,
        player_id="Hero",
        variant="27_3draw",
        street=round_no,
        position=-1,
        action_no=20,
        street_action_index=3,
        draw_number=round_no,
        cards_drawn=own,
        opponent_cards_drawn=tuple(opponents.items()),
        opponent_draw_rounds=tuple((p, round_no) for p in opponents),
        active_opponents=tuple(opponents),
        opponents_able_to_respond=decision.responders,
        can_check=decision.can_check,
        can_bet=decision.can_bet,
        can_call=decision.can_call,
        can_fold=decision.can_fold,
        can_raise=decision.can_raise,
        to_call=decision.to_call,
        facing_action="bets" if facing else None,
        facing_player=facing,
        prior_actions=prior,
        rule_version=VERSION,
        rule_provenance=decision.rule_provenance,
        fixed_limit_facts=decision.ledger_facts(),
    )


def ledger_counts(decisions):
    rows = _decision_ledger_rows(decisions, "27_3draw", VERSION, 1)
    assert len(rows) == len(decisions) * len(DRAW_METRICS)
    counts = {}
    for metric in DRAW_METRICS:
        selected = [r for r in rows if r["metric"] == metric]
        assert len({tuple(r["decision_id"]) for r in selected}) == len(decisions)
        states = Counter(r["state"] for r in selected)
        counts[metric] = (
            sum(r["numerator"] is True for r in selected),
            states["eligible"],
            states["unknown"],
            states["unsupported"],
        )
    return counts, rows


def test_d03_heads_up_opening_choices_and_exact_counts():
    state = FixedLimitRound({"Hero": D("20"), "V": D("20")}, {})
    rights = state.decision("Hero", POLICY)
    # Each row represents a distinct synthetic hand and one unopened choice.
    cases = [
        ("D03-1", 1, 2, "bets"),
        ("D03-2", 2, 1, "checks"),
        ("D03-3", 1, 1, "checks"),
        ("D03-4", 3, 4, "bets"),
        ("D03-5", 4, 3, "checks"),
        ("D03-6", 0, 1, "bets"),
        ("D03-7", 0, 2, "checks"),
        ("D03-8", 1, 0, "checks"),
    ]
    decisions = [(context(i, a, {"V": b}, rights), action) for i, a, b, action in cases]
    counts, rows = ledger_counts(decisions)
    assert {m: counts[m][:2] for m in DRAW_METRICS[:4]} == {
        "bet_draw_advantage": (3, 4),
        "bet_draw_disadvantage": (0, 3),
        "bet_equal_draw": (0, 1),
        "bet_pat_vs_draw": (1, 2),
    }
    for metric, eligible in (
        ("bet_draw_advantage", 4),
        ("bet_draw_disadvantage", 3),
        ("bet_equal_draw", 1),
        ("bet_pat_vs_draw", 2),
    ):
        assert counts[metric][2:] == (0, 0)
        assert sum(r["metric"] == metric and r["state"] == "out_of_scope" for r in rows) == 8 - eligible
    assert display_exchange_group(3, "27_3draw") == display_exchange_group(4, "27_3draw") == "D3+"
    assert next(r for r in rows if r["hand_id"] == "D03-4" and r["metric"] == "bet_draw_advantage")["numerator"]
    # Once a bet is made, the response is never another opening choice.
    state.apply("V", "bets", D("1"), rules=POLICY)
    response = context("D03-facing", 1, {"V": 2}, state.decision("Hero", POLICY), facing="V")
    _, rows = ledger_counts([(response, "calls")])
    assert all(r["state"] != "eligible" for r in rows if r["metric"] in DRAW_METRICS[:4])


def test_d04_pat_bettor_and_pat_responder_have_separate_denominators():
    state = FixedLimitRound({"Hero": D("20"), "V": D("20")}, {})
    state.apply("V", "bets", D("1"), rules=POLICY)
    rights = state.decision("Hero", POLICY)
    pat_bettor = [
        (context("D04-fold", None, {"V": 0}, rights, facing="V"), "folds"),
        (context("D04-call", 2, {"V": 0}, rights, facing="V"), "calls"),
        (context("D04-raise", 2, {"V": 0}, rights, facing="V"), "raises"),
    ]
    pat_responder = [
        (context("D04-pat-raise", 0, {"V": 2}, rights, facing="V"), "raises"),
        (context("D04-pat-call", 0, {"V": 2}, rights, facing="V"), "calls"),
    ]
    counts, rows = ledger_counts(pat_bettor + pat_responder)
    assert counts["fold_vs_pat"][:2] == (1, 3)
    assert counts["raise_pat_vs_draw"][:2] == (1, 2)
    assert counts["check_raise_draw_disadvantage"][1] == 0
    assert {r["hand_id"] for r in rows if r["metric"] == "fold_vs_pat" and r["state"] == "eligible"} == {
        "D04-fold",
        "D04-call",
        "D04-raise",
    }
    # A missing Hero count leaves the observed fold intact. Missing bettor
    # evidence removes it. An explicitly forbidden raise is contradictory.
    unknown_bettor = context("D04-unknown", 2, {"V": None}, rights, facing="V")
    forbidden = context("D04-forbidden", 2, {"V": 0}, rights, facing="V")
    forbidden.can_raise = False
    counts, rows = ledger_counts(pat_bettor + [(unknown_bettor, "folds"), (forbidden, "raises")])
    assert counts["fold_vs_pat"][:3] == (1, 3, 2)
    assert {r["reason"] for r in rows if r["metric"] == "fold_vs_pat" and r["state"] == "unknown"} == {
        "bettor_draw_unknown",
        "raise_not_legal",
    }


@pytest.mark.parametrize(("cap", "raise_right"), [(4, True), (1, False), (None, None)])
def test_d05_check_raise_intervening_call_and_cap(cap, raise_right):
    policy = FixedLimitRules(
        D("1"),
        cap,
        heads_up_timing="never",
        rule_provenance=VERSION,
    )
    state = FixedLimitRound({"Hero": D("20"), "V": D("20"), "W": D("20")}, {})
    state.apply("Hero", "checks", rules=policy)
    state.apply("V", "bets", D("1"), rules=policy)
    state.apply("W", "calls", D("1"), rules=policy)
    rights = state.decision("Hero", policy)
    assert rights.can_raise is raise_right
    prefix = (
        DrawBettingAction(1, "Hero", "checks"),
        DrawBettingAction(2, "V", "bets"),
        DrawBettingAction(3, "W", "calls"),
    )
    decisions = [
        (context("D05-raise", 2, {"V": 1, "W": 1}, rights, facing="V", prior=prefix), "raises"),
        (context("D05-call", 2, {"V": 1, "W": 1}, rights, facing="V", prior=prefix), "calls"),
    ]
    counts, rows = ledger_counts(decisions)
    if raise_right is True:
        assert counts["check_raise_draw_disadvantage"][:3] == (1, 2, 0)
    else:
        assert counts["check_raise_draw_disadvantage"][:3] == (0, 0, 2 if raise_right is None else 0)
        reasons = {r["reason"] for r in rows if r["metric"] == "check_raise_draw_disadvantage"}
        assert reasons == ({"unknown_raise_eligibility"} if raise_right is None else {"unsupported_raise_not_legal"})


def test_d06_multiway_pairs_reconcile_to_one_decision_and_unknown_never_advantage():
    cases = [
        ("D06-mixed", 1, {"A": 0, "B": 2}, "mixed_better_and_worse", ["hero_more", "hero_fewer"]),
        ("D06-fewer", 0, {"A": 1, "B": 2}, "strictly_fewer_than_all", ["hero_fewer", "hero_fewer"]),
        ("D06-more", 2, {"A": 0, "B": 1}, "strictly_more_than_all", ["hero_more", "hero_more"]),
        ("D06-equal", 1, {"A": 1, "B": 1}, "equal_to_all", ["equal", "equal"]),
        ("D06-partial", 1, {"A": 1, "B": 2}, "partial_tie_and_fewer_than_rest", ["equal", "hero_fewer"]),
        ("D06-unknown", 1, {"A": 0, "B": None}, "unknown", ["hero_more", "unknown"]),
    ]
    comparisons = []
    for key, own, opponents, expected, pairs in cases:
        assert classify_multiway(own, opponents, "27_3draw").value == expected
        assert [p.outcome.value for p in pairwise_matrix_cells(own, opponents, "27_3draw")] == pairs
        comparisons.append(DecisionComparison(key, own, opponents, "27_3draw"))
    assert sum(summarize_decisions(comparisons).values()) == 6
    assert sum(len(pairwise_matrix_cells(c.hero_count, c.opponent_counts, c.variant)) for c in comparisons) == 12
    with pytest.raises(ValueError, match="duplicate decision_id"):
        summarize_decisions(comparisons + comparisons[:1])


@pytest.mark.parametrize(
    ("timing", "expected"),
    [
        ("hand_start", False),
        ("round_start", False),
        ("decision", True),
        ("never", False),
        ("unknown", None),
    ],
)
def test_d08_population_at_start_and_at_decision(timing, expected):
    policy = FixedLimitRules(D("1"), 2, heads_up_timing=timing, rule_provenance=VERSION)
    state = FixedLimitRound({p: D("20") for p in ("A", "B", "C")}, {})
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", D("2"), total_to=D("2"), rules=policy)
    state.apply("C", "folds", rules=policy)
    result = state.decision("A", policy)
    assert (result.dealt_count, result.round_start_count, result.nonfolded_count) == (3, 3, 2)
    assert result.can_raise is expected
    next_round = FixedLimitRound(state.stacks, {}, folded=state.folded, dealt_count=3)
    next_round.apply("A", "bets", D("1"), rules=policy)
    next_round.apply("B", "raises", D("2"), total_to=D("2"), rules=policy)
    assert next_round.decision("A", policy).round_start_count == 2
    assert next_round.decision("A", policy).can_raise is (
        True if timing in {"round_start", "decision"} else None if timing == "unknown" else False
    )


@pytest.mark.parametrize("increment", ["0.49", "0.50", "0.51"])
@pytest.mark.parametrize("threshold", ["0.50", "1.00"])
def test_d09_short_all_in_price_and_individual_reopening(increment, threshold):
    policy = FixedLimitRules(
        D("1"),
        4,
        all_in_full_bet_fraction=D(threshold),
        heads_up_timing="never",
        partial_all_in_counts_toward_cap=False,
        cumulative_short_all_ins=False,
        rule_provenance=VERSION,
    )
    total = D("1") + D(increment)
    state = FixedLimitRound({"A": D("20"), "B": total, "C": D("20"), "D": D("20")}, {})
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", total, total_to=total, all_in=True, rules=policy)
    prior = state.decision("A", policy)
    assert (prior.to_call, prior.last_full_raise, prior.full_bets_used) == (D(increment), D("1"), 1)
    assert prior.can_raise is (D(increment) >= D(threshold))
    assert state.decision("C", policy).can_raise is True
    state.apply("C", "calls", total, rules=policy)
    assert state.decision("C", policy).can_raise is False
    assert state.decision("D", policy).can_raise is True


@pytest.mark.parametrize(("cumulative", "expected"), [(True, True), (False, False), (None, None)])
def test_d09_two_short_all_ins_are_actor_specific(cumulative, expected):
    policy = FixedLimitRules(
        D("1"),
        4,
        all_in_full_bet_fraction=D("0.75"),
        heads_up_timing="never",
        partial_all_in_counts_toward_cap=False,
        cumulative_short_all_ins=cumulative,
        rule_provenance=VERSION,
    )
    state = FixedLimitRound(
        {"A": D("20"), "B": D("1.4"), "C": D("2"), "D": D("20"), "E": D("20")},
        {},
    )
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", D("1.4"), total_to=D("1.4"), all_in=True, rules=policy)
    state.apply("D", "calls", D("1.4"), rules=policy)
    state.apply("C", "raises", D("2"), total_to=D("2"), all_in=True, rules=policy)
    assert state.decision("A", policy).can_raise is expected
    assert state.decision("D", policy).to_call == D("0.6")
    assert state.decision("D", policy).can_raise is False
    assert state.decision("E", policy).can_raise is True


def test_d07_cap_and_d13_all_in_drawer_cannot_supply_a_responder():
    policy = FixedLimitRules(D("1"), 2, heads_up_timing="never", rule_provenance=VERSION)
    state = FixedLimitRound({"A": D("20"), "B": D("20"), "C": D("1")}, {})
    state.apply("C", "bets", D("1"), all_in=True, rules=policy)
    state.apply("A", "raises", D("2"), total_to=D("2"), rules=policy)
    capped = state.decision("B", policy)
    assert (capped.nonfolded_count, capped.responder_count, capped.full_bets_used) == (3, 1, 2)
    assert capped.can_raise is False
    assert capped.reason == "fixed_limit_cap"
    # All-in C remains in the pot and may exchange cards. On a later
    # street B folds, leaving no side-pot opponent to respond to A.
    state.apply("B", "calls", D("2"), rules=policy)
    state = FixedLimitRound(state.stacks, {}, all_in=state.all_in)
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "folds", rules=policy)
    result = state.decision("A", policy)
    assert result.can_bet is False and result.can_raise is False
    assert result.reason == "no_responsive_opponent"
    assert result.nonfolded_count == 2


def test_d07_blind_and_three_raises_reach_four_units():
    policy = FixedLimitRules(
        D("1"),
        4,
        heads_up_timing="never",
        blind_counts_toward_cap=True,
        rule_provenance=VERSION,
    )
    timeline = fixed_limit_timeline(
        {
            "BLINDS": [("B", "big blind", D("1"))],
            "PRE": [
                ("A", "raises", D("1"), D("2"), D("1"), False),
                ("B", "raises", D("1"), D("3"), D("1"), False),
                ("A", "raises", D("1"), D("4"), D("1"), False),
                ("B", "calls", D("1")),
            ],
        },
        ("BLINDS", "PRE"),
        {"A": D("20"), "B": D("20")},
        {0: D("1")},
        4,
        rules_by_street={0: policy},
    )
    assert [timeline[0, n].full_bets_used for n in (2, 3, 4, 5)] == [1, 2, 3, 4]
    assert [timeline[0, n].live_price for n in (2, 3, 4, 5)] == [D(n) for n in (1, 2, 3, 4)]
    assert timeline[0, 5].can_raise is False
    assert timeline[0, 5].can_call is True


def test_d13_all_in_player_draws_while_two_live_players_can_bet():
    timeline = fixed_limit_timeline(
        {
            "BLINDS": [],
            "PRE": [("C", "bets", D("1"), True), ("A", "calls", D("1")), ("B", "calls", D("1"))],
            "DRAWONE": [("C", "discards", 2), ("A", "stands pat"), ("B", "discards", 1)],
            "POST": [("A", "bets", D("1")), ("B", "calls", D("1"))],
        },
        ("BLINDS", "PRE", "DRAWONE", "POST"),
        {"A": D("20"), "B": D("20"), "C": D("1")},
        {0: D("1"), 2: D("1")},
        4,
        rules_by_street={0: POLICY, 2: POLICY},
    )
    assert set(timeline) == {(0, 1), (0, 2), (0, 3), (2, 7), (2, 8)}
    opening = timeline[2, 7]
    assert (opening.nonfolded_count, opening.responder_count, opening.responders) == (3, 1, ("B",))
    assert opening.can_bet is True
    assert timeline[2, 8].can_raise is True


def test_cash_profile_keeps_unproven_cap_and_reopening_unknown():
    hand = SimpleNamespace(
        sitename="PokerStars.COM",
        gametype={"type": "ring", "base": "draw", "category": "27_3draw", "limitType": "fl", "bb": "1"},
    )
    profile = resolve_fixed_limit_profile(hand)
    assert profile is not None
    assert profile.max_full_bets is None
    assert profile.rules.heads_up_timing == "unknown"
    assert profile.all_in_full_bet_fraction is None
    state = FixedLimitRound({"A": D("20"), "B": D("20")}, {})
    policy = profile.rules_for_street(1)
    state.apply("A", "bets", D("1"), rules=policy)
    assert state.decision("B", policy).can_raise is None
    assert estimate_draw_rate({"numerator": 0, "denominator": 0, "unknown": 1}).rate is None
    assert estimate_draw_rate({"numerator": 0, "denominator": 1}).rate == 0


def test_fold_vs_pat_observed_40_of_100_and_explicit_contradiction():
    state = FixedLimitRound({"Hero": D("20"), "V": D("20")}, {})
    state.apply("V", "bets", D("1"), rules=POLICY)
    rights = state.decision("Hero", POLICY)
    actions = ["folds"] * 40 + ["calls"] * 40 + ["raises"] * 20
    decisions = []
    for i, action in enumerate(actions):
        item = context(f"control-{i}", None, {"V": 0}, rights, facing="V")
        # A recorded raise is an observed non-fold even when rights are unknown.
        item.can_raise = None
        decisions.append((item, action))
    counts, _ = ledger_counts(decisions)
    assert counts["fold_vs_pat"][:3] == (40, 100, 0)
    assert counts["raise_pat_vs_draw"][1] == 0
    decisions[80][0].can_raise = False
    counts, rows = ledger_counts(decisions)
    assert counts["fold_vs_pat"][:3] == (40, 99, 1)
    contradiction = next(r for r in rows if r["hand_id"] == "control-80" and r["metric"] == "fold_vs_pat")
    assert (contradiction["state"], contradiction["reason"]) == ("unknown", "raise_not_legal")


def test_missing_policy_does_not_establish_opening_or_raise_opportunities():
    state = FixedLimitRound({"Hero": D("20"), "V": D("20")}, {})
    unopened = context("no-policy-open", 0, {"V": 1}, state.decision("Hero", POLICY))
    state.apply("V", "bets", D("1"), rules=POLICY)
    response = context("no-policy-response", 0, {"V": 1}, state.decision("Hero", POLICY), facing="V")
    for item in (unopened, response):
        item.can_check = item.can_bet = item.can_raise = None
        item.opponents_able_to_respond = None
        item.rule_version = item.rule_provenance = None
    counts, rows = ledger_counts([(unopened, "checks"), (response, "calls")])
    assert all(counts[m][1] == 0 for m in DRAW_METRICS)
    assert counts["bet_draw_advantage"][2] == 1
    assert counts["raise_pat_vs_draw"][2] == 2
    assert (
        next(r for r in rows if r["hand_id"] == "no-policy-response" and r["metric"] == "raise_pat_vs_draw")["reason"]
        == "unknown_rule_provenance"
    )


def test_synthetic_pokerstars_adapter_partial_profile_opening_vs_raise(legacy_config, tmp_path):
    # Constructed from scratch. No historical hand or room cap is asserted.
    history = """PokerStars Hand #90000000001: Triple Draw 2-7 Lowball Limit ($1/$2 USD) - 2025/01/01 12:00:00 ET
Table 'Synthetic' 6-max Seat #1 is the button
Seat 1: Hero ($20 in chips)
Seat 2: V ($20 in chips)
Hero: posts small blind $0.50
V: posts big blind $1
*** DEALING HANDS ***
Dealt to Hero [2c 3d 4h 5s 7c]
Hero: calls $0.50
V: checks
*** FIRST DRAW ***
V: discards 2 cards
Hero: stands pat
V: checks
Hero: bets $1
V: calls $1
*** SECOND DRAW ***
V: discards 1 card
Hero: stands pat
V: checks
Hero: checks
*** THIRD DRAW ***
V: discards 1 card
Hero: stands pat
V: checks
Hero: checks
*** SHOW DOWN ***
Hero: shows [2c 3d 4h 5s 7c] (a 7 low)
V: mucks hand
Hero collected $4 from pot
*** SUMMARY ***
Total pot $4 | Rake $0
Seat 1: Hero showed [2c 3d 4h 5s 7c] and won ($4) with a 7 low
Seat 2: V mucked [8c 9d Th Js Qc]
"""
    path = tmp_path / "synthetic.txt"
    path.write_text(history, encoding="utf-8")
    (hand,) = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    profile = resolve_fixed_limit_profile(hand)
    assert profile is not None and profile.max_full_bets is None
    decisions, _, _ = _hand_decisions(hand, profile)
    opening = [(c.player_id, a, c.can_bet) for c, a in decisions if c.draw_number == 1]
    responses = [
        (c.player_id, a, c.can_raise) for c, a in decisions if c.draw_number == 1 and c.facing_action == "bets"
    ]
    assert opening == [("V", "checks", True), ("Hero", "bets", True), ("V", "calls", False)]
    assert responses == [("V", "calls", None)]
    unprofiled, _, _ = _hand_decisions(hand, None)
    assert all(c.can_bet is None and c.can_raise is None for c, _ in unprofiled)
