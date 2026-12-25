"""Independent synthetic policies for fixed-limit cap and reopening decisions."""

import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules, fixed_limit_timeline


def rules(**changes):
    return FixedLimitRules(D("1"), 3, **changes)


@pytest.mark.parametrize(("blind_counts", "units", "allowed"), [(True, 3, False), (False, 2, True)])
def test_live_big_blind_is_counted_once_only_when_policy_requires(blind_counts, units, allowed):
    policy = rules(blind_counts_toward_cap=blind_counts)
    actions = {
        "BLINDS": [("BB", "big blind", D("1")), ("Dead", "dead blind", D("0.5"))],
        "PRE": [
            ("A", "raises", D("2"), D("2"), D("1"), False),
            ("BB", "raises", D("2"), D("3"), D("1"), False),
            ("A", "calls", D("1"), False),
        ],
    }
    timeline = fixed_limit_timeline(
        actions,
        ("BLINDS", "PRE"),
        {p: D("20") for p in ("A", "BB", "Dead")},
        {0: D("1")},
        3,
        rules_by_street={0: policy},
    )
    decision = timeline[(0, 5)]
    assert decision.full_bets_used == units
    assert decision.can_raise is allowed
    assert decision.live_price == D("3")


@pytest.mark.parametrize(
    ("timing", "expected"),
    [("hand_start", False), ("round_start", False), ("decision", True), ("never", False), ("unknown", None)],
)
def test_heads_up_transition_uses_configured_population_instant(timing, expected):
    policy = FixedLimitRules(D("1"), 2, heads_up_timing=timing)
    timeline = fixed_limit_timeline(
        {
            "BLINDS": [],
            "PRE": [
                ("A", "bets", D("1")),
                ("B", "raises", D("2"), D("2"), D("1"), False),
                ("C", "folds"),
                ("A", "calls", D("1")),
            ],
        },
        ("BLINDS", "PRE"),
        {p: D("20") for p in ("A", "B", "C")},
        {0: D("1")},
        2,
        rules_by_street={0: policy},
    )
    assert timeline[(0, 4)].can_raise is expected
    assert timeline[(0, 4)].nonfolded_count == 2
    assert timeline[(0, 4)].round_start_count == 3
    assert timeline[(0, 4)].dealt_count == 3


def test_round_start_freezes_nonfolded_players_not_responders():
    policy = FixedLimitRules(D("1"), 1, heads_up_timing="round_start")
    timeline = fixed_limit_timeline(
        {
            "BLINDS": [],
            "PRE": [("C", "folds"), ("A", "checks")],
            "NEXT": [("A", "bets", D("1")), ("B", "calls", D("1")), ("A", "checks")],
        },
        ("BLINDS", "PRE", "NEXT"),
        {p: D("20") for p in ("A", "B", "C")},
        {0: D("1"), 1: D("1")},
        1,
        rules_by_street={0: policy, 1: policy},
    )
    assert timeline[(0, 2)].round_start_count == 3
    assert timeline[(1, 4)].round_start_count == 2
    assert timeline[(1, 4)].can_raise is True


def test_third_all_in_is_not_a_two_player_hand():
    state = FixedLimitRound(
        {"A": D("10"), "B": D("10"), "C": D("0")},
        {},
        live_price=D("2"),
        full_bets_used=2,
        all_in={"C"},
    )
    decision = state.decision("A", FixedLimitRules(D("1"), 2, heads_up_timing="decision"))
    assert decision.nonfolded_count == 3
    assert decision.responder_count == 1
    assert decision.can_raise is False


@pytest.mark.parametrize(("cumulative", "expected"), [(True, True), (False, False), (None, None)])
def test_short_all_ins_do_not_reopen_without_explicit_cumulative_policy(cumulative, expected):
    policy = FixedLimitRules(D("1"), 4, all_in_full_bet_fraction=D("1"), cumulative_short_all_ins=cumulative)
    state = FixedLimitRound({"A": D("10"), "B": D("1.4"), "C": D("2"), "D": D("10")}, {})
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", D("1.4"), total_to=D("1.4"), all_in=True, rules=policy)
    state.apply("C", "raises", D("2"), total_to=D("2"), all_in=True, rules=policy)
    assert state.decision("A", policy).can_raise is expected
    assert state.decision("D", policy).can_raise is True


@pytest.mark.parametrize(("increment", "allowed"), [("0.49", False), ("0.50", True), ("0.51", True)])
def test_reopening_threshold_is_inclusive_and_independent_of_cap(increment, allowed):
    policy = FixedLimitRules(D("1"), 4, all_in_full_bet_fraction=D("0.5"), partial_all_in_counts_toward_cap=False)
    total = D("1") + D(increment)
    state = FixedLimitRound({"A": D("10"), "B": total, "C": D("10")}, {})
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", total, total_to=total, all_in=True, rules=policy)
    assert state.full_bets_used == 1
    assert state.decision("A", policy).can_raise is allowed
    assert state.decision("C", policy).can_raise is True


def test_unknown_tournament_field_does_not_infer_heads_up_from_table():
    state = FixedLimitRound({"A": D("10"), "B": D("10")}, {}, live_price=D("2"), full_bets_used=2)
    policy = FixedLimitRules(D("1"), 2, heads_up_timing="tournament_field")
    assert state.decision("A", policy).can_raise is None
    known = FixedLimitRules(D("1"), 2, heads_up_timing="tournament_field", tournament_players_remaining=2)
    assert state.decision("A", known).can_raise is True


@pytest.mark.parametrize("players", [3, 6])
def test_round_start_and_hand_start_do_not_change_after_folds(players):
    names = [f"P{i}" for i in range(players)]
    folds = [(p, "folds") for p in names[2:]]
    actions = {
        "BLINDS": [],
        "PRE": [
            *folds,
            ("P0", "bets", D("1")),
            ("P1", "raises", D("2"), D("2"), D("1"), False),
            ("P0", "calls", D("1"), False),
        ],
        "NEXT": [("P0", "bets", D("1")), ("P1", "calls", D("1"), False)],
    }
    for timing, pre_allowed, next_allowed in (
        ("hand_start", False, False),
        ("round_start", False, True),
        ("decision", True, True),
    ):
        policy = FixedLimitRules(D("1"), 2, heads_up_timing=timing)
        timeline = fixed_limit_timeline(
            actions,
            ("BLINDS", "PRE", "NEXT"),
            {p: D("20") for p in names},
            {0: D("1"), 1: D("1")},
            2,
            rules_by_street={0: policy, 1: policy},
        )
        before = timeline[(0, players + 1)]
        assert before.can_raise is pre_allowed
        assert (before.dealt_count, before.round_start_count, before.nonfolded_count) == (players, players, 2)
        # A fresh round under a cap of one reaches the cap at the first bet.
        next_policy = FixedLimitRules(D("1"), 1, heads_up_timing=timing)
        timeline = fixed_limit_timeline(
            actions,
            ("BLINDS", "PRE", "NEXT"),
            {p: D("20") for p in names},
            {0: D("1"), 1: D("1")},
            2,
            rules_by_street={0: policy, 1: next_policy},
        )
        assert timeline[(1, players + 3)].can_raise is next_allowed


def test_opening_and_partial_counting_are_independent_of_reopening():
    policy = FixedLimitRules(
        D("1"),
        2,
        opening_bet_counts_toward_cap=False,
        all_in_full_bet_fraction=D("0.5"),
        partial_all_in_counts_toward_cap=False,
    )
    state = FixedLimitRound({"A": D("10"), "B": D("1.5"), "C": D("10")}, {})
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", D("1.5"), total_to=D("1.5"), rules=policy)  # stack exhausted
    result = state.decision("A", policy)
    assert result.full_bets_used == 0
    assert result.partial_raises == 1
    assert result.can_raise is True
    state.apply("A", "raises", D("1.5"), total_to=D("2.5"), rules=policy)
    assert state.full_bets_used == 1
    assert state.decision("C", policy).can_raise is True


def test_invalid_profile_and_unknown_cap_are_conservative():
    state = FixedLimitRound({"A": D("10"), "B": D("10")}, {})
    assert state.decision("A", FixedLimitRules(D("1"), None)).can_bet is True
    state.apply("B", "bets", D("1"), rules=FixedLimitRules(D("1"), None))
    assert state.decision("A", FixedLimitRules(D("1"), None)).can_raise is None
    assert state.decision("A", FixedLimitRules(D("1"), 4, all_in_full_bet_fraction=D("0"))).can_raise is None


@pytest.mark.parametrize(("uncapped", "timing"), [(False, "round_start"), (True, "never"), (True, "unknown")])
def test_contradictory_heads_up_policies_do_not_grant_raise_rights(uncapped, timing):
    state = FixedLimitRound({"A": D("10"), "B": D("10")}, {}, live_price=D("2"), full_bets_used=2)
    policy = FixedLimitRules(D("1"), 2, heads_up_uncapped=uncapped, heads_up_timing=timing)
    result = state.decision("A", policy)
    assert result.can_raise is None
    assert result.reason == "fixed_limit_rule_unknown"
    assert result.can_call is True


@pytest.mark.parametrize(("seats", "expected"), [(2, True), (6, False), (None, None)])
def test_table_capacity_is_distinct_from_players_dealt(seats, expected):
    state = FixedLimitRound({"A": D("10"), "B": D("10")}, {}, live_price=D("2"), full_bets_used=2)
    policy = FixedLimitRules(D("1"), 2, heads_up_timing="table_2max", table_max_seats=seats)
    assert state.decision("A", policy).can_raise is expected


def test_full_all_in_counts_once_and_short_blind_keeps_actual_post():
    policy = FixedLimitRules(D("1"), 3, all_in_full_bet_fraction=D("0.5"), partial_all_in_counts_toward_cap=False)
    timeline = fixed_limit_timeline(
        {
            "BLINDS": [("BB", "big blind", D("0.4")), ("Dead", "dead blind", D("0.2"))],
            "PRE": [("A", "raises", D("1"), D("2"), D("1"), False), ("C", "calls", D("2"), False)],
        },
        ("BLINDS", "PRE"),
        {"A": D("2"), "BB": D("0.4"), "C": D("10"), "Dead": D("10")},
        {0: D("1")},
        3,
        rules_by_street={0: policy},
    )
    after = timeline[(0, 4)]
    assert (after.live_big_blind, after.short_big_blind, after.dead_blind) == (D("0.4"), True, D("0.2"))
    assert after.full_bets_used == 2
    assert after.full_raises == 1


@pytest.mark.parametrize("response", ["folds", "calls", "raises"])
def test_response_does_not_change_its_own_pre_action_opportunity(response):
    policy = FixedLimitRules(D("1"), 3, heads_up_timing="round_start")
    actions = {"BLINDS": [], "PRE": [("A", "bets", D("1")), ("B", response, D("1"))]}
    timeline = fixed_limit_timeline(
        actions, ("BLINDS", "PRE"), {"A": D("10"), "B": D("10")}, {0: D("1")}, 3, rules_by_street={0: policy}
    )
    reference = fixed_limit_timeline(
        {"BLINDS": [], "PRE": [("A", "bets", D("1")), ("B", "calls", D("1"))]},
        ("BLINDS", "PRE"),
        {"A": D("10"), "B": D("10")},
        {0: D("1")},
        3,
        rules_by_street={0: policy},
    )
    assert timeline[(0, 2)] == reference[(0, 2)]


def test_pre_action_facts_and_research_ledger_are_json_safe(tmp_path):
    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.player_situations import decision_contexts
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
    from fpdb_3_legacy.research_draw_advantage import _decision_ledger_rows

    fixture = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    config_path = tmp_path / "HUD_config.xml"
    config_path.write_bytes((Path(__file__).resolve().parents[1] / "HUD_config.xml.example").read_bytes())
    config = Configuration.Config(file=str(config_path))
    (hand,) = PokerStars(config=config, in_path=str(fixture), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    actions = hand.stats.getHandsActions()
    policy = FixedLimitRules(D("1"), 4, heads_up_timing="round_start", blind_counts_toward_cap=False)
    timeline = fixed_limit_timeline(
        hand.actions,
        hand.actionStreets,
        {p[1]: D(p[2]) for p in hand.players},
        {0: D("1"), 1: D("1")},
        4,
        rules_by_street={0: policy, 1: policy},
    )
    context = next(
        c for c in decision_contexts(hand, hand.stats.getHandsPlayers(), actions, timeline) if c.action_no == 7
    )
    assert context.draw_observations_authoritative is True
    facts = context.fixed_limit_facts
    assert facts["dealt_count"] == 2
    assert facts["round_start_count"] == 2
    assert facts["heads_up_timing"] == "round_start"
    assert facts["blind_counts_toward_cap"] is False
    rows = _decision_ledger_rows([(context, "checks")], context.variant, "synthetic", context.draw_number)
    assert all(row["fixed_limit_facts"] == facts for row in rows)
    json.dumps(rows)


@pytest.mark.parametrize("posted", [D("0.4"), D("1")])
@pytest.mark.parametrize("counts", [True, False])
def test_blind_cap_policy_uses_nominal_price_with_short_or_full_post(posted, counts):
    policy = FixedLimitRules(D("1"), 2, blind_counts_toward_cap=counts)
    timeline = fixed_limit_timeline(
        {
            "BLINDS": [("BB", "big blind", posted), ("Dead", "dead blind", D("0.2"))],
            "PRE": [("A", "raises", D("1"), D("2"), D("1"), False), ("C", "calls", D("2"))],
        },
        ("BLINDS", "PRE"),
        {"BB": posted, "Dead": D("10"), "A": D("10"), "C": D("10")},
        {0: D("1")},
        2,
        rules_by_street={0: policy},
    )
    first, after = timeline[(0, 3)], timeline[(0, 4)]
    assert first.live_price == D("1")
    assert first.full_bets_used == int(counts)
    assert after.full_bets_used == 1 + int(counts)
    assert after.can_raise is (not counts)


def test_two_dealt_players_trigger_hand_start_exception():
    state = FixedLimitRound({"A": D("10"), "B": D("10")}, {}, live_price=D("2"), full_bets_used=2)
    result = state.decision("A", FixedLimitRules(D("1"), 2, heads_up_timing="hand_start"))
    assert result.dealt_count == 2 and result.can_raise is True


def test_unknown_cap_unit_only_blocks_at_boundary():
    policy = FixedLimitRules(D("1"), 2, blind_counts_toward_cap=None)
    timeline = fixed_limit_timeline(
        {
            "BLINDS": [("BB", "big blind", D("1"))],
            "PRE": [("A", "raises", D("1"), D("2"), D("1"), False), ("BB", "calls", D("1"))],
        },
        ("BLINDS", "PRE"),
        {"A": D("10"), "BB": D("10")},
        {0: D("1")},
        2,
        rules_by_street={0: policy},
    )
    assert timeline[(0, 2)].can_raise is True
    assert timeline[(0, 3)].can_raise is None


@pytest.mark.parametrize("cumulative", [None, False, True])
def test_combined_short_raises_require_full_bet_and_explicit_cap_policy(cumulative):
    policy = FixedLimitRules(D("1"), 2, all_in_full_bet_fraction=D("0.75"), cumulative_short_all_ins=cumulative)
    state = FixedLimitRound({"A": D("10"), "B": D("1.4"), "C": D("1.8"), "D": D("10")}, {})
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", D("1.4"), total_to=D("1.4"), all_in=True, rules=policy)
    state.apply("C", "raises", D("1.8"), total_to=D("1.8"), all_in=True, rules=policy)
    assert state.decision("A", policy).can_raise is False


def test_unknown_accumulated_cap_unit_at_full_bet_boundary():
    policy = FixedLimitRules(D("1"), 2, all_in_full_bet_fraction=D("0.75"))
    state = FixedLimitRound({"A": D("10"), "B": D("1.5"), "C": D("2"), "D": D("10")}, {})
    state.apply("A", "bets", D("1"), rules=policy)
    state.apply("B", "raises", D("1.5"), total_to=D("1.5"), all_in=True, rules=policy)
    state.apply("C", "raises", D("2"), total_to=D("2"), all_in=True, rules=policy)
    assert state.decision("D", policy).can_raise is None


def test_short_opening_obeys_opening_cap_policy():
    policy = FixedLimitRules(
        D("1"),
        2,
        opening_bet_counts_toward_cap=False,
        partial_all_in_counts_toward_cap=True,
        all_in_full_bet_fraction=D("0.5"),
    )
    state = FixedLimitRound({"A": D("0.5"), "B": D("10")}, {})
    state.apply("A", "bets", D("0.5"), all_in=True, rules=policy)
    assert state.full_bets_used == 0
