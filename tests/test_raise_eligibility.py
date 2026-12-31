"""Decision-level legality for raises over short all-ins and dead action."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.derived_stats_preflop import _preflop_raise_is_open
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.raise_eligibility import (
    BettingAction,
    PreActionBettingState,
    classify_raise_eligibility,
    hand_decision_timeline,
)
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture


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


def _no_responder_hand_text() -> str:
    return """PokerStars Game #99000000001: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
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
"""


def _short_opening_shove_hand_text() -> str:
    return """PokerStars Game #99000000011: Hold'em No Limit ($0.50/$1.00 USD) - 2009/11/25 6:21:05 ET
Table 'Test XI' 3-max Seat #1 is the button
Seat 1: A ($10 in chips)
Seat 2: B ($1.50 in chips)
Seat 3: C ($10 in chips)
B: posts small blind $0.50
C: posts big blind $1.00
*** HOLE CARDS ***
Dealt to A [4c 8h]
A: calls $1.00
B: raises $0.50 to $1.50 and is all-in
C: calls $0.50
A: folds
Uncalled bet ($0.50) returned to C
C collected $4.00 from pot
*** SUMMARY ***
Total pot $4.00 | Rake $0
Seat 1: A folded before Flop
Seat 2: B collected ($4.00)
Seat 3: C folded before Flop
"""


def test_shove_with_no_responsive_opponent_cannot_be_raised():
    prior = [
        ("Co", "folds", 0, None, False),
        ("Btn", "raises", 90, 100, True),
        ("Small", "folds", 0, None, False),
    ]
    result = classify_raise_eligibility(prior, "Big", ["Co", "Btn", "Small", "Big"])
    assert (result.can_raise, result.reason) == (False, "no_responsive_opponent")


def test_missing_big_blind_keeps_preflop_statistics_on_fallback_path():
    hand, _ = _parsed_stats("""PokerStars Game #99000000009: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test VI' 6-max Seat #2 is the button
Seat 1: A ($10 in chips)
Seat 2: B ($10 in chips)
Seat 3: C ($10 in chips)
Seat 4: D ($10 in chips)
A: posts small blind $0.05
B: posts big blind $0.10
*** HOLE CARDS ***
Dealt to A [4c 8h]
C: raises $0.20 to $0.30
D: raises $0.30 to $0.60
A: calls $0.55
B: folds
C: raises $0.60 to $1.20
D: folds
A: folds
Uncalled bet ($0.60) returned to C
C collected $1.25 from pot
*** SUMMARY ***
Total pot $1.25 | Rake $0
Seat 1: A folded before Flop
Seat 2: B folded before Flop
Seat 3: C collected ($1.25)
Seat 4: D folded before Flop
""")
    hand.gametype["bb"] = None

    stats = DerivedStats()
    stats.getStats(hand)

    assert stats.handsplayers["C"].get("street0_3BChance") is not None


def test_fixed_limit_fallback_keeps_the_legacy_raise_opportunity():
    assert _preflop_raise_is_open([], "A", ("A", "B"), None, "fl", None) is True


def test_fixed_limit_postflop_fallback_keeps_legacy_raise_opportunities():
    gametype = {"base": "hold", "limitType": "fl", "bb": "1"}
    streets = ["BLINDSANTES", "PREFLOP", "FLOP"]
    hand_3bet = SimpleNamespace(
        gametype=gametype,
        actionStreets=streets,
        actions={
            "BLINDSANTES": [],
            "PREFLOP": [],
            "FLOP": [
                ("A", "bets", Decimal("1"), False),
                ("C", "calls", Decimal("1"), False),
                ("B", "raises", Decimal("0.5"), Decimal("1.5"), Decimal("0.5"), True),
                ("C", "raises", Decimal("0.5"), Decimal("2"), Decimal("0.5"), False),
            ],
        },
    )
    hand_4bet = SimpleNamespace(
        gametype={"base": "hold", "limitType": "fl", "bb": "1"},
        actionStreets=streets,
        actions={
            "BLINDSANTES": [],
            "PREFLOP": [],
            "FLOP": [
                ("A", "bets", Decimal("1"), False),
                ("B", "raises", Decimal("1"), Decimal("2"), Decimal("1"), False),
                ("D", "calls", Decimal("2"), False),
                ("C", "raises", Decimal("0.5"), Decimal("2.5"), Decimal("0.5"), True),
                ("D", "raises", Decimal("0.5"), Decimal("3"), Decimal("0.5"), False),
            ],
        },
    )
    stats = DerivedStats()
    stats.handsplayers = {player: {} for player in ("A", "B", "C", "D")}

    stats.calc3BetPostflop(hand_3bet)
    stats.calc4BetPostflop(hand_4bet)

    assert stats.handsplayers["C"]["street1_3BChance"] is True
    assert stats.handsplayers["C"]["street1_3BDone"] is True
    assert stats.handsplayers["D"]["street1_4BChance"] is True
    assert stats.handsplayers["D"]["street1_4BDone"] is True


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
    assert decision.pot_unopened is True
    assert decision.voluntary_entry_seen is False


def test_incremental_state_keeps_short_all_in_below_opening_increment_closed():
    state = PreActionBettingState({"A": Decimal("2"), "B": Decimal("2"), "C": Decimal("1.15")})
    state.apply(BettingAction("A", "bet", Decimal("1.00"), Decimal("1.00")))
    state.apply(BettingAction("B", "call", Decimal("1.00")))
    state.apply(BettingAction("C", "raise", Decimal("1.15"), Decimal("1.15"), all_in=True))
    decision = state.decision("A")
    assert decision.to_call == Decimal("0.15")
    assert decision.can_raise is False
    assert decision.reason == "action_not_reopened"


def test_postflop_short_all_in_opening_bet_keeps_nominal_minimum_raise():
    state = PreActionBettingState(
        {"B": Decimal("0.5"), "C": Decimal("10"), "D": Decimal("1"), "E": Decimal("10")},
        minimum_raise=Decimal("1"),
    )
    state.next_street()
    state.apply(BettingAction("B", "bet", Decimal("0.5"), Decimal("0.5"), all_in=True))
    state.apply(BettingAction("C", "call", Decimal("0.5")))
    state.apply(BettingAction("D", "raise", Decimal("0.5"), Decimal("1"), all_in=True))
    state.apply(BettingAction("E", "call", Decimal("1")))

    decision = state.decision("C")
    assert decision.to_call == Decimal("0.5")
    assert decision.can_raise is False
    assert decision.reason == "action_not_reopened"


def test_stack_exhaustion_infers_short_all_in_when_flag_is_missing():
    def after_short_all_in(*, explicit_all_in: bool) -> PreActionBettingState:
        state = PreActionBettingState({"A": Decimal("2"), "B": Decimal("2"), "C": Decimal("1.15")})
        state.apply(BettingAction("A", "bet", Decimal("1"), Decimal("1")))
        state.apply(BettingAction("B", "call", Decimal("1")))
        state.apply(BettingAction("C", "raise", Decimal("1.15"), Decimal("1.15"), all_in=explicit_all_in))
        return state

    inferred = after_short_all_in(explicit_all_in=False)
    explicit = after_short_all_in(explicit_all_in=True)

    # C's stack is exhausted by the raise-to 1.15. The live price therefore
    # advances only 0.15 above A/B's 1.00, below the full raise threshold of 1.
    assert inferred.remaining["C"] == Decimal("0")
    assert inferred.all_in == explicit.all_in == {"C"}
    assert inferred.live_price == explicit.live_price == Decimal("1.15")
    assert inferred.last_full_raise == explicit.last_full_raise == Decimal("1")
    assert inferred.live_price - Decimal("1") == Decimal("0.15")

    for player in ("A", "B"):
        inferred_decision = inferred.decision(player)
        explicit_decision = explicit.decision(player)
        assert inferred_decision.to_call == explicit_decision.to_call == Decimal("0.15")
        assert inferred_decision.can_raise is explicit_decision.can_raise is False
        assert inferred_decision.reason == explicit_decision.reason == "action_not_reopened"


def test_incremental_preflop_state_seeds_reopening_minimum_from_live_big_blind():
    state = PreActionBettingState(
        {"A": Decimal("10"), "B": Decimal("1.5"), "BB": Decimal("10")},
        minimum_raise=Decimal("1"),
    )
    state.apply(BettingAction("BB", "post", Decimal("1"), live_post=True))
    state.apply(BettingAction("A", "call", Decimal("1")))
    state.apply(BettingAction("B", "raise", Decimal("0.5"), Decimal("1.5"), all_in=True))
    state.apply(BettingAction("BB", "call", Decimal("0.5")))

    decision = state.decision("A")
    assert (decision.can_raise, decision.reason) == (False, "action_not_reopened")


def test_initial_round_keeps_configured_minimum_after_short_opening_all_in():
    state = PreActionBettingState(
        {"A": Decimal("10"), "B": Decimal("0.20"), "C": Decimal("0.40"), "D": Decimal("10")},
        minimum_raise=Decimal("1"),
    )
    state.apply(BettingAction("B", "bet", Decimal("0.20"), Decimal("0.20"), all_in=True))
    state.apply(BettingAction("A", "call", Decimal("0.20")))
    state.apply(BettingAction("C", "raise", Decimal("0.20"), Decimal("0.40"), all_in=True))

    decision = state.decision("A")
    assert state.last_full_raise == Decimal("1")
    assert decision.responders == ("D",)
    assert decision.to_call == Decimal("0.20")
    assert decision.can_raise is False
    assert decision.reason == "action_not_reopened"


def test_free_checker_can_raise_but_has_no_positive_call_or_limp_price():
    state = PreActionBettingState(
        {"Checked": Decimal("1"), "Deep": Decimal("1"), "Caller": Decimal("1")},
        live_posts={"Checked": Decimal("0.10"), "Deep": Decimal("0.10")},
    )
    decision = state.decision("Checked")
    assert decision.pot_unopened is True
    assert decision.to_call == 0
    assert decision.can_check is True
    assert decision.can_call is False
    assert decision.can_raise is True
    state.apply(BettingAction("Checked", "checks"))
    assert state.decision("Caller").pot_unopened is True
    state.apply(BettingAction("Caller", "call", Decimal("0.10")))
    assert state.decision("Deep").pot_unopened is False


def test_checker_keeps_raise_rights_after_short_all_in_bets():
    state = PreActionBettingState(
        {"A": Decimal("10"), "B": Decimal("0.20"), "C": Decimal("0.40"), "D": Decimal("10")},
        minimum_raise=Decimal("1"),
    )
    state.next_street()
    state.apply(BettingAction("A", "check"))
    state.apply(BettingAction("B", "bet", Decimal("0.20"), Decimal("0.20"), all_in=True))
    state.apply(BettingAction("C", "raise", Decimal("0.20"), Decimal("0.40"), all_in=True))
    state.apply(BettingAction("D", "call", Decimal("0.40")))

    decision = state.decision("A")
    assert decision.to_call == Decimal("0.40")
    assert decision.can_raise is True
    assert decision.reason == "raise_open"


def test_additional_bb_steal_positions_keep_legal_raise_options_from_parsed_fixture():
    """The eight changed steal opportunities still have a legal raise and responders.

    This test builds each pre-action state from parser output and the original forced
    posts. It verifies legality facts; the statistical consumer still needs migration
    before these flags can be claimed as production classifications.
    """
    fixture = Path("regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt")
    parser = PokerStars(config=_Config())
    parser.obs = fixture.read_text(encoding="utf-8")
    parser.index = 0
    parser.readFile = lambda: True
    selected = {35824123646, 35824693077, 35824834814, 35825152132}
    parsed = {}
    for raw in parser.allHandsAsList():
        hand = parser.processHand(raw)
        if int(hand.handid) in selected:
            parsed[int(hand.handid)] = hand

    opportunities = {
        35824123646: {"Pho3nix.two": Decimal("0.10")},
        35824693077: {
            "k1tt9nM1nd": Decimal("0.10"),
            "DSOR65": Decimal("0.10"),
            "Hero": Decimal("0.05"),
        },
        35824834814: {"k1tt9nM1nd": Decimal("0.10"), "DSOR65": Decimal("0.10")},
        35825152132: {"espanol63": Decimal("0.10"), "Patman01": Decimal("0.05")},
    }
    assert set(parsed) == set(opportunities)
    for hand_id, actors in opportunities.items():
        hand = parsed[hand_id]
        posts: dict[str, Decimal] = {}
        for player, post_kind in hand.posted:
            amount = Decimal("0.05") if post_kind == "small blind" else Decimal("0.10")
            posts[player] = posts.get(player, Decimal(0)) + amount
        initial = {player: amount + posts.get(player, Decimal(0)) for player, amount in hand.stacks.items()}
        state = PreActionBettingState(initial, live_posts=posts)
        actions = hand.actions[hand.actionStreets[1]]
        observed: set[str] = set()
        for action in actions:
            player, kind = action[:2]
            if player in actors:
                decision = state.decision(player)
                assert decision.pot_unopened is True, (hand_id, player)
                assert decision.to_call == actors[player], (hand_id, player)
                assert decision.can_call is True, (hand_id, player)
                assert decision.can_raise is True, (hand_id, player)
                # With no prior voluntary raise, NLHE's minimum opening raise
                # is to $0.20; each parsed stack has ample chips behind.
                minimum_raise_to = Decimal(hand.gametype["bb"]) * 2
                assert minimum_raise_to == Decimal("0.20")
                assert hand.stacks[player] > Decimal("0.20")
                assert decision.responders, (hand_id, player)
                assert "side_pot_eligibility" in decision.unsupported_rules
                observed.add(player)
            amount = action[2] if len(action) >= 3 and isinstance(action[2], Decimal) else Decimal(0)
            total_to = action[3] if len(action) >= 4 and isinstance(action[3], Decimal) else None
            all_in = len(action) >= 4 and isinstance(action[-1], bool) and action[-1]
            state.apply(BettingAction(player, kind, amount, total_to, all_in))
        assert observed == set(actors), (hand_id, set(actors) - observed)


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
    assert not decision.responders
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


def test_cumulative_short_raises_reopen_only_for_players_who_faced_the_full_increment():
    prior = [
        ("A", "bets", 100, 100, False),
        ("B", "calls", 100, False),
        ("C", "raises", 50, 150, 100, True),
        ("D", "calls", 50, False),
        ("E", "raises", 50, 200, 150, True),
    ]
    result = classify_raise_eligibility(prior, "D", ["A", "B", "C", "D", "E"])
    assert (result.can_raise, result.reason) == (False, "action_not_reopened")

    state = PreActionBettingState({player: Decimal("500") for player in "ABCDE"})
    state.apply(BettingAction("A", "bet", Decimal("100"), Decimal("100")))
    state.apply(BettingAction("B", "call", Decimal("100")))
    state.apply(BettingAction("C", "raise", Decimal("50"), Decimal("150"), all_in=True))
    state.apply(BettingAction("D", "call", Decimal("50")))
    state.apply(BettingAction("E", "raise", Decimal("50"), Decimal("200"), all_in=True))
    assert state.decision("A").can_raise is True
    assert (state.decision("D").can_raise, state.decision("D").reason) == (False, "action_not_reopened")


def test_preflop_short_opening_shove_does_not_reopen_over_a_limper():
    prior = [
        ("A", "calls", 1, False),
        ("B", "raises", 0.5, 1.5, True),
        ("BB", "calls", 0.5, False),
    ]
    result = classify_raise_eligibility(prior, "A", ["A", "B", "BB"], initial_full_raise=Decimal("1"))
    assert (result.can_raise, result.reason) == (False, "action_not_reopened")


def test_preflop_consumer_does_not_count_three_bet_over_short_opening_shove():
    _, stats = _parsed_stats("""PokerStars Game #99000000011: Hold'em No Limit ($0.50/$1.00 USD) - 2009/11/25 6:21:05 ET
Table 'Test XI' 3-max Seat #1 is the button
Seat 1: A ($10 in chips)
Seat 2: B ($1.50 in chips)
Seat 3: C ($10 in chips)
B: posts small blind $0.50
C: posts big blind $1.00
*** HOLE CARDS ***
Dealt to A [4c 8h]
A: calls $1.00
B: raises $0.50 to $1.50 and is all-in
C: calls $0.50
A: folds
B collected $4.00 from pot
*** SUMMARY ***
Total pot $4.00 | Rake $0
Seat 1: A folded before Flop
Seat 2: B collected ($4.00)
Seat 3: C folded before Flop
""")
    assert stats.handsplayers["A"]["street0_3BChance"] is False


def test_preflop_consumer_does_not_count_all_in_call_as_three_bet_opportunity():
    _, stats = _parsed_stats("""PokerStars Game #99000000012: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test XII' 3-max Seat #1 is the button
Seat 1: A ($10 in chips)
Seat 2: B ($10 in chips)
Seat 3: C ($0.90 in chips)
B: posts small blind $0.05
C: posts big blind $0.10
*** HOLE CARDS ***
Dealt to A [4c 8h]
A: raises $0.20 to $0.30
B: raises $0.60 to $0.90
C: calls $0.80 and is all-in
A: folds
B: folds
C collected $2.00 from pot
*** SUMMARY ***
Total pot $2.00 | Rake $0
Seat 1: A folded before Flop
Seat 2: B folded before Flop
Seat 3: C collected ($2.00)
""")
    assert stats.handsplayers["C"]["street0_3BChance"] is False


def _short_stack_facing_open_shove(stack: int) -> str:
    return f"""PokerStars Game #99000000021: Hold'em No Limit ($0.50/$1.00 USD) - 2009/11/25 6:21:05 ET
Table 'Test XXI' 4-max Seat #1 is the button
Seat 1: A (${stack} in chips)
Seat 2: B ($100 in chips)
Seat 3: C ($100 in chips)
Seat 4: D ($8 in chips)
B: posts small blind $0.50
C: posts big blind $1.00
*** HOLE CARDS ***
Dealt to A [4c 8h]
D: raises $7.00 to $8.00 and is all-in
A: folds
B: folds
C: folds
D collected $2.50 from pot
*** SUMMARY ***
Total pot $2.50 | Rake $0
Seat 1: A folded before Flop
Seat 2: B folded before Flop
Seat 3: C folded before Flop
Seat 4: D collected ($2.50)
"""


def test_preflop_pfr_opportunity_requires_chips_beyond_the_call():
    _, short = _parsed_stats(_short_stack_facing_open_shove(5))
    _, equal = _parsed_stats(_short_stack_facing_open_shove(8))
    _, deep = _parsed_stats(_short_stack_facing_open_shove(9))
    for stats in (short, equal, deep):
        assert stats.handsplayers["A"]["street0VPIChance"] is True
        assert stats.handsplayers["A"]["street0Aggr"] is False
    assert short.handsplayers["A"]["street0AggrChance"] is False
    assert equal.handsplayers["A"]["street0AggrChance"] is False
    assert deep.handsplayers["A"]["street0AggrChance"] is True


def test_preflop_pfr_opportunity_survives_later_stack_limited_call():
    _, stats = _parsed_stats("""PokerStars Game #99000000022: Hold'em No Limit ($0.50/$1.00 USD) - 2009/11/25 6:21:05 ET
Table 'Test XXII' 3-max Seat #1 is the button
Seat 1: A ($8 in chips)
Seat 2: B ($8 in chips)
Seat 3: C ($100 in chips)
B: posts small blind $0.50
C: posts big blind $1.00
*** HOLE CARDS ***
Dealt to A [4c 8h]
A: raises $2.00 to $3.00
B: raises $5.00 to $8.00 and is all-in
C: folds
A: calls $5.00 and is all-in
A collected $17.00 from pot
*** SUMMARY ***
Total pot $17.00 | Rake $0
Seat 1: A collected ($17.00)
Seat 2: B showed [2c 3c] and lost
Seat 3: C folded before Flop
""")
    assert stats.handsplayers["A"]["street0AggrChance"] is True
    assert stats.handsplayers["A"]["street0Aggr"] is True


def test_stack_limited_pfr_opportunity_persists_through_cache_rebuild(tmp_path):
    hand_path = tmp_path / "short_stack_pfr.txt"
    hand_path.write_text(_short_stack_facing_open_shove(5), encoding="utf-8")
    database_dir = tmp_path / "db"
    database_dir.mkdir()
    config = golden.build_config(database_dir)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    assert add_declared_fixture(importer, hand_path, "PokerStars", "PokerStars.COM")
    importer.runImport()
    cursor = database.get_cursor()

    def counters():
        return cursor.execute(
            """SELECT hp.street0VPIChance, hp.street0AggrChance, hp.street0Aggr,
                      hc.street0AggrChance, hc.street0Aggr
               FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId
               JOIN HudCache hc ON hc.playerId=hp.playerId WHERE p.name=?""",
            ("A",),
        ).fetchone()

    expected = (1, 0, 0, 0, 0)
    assert counters() == expected
    database.rebuild_cache(None, None, "HudCache")
    assert counters() == expected
    database.disconnect()


def test_preflop_all_in_call_preserves_prior_three_bet_event_and_opportunity():
    _, stats = _parsed_stats("""PokerStars Game #99000000013: Hold'em No Limit ($0.50/$1.00 USD) - 2009/11/25 6:21:05 ET
Table 'Test XIII' 6-max Seat #1 is the button
Seat 1: P1 ($200 in chips)
Seat 2: P2 ($200 in chips)
Seat 3: P3 ($32 in chips)
Seat 4: P4 ($200 in chips)
Seat 5: P5 ($200 in chips)
Seat 6: P6 ($200 in chips)
P5: posts small blind $0.50
P6: posts big blind $1.00
*** HOLE CARDS ***
Dealt to P1 [4c 8h]
P1: raises $2.00 to $3.00
P2: calls $3.00
P3: raises $10.50 to $13.50
P4: folds
P5: raises $34.00 to $47.50
P6: folds
P1: folds
P2: folds
P3: calls $18.50 and is all-in
P3 collected $100.00 from pot
*** SUMMARY ***
Total pot $100.00 | Rake $0
Seat 1: P1 folded before Flop
Seat 2: P2 folded before Flop
Seat 3: P3 collected ($100.00)
Seat 4: P4 folded before Flop
Seat 5: P5 folded before Flop
Seat 6: P6 folded before Flop
""")
    assert stats.handsplayers["P3"]["street0_3BChance"] is True
    assert stats.handsplayers["P3"]["street0_3BDone"] is True


def test_preflop_later_all_in_call_preserves_earlier_three_bet_opportunity():
    _, stats = _parsed_stats("""PokerStars Game #99000000014: Hold'em No Limit ($0.50/$1.00 USD) - 2009/11/25 6:21:05 ET
Table 'Test XIV' 6-max Seat #1 is the button
Seat 1: P1 ($200 in chips)
Seat 2: P2 ($200 in chips)
Seat 3: P3 ($200 in chips)
Seat 4: P4 ($200 in chips)
Seat 5: P5 ($200 in chips)
Seat 6: P6 ($25 in chips)
P5: posts small blind $0.50
P6: posts big blind $1.00
*** HOLE CARDS ***
Dealt to P1 [4c 8h]
P1: calls $1.00
P2: calls $1.00
P3: raises $4.50 to $5.50
P4: folds
P5: folds
P6: calls $4.50
P1: calls $4.50
P2: raises $22.50 to $28.00
P3: raises $67.50 to $95.50
P6: calls $19.50 and is all-in
P1: folds
P2: folds
P3: folds
P6 collected $100.00 from pot
*** SUMMARY ***
Total pot $100.00 | Rake $0
Seat 1: P1 folded before Flop
Seat 2: P2 folded before Flop
Seat 3: P3 folded before Flop
Seat 4: P4 folded before Flop
Seat 5: P5 folded before Flop
Seat 6: P6 collected ($100.00)
""")
    assert stats.handsplayers["P6"]["street0_3BChance"] is True
    assert stats.handsplayers["P6"].get("street0_3BDone", False) is False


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
    hand, stats = _parsed_stats(_no_responder_hand_text())
    assert hand.handid == "99000000001"
    assert stats.handsplayers["Big"]["street0_3BChance"] is False
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    big_fold_index = next(
        index for index, action in enumerate(hand.actions[hand.actionStreets[1]]) if action[:2] == ("Big", "folds")
    )
    assert timeline.decisions[(hand.actionStreets[1], big_fold_index)].reason == "no_responsive_opponent"
    actions = hand.actions[hand.actionStreets[1]]
    result = classify_raise_eligibility(actions[:3], "Big", tuple(stats.handsplayers))
    assert (result.can_raise, result.reason) == (False, "no_responsive_opponent")


def test_real_import_and_cache_rebuild_persist_short_shove_raise_eligibility(tmp_path):
    hand_path = tmp_path / "short_opening_shove.txt"
    hand_path.write_text(_short_opening_shove_hand_text(), encoding="utf-8")
    database_dir = tmp_path / "db"
    database_dir.mkdir()
    config = golden.build_config(database_dir)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    assert add_declared_fixture(importer, hand_path, "PokerStars", "PokerStars.COM")
    importer.runImport()

    cursor = database.get_cursor()

    def player_stats(player_name: str):
        return cursor.execute(
            """SELECT hp.street0_3BChance, hp.street0_3BDone
               FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
               JOIN Players p ON p.id = hp.playerId WHERE h.siteHandNo = ? AND p.name = ?""",
            ("99000000011", player_name),
        ).fetchone()

    expected = (False, False)
    assert player_stats("A") == expected

    def hud_stats(player_name: str):
        player_id = cursor.execute("SELECT id FROM Players WHERE name = ?", (player_name,)).fetchone()[0]
        return cursor.execute(
            """SELECT sum(street0_3BChance), sum(street0_3BDone)
               FROM HudCache WHERE playerId = ?""",
            (player_id,),
        ).fetchone()

    assert hud_stats("A") == (0, 0)
    database.rebuild_cache(None, None, "HudCache")
    assert player_stats("A") == expected
    assert hud_stats("A") == (0, 0)
    database.disconnect()


def test_ambiguous_both_blind_is_marked_unsupported_instead_of_guessed():
    hand = SimpleNamespace(
        gametype={"base": "hold", "limitType": "nl", "bb": "0.10"},
        players=[[1, "A", "10.00", "BTN", None]],
        actionStreets=["BLINDSANTES", "PREFLOP"],
        actions={"BLINDSANTES": [("A", "both", Decimal("0.15"), False)], "PREFLOP": []},
    )

    timeline = hand_decision_timeline(hand)

    assert timeline.decisions is None
    assert timeline.unsupported_reason == "unsupported_forced_post"


def test_timeline_excludes_sitting_out_seats_but_keeps_actual_participants():
    hand = SimpleNamespace(
        gametype={"base": "hold", "limitType": "nl", "bb": "1"},
        players=[
            [1, "A", "10", "BTN", None],
            [2, "B", "10", "BB", None],
            [3, "C", "10", "SB", None],
            [4, "D", "10", "CO", None],
        ],
        actionStreets=["BLINDSANTES", "PREFLOP"],
        actions={
            "BLINDSANTES": [("B", "big blind", "1", False)],
            "PREFLOP": [("A", "calls", "1", False), ("C", "folds", "0", False)],
        },
        sitout={"C", "D"},
    )

    timeline = hand_decision_timeline(hand)

    assert timeline.decisions is not None
    assert timeline.decisions[("PREFLOP", 0)].responders == ("B", "C")
    assert timeline.decisions[("PREFLOP", 1)].responders == ("A", "B")
    assert "D" not in timeline.decisions[("PREFLOP", 1)].responders


def test_short_big_blind_keeps_nominal_preflop_call_price():
    hand = SimpleNamespace(
        gametype={"base": "hold", "limitType": "nl", "bb": "1"},
        players=[[1, "A", "10", "BTN", None], [2, "BB", "0.5", "BB", None], [3, "C", "10", "SB", None]],
        actionStreets=["BLINDSANTES", "PREFLOP"],
        actions={
            "BLINDSANTES": [("BB", "big blind", "0.5", True)],
            "PREFLOP": [("A", "calls", "1", False)],
        },
        sitout=set(),
    )

    timeline = hand_decision_timeline(hand)

    assert timeline.decisions is not None
    decision = timeline.decisions[("PREFLOP", 0)]
    assert decision.to_call == Decimal("1")
    assert decision.can_call is True


def test_straddle_timeline_is_explicitly_unsupported():
    hand = SimpleNamespace(
        gametype={"base": "hold", "limitType": "nl", "bb": "1"},
        players=[[1, "A", "10", "BTN", None]],
        actionStreets=["BLINDSANTES", "PREFLOP"],
        actions={"BLINDSANTES": [("A", "straddle", "2", False)], "PREFLOP": []},
    )

    timeline = hand_decision_timeline(hand)

    assert timeline.decisions is None
    assert timeline.unsupported_reason == "unsupported_straddle_rules"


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
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    assert timeline.decisions[(hand.actionStreets[1], decision_index)].reason == "action_not_reopened"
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
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    assert timeline.decisions[(hand.actionStreets[1], deep_index)].reason == "raise_open"
    assert stats.handsplayers["Deep"]["street0_3BChance"] is True


def test_preflop_all_in_call_does_not_clear_existing_three_bet_chance_at_same_level():
    hand, stats = (
        _parsed_stats("""PokerStars Game #99000000015: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test XV' 3-max Seat #1 is the button
Seat 1: A ($10 in chips)
Seat 2: B ($0.30 in chips)
Seat 3: C ($10 in chips)
B: posts small blind $0.05
C: posts big blind $0.10
*** HOLE CARDS ***
Dealt to A [4c 8h]
A: raises $0.20 to $0.30
B: calls $0.25 and is all-in
C: folds
B collected $0.65 from pot
*** SUMMARY ***
Total pot $0.65 | Rake $0
Seat 1: A folded before Flop
Seat 2: B collected ($0.65)
Seat 3: C folded before Flop
""")
    )
    # Model a previously recorded opportunity, then replay an all-in call at
    # the same betting level. The all-in action must not overwrite that bit.
    stats.handsplayers["B"]["street0_3BChance"] = True

    stats.calc34BetStreet0(hand)

    assert stats.handsplayers["B"]["street0_3BChance"] is True
