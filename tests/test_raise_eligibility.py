"""Decision-level legality for raises over short all-ins and dead action."""

from decimal import Decimal

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.raise_eligibility import BettingAction, PreActionBettingState, classify_raise_eligibility


class _Config:
    def get_import_parameters(self):
        return {
            "saveActions": True,
            "callFpdbHud": False,
            "cacheSessions": False,
            "publicDB": False,
            "importFilters": [],
            "handCount": 0,
            "fastFold": False,
            "ringFilter": True,
            "tourneyFilter": True,
        }

    def get_site_id(self, _sitename):
        return 32


def _parsed_stats(hand_text):
    parser = PokerStars(config=_Config())
    parser.obs = hand_text
    parser.index = 0
    parser.readFile = lambda: True
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    hand = parser.processHand(hands[0])
    stats = DerivedStats()
    stats.getStats(hand)
    return hand, stats


def test_shove_with_no_responsive_opponent_cannot_be_raised():
    prior = [
        ("Co", "folds", 0, None, False),
        ("Btn", "raises", 90, 100, True),
        ("Small", "folds", 0, None, False),
    ]
    result = classify_raise_eligibility(prior, "Big", ["Co", "Btn", "Small", "Big"])
    assert (result.can_raise, result.reason) == (False, "no_responsive_opponent")


def test_incremental_state_uses_live_posts_but_excludes_dead_money_from_call_price():
    state = PreActionBettingState(
        {"Poster": Decimal("1.00"), "Caller": Decimal("1.00")},
        live_posts={"Poster": Decimal("0.10"), "Caller": Decimal("0.40")},
    )
    state._post("Poster", Decimal("0.20"), live=False)
    decision = state.decision("Poster")
    assert decision.to_call == Decimal("0.30")
    assert decision.can_call is True
    assert decision.can_raise is True
    assert decision.pot_unopened is False


def test_incremental_state_keeps_short_all_in_below_opening_increment_closed():
    state = PreActionBettingState({"A": Decimal("2"), "B": Decimal("2"), "C": Decimal("1.15")})
    state.apply(BettingAction("A", "bet", Decimal("1.00"), Decimal("1.00")))
    state.apply(BettingAction("B", "call", Decimal("1.00")))
    state.apply(BettingAction("C", "raise", Decimal("1.15"), Decimal("1.15"), all_in=True))
    decision = state.decision("A")
    assert decision.to_call == Decimal("0.15")
    assert decision.can_raise is False
    assert decision.reason == "action_not_reopened"


def test_free_checker_can_raise_but_has_no_positive_call_or_limp_price():
    state = PreActionBettingState({"Checked": Decimal("1"), "Deep": Decimal("1")})
    decision = state.decision("Checked")
    assert decision.pot_unopened is True
    assert decision.to_call == 0
    assert decision.can_check is True
    assert decision.can_call is False
    assert decision.can_raise is True


def test_call_only_stack_can_call_without_a_legal_raise():
    state = PreActionBettingState({"Short": Decimal("0.10"), "Deep": Decimal("2")})
    state.live_price = Decimal("0.10")
    state.street_commitment["Short"] = Decimal("0")
    decision = state.decision("Short")
    assert decision.to_call == Decimal("0.10")
    assert decision.can_call is True
    assert decision.can_raise is False


def test_fold_and_all_in_status_carry_across_streets():
    state = PreActionBettingState({"Folded": Decimal("1"), "AllIn": Decimal("0"), "Live": Decimal("1")})
    state.folded.add("Folded")
    state.all_in.add("AllIn")
    state.next_street()
    decision = state.decision("Live")
    assert decision.responders == ()
    assert decision.reason == "no_responsive_opponent"
    assert decision.unsupported_rules == ("fixed_limit_caps", "pot_limit_sizing", "side_pot_eligibility")


def test_short_all_in_does_not_reopen_action_for_prior_actor():
    prior = [
        ("Btn", "raises", 20, 30, False),
        ("Small", "calls", 25, None, False),
        ("Big", "raises", 10, 40, True),
    ]
    result = classify_raise_eligibility(prior, "Btn", ["Btn", "Small", "Big"])
    assert (result.can_raise, result.reason) == (False, "action_not_reopened")


def test_cumulative_short_all_ins_reopen_after_full_raise_increment():
    prior = [
        ("A", "raises", 100, 100, 0, False),
        ("B", "calls", 100, False),
        ("C", "raises", 50, 150, 100, True),
        ("D", "raises", 50, 200, 150, True),
    ]
    result = classify_raise_eligibility(prior, "A", ["A", "B", "C", "D", "E"])
    assert (result.can_raise, result.reason) == (True, "raise_open")


def test_all_in_call_tuple_does_not_count_as_a_responsive_opponent():
    prior = [("Short", "calls", 25, True)]
    result = classify_raise_eligibility(prior, "Deep", ["Deep", "Short"])
    assert (result.can_raise, result.reason) == (False, "no_responsive_opponent")


def test_full_all_in_raise_reopens_action_for_prior_actor():
    prior = [
        ("Btn", "raises", 20, 30, 10, False),
        ("Small", "calls", 25, False),
        ("Big", "raises", 25, 50, 10, True),
    ]
    result = classify_raise_eligibility(prior, "Btn", ["Btn", "Small", "Big", "Deep"])
    assert (result.can_raise, result.reason) == (True, "raise_open")


def test_postflop_short_all_in_raise_does_not_reopen_prior_bettor():
    prior = [
        ("p1", "bets", 10, False),
        ("p2", "raises", 5, 15, 5, True),
        ("p3", "calls", 15, False),
    ]
    result = classify_raise_eligibility(prior, "p1", ["p1", "p2", "p3", "p4"])
    assert (result.can_raise, result.reason) == (False, "action_not_reopened")


def test_short_all_in_raise_after_opening_bet_does_not_reopen_action():
    prior = [
        ("A", "bets", 100, False),
        ("B", "calls", 100, False),
        ("C", "raises", 10, 110, True),
    ]
    result = classify_raise_eligibility(prior, "A", ["A", "B", "C"])
    assert (result.can_raise, result.reason) == (False, "action_not_reopened")


def test_inactive_players_do_not_create_a_raise_option():
    prior = [("Small", "folds", 0, False)]
    result = classify_raise_eligibility(prior, "Big", ["Big"])
    assert (result.can_raise, result.reason) == (False, "no_responsive_opponent")


def test_four_bet_chance_obeys_short_vs_full_all_in_reopening():
    _, short_stats = (
        _parsed_stats("""PokerStars Game #99000000009: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test VI' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($0.40 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: raises $0.10 to $0.40 and is all-in
Big: calls $0.30
Btn: folds
Small collected $0.80 from pot
*** SUMMARY ***
Total pot $0.80 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small collected ($0.80)
Seat 4: Big folded before Flop
""")
    )
    assert short_stats.handsplayers["Btn"]["street0_4BChance"] is False

    _, full_stats = (
        _parsed_stats("""PokerStars Game #99000000010: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test VII' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($0.70 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: raises $0.40 to $0.70 and is all-in
Big: calls $0.60
Btn: folds
Small collected $1.40 from pot
*** SUMMARY ***
Total pot $1.40 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small collected ($1.40)
Seat 4: Big folded before Flop
""")
    )
    assert full_stats.handsplayers["Btn"]["street0_4BChance"] is True


def test_unacted_deep_player_can_raise_over_all_in():
    prior = [
        ("Co", "folds", 0, None, False),
        ("Btn", "raises", 90, 100, True),
        ("Small", "folds", 0, None, False),
    ]
    result = classify_raise_eligibility(prior, "Big", ["Co", "Btn", "Small", "Big", "Deep"])
    assert result.can_raise is True
    assert result.reason == "raise_open"


def test_issue_99000000001_parses_and_does_not_count_bb_3bet():
    hand, stats = (
        _parsed_stats("""PokerStars Game #99000000001: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($1 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: folds
Btn: raises $0.90 to $1 and is all-in
Small: folds
Big: folds
Uncalled bet ($0.90) returned to Btn
Btn collected $0.25 from pot
*** SUMMARY ***
Total pot $0.25 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn collected ($0.25)
Seat 3: Small folded before Flop
Seat 4: Big folded before Flop
""")
    )
    assert hand.handid == "99000000001"
    assert stats.handsplayers["Big"]["street0_3BChance"] is False
    actions = hand.actions[hand.actionStreets[1]]
    result = classify_raise_eligibility(actions[:3], "Big", tuple(stats.handsplayers))
    assert (result.can_raise, result.reason) == (False, "no_responsive_opponent")


def test_issue_99000000007_parses_short_raise_without_reopening_btn():
    hand, stats = (
        _parsed_stats("""PokerStars Game #99000000007: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($0.40 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: calls $0.25
Big: raises $0.10 to $0.40 and is all-in
Btn: folds
Small: folds
Uncalled bet ($0.10) returned to Big
Big collected $0.90 from pot
*** SUMMARY ***
Total pot $0.90 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($0.90)
""")
    )
    assert hand.handid == "99000000007"
    actions = hand.actions[hand.actionStreets[1]]
    decision_index = next(i for i, action in enumerate(actions) if action[0] == "Btn" and action[1] == "folds")
    result = classify_raise_eligibility(actions[:decision_index], "Btn", tuple(stats.handsplayers))
    assert (result.can_raise, result.reason) == (False, "action_not_reopened")
    assert stats.handsplayers["Btn"]["street0_3BChance"] is False
    assert stats.handsplayers["Btn"].get("street0_3BDone", False) is False


def test_parsed_multiway_shove_leaves_raise_option_for_unacted_deep_player():
    hand, stats = (
        _parsed_stats("""PokerStars Game #99000000008: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test V' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($1 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($10 in chips)
Seat 5: Deep ($10 in chips)
Seat 6: Other ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Deep [4c 8h]
Co: folds
Btn: raises $0.90 to $1 and is all-in
Small: folds
Big: folds
Deep: folds
Other: calls $0.10
Uncalled bet ($0.90) returned to Btn
Btn collected $0.25 from pot
*** SUMMARY ***
Total pot $0.25 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn collected ($0.25)
Seat 3: Small folded before Flop
Seat 4: Big folded before Flop
Seat 5: Deep folded before Flop
Seat 6: Other collected ($0.25)
""")
    )
    assert hand.handid == "99000000008"
    actions = hand.actions[hand.actionStreets[1]]
    deep_index = next(i for i, action in enumerate(actions) if action[0] == "Deep" and action[1] == "folds")
    result = classify_raise_eligibility(actions[:deep_index], "Deep", tuple(stats.handsplayers))
    assert (result.can_raise, result.reason) == (True, "raise_open")
    assert stats.handsplayers["Deep"]["street0_3BChance"] is True
