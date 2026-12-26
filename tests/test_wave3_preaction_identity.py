"""Source identity, prefix invariance and explicit betting rights."""

from copy import deepcopy
from decimal import Decimal as D
from types import SimpleNamespace

from fpdb_3_legacy.raise_eligibility import BettingAction, PreActionBettingState, hand_decision_timeline


def _hand():
    return SimpleNamespace(
        sitename="TestRoom",
        handid="99000000031",
        gametype={"base": "hold", "category": "holdem", "limitType": "nl", "bb": "1"},
        players=[(1, "A", "100"), (2, "B", "100"), (3, "C", "100"), (4, "Ghost", "100")],
        _source_seats=(
            (1, "A", "100", False),
            (2, "B", "100", False),
            (3, "C", "100", False),
            (4, "Ghost", "100", True),
        ),
        sitout={"Ghost"},
        dealt=set(),
        collectees=set(),
        shown=set(),
        actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
        actions={
            "BLINDSANTES": [("A", "small blind", D("0.5")), ("B", "big blind", D(1))],
            "PREFLOP": [
                ("C", "raises", D(2), D(3), D(1), False),
                ("A", "folds"),
                ("B", "calls", D(2), False),
            ],
            "FLOP": [("B", "checks"), ("C", "bets", D(4), False), ("B", "folds")],
        },
    )


def test_source_action_numbers_match_persisted_global_action_no():
    timeline = hand_decision_timeline(_hand())
    assert timeline.decisions is not None
    decision = timeline.decisions["FLOP", 2]
    source = decision.source_id
    assert source is not None
    assert (source.room, source.hand, source.variant, source.seat) == ("TestRoom", "99000000031", "holdem", 2)
    assert (source.street, source.source_action) == ("flop", 8)
    assert source.for_statistic("check_raise", "2").statistic == "check_raise"
    assert (decision.facing_seat, decision.facing_source_action) == (3, 7)
    assert timeline.decisions["PREFLOP", 2].facing_source_action == 3


def test_future_showdown_and_winnings_do_not_add_a_responder():
    hand = _hand()
    before = hand_decision_timeline(hand)
    changed = deepcopy(hand)
    changed.shown = {"Ghost"}
    changed.collectees = {"Ghost"}
    changed.dealt = {"Ghost"}
    changed.sitout = set()
    changed.players = changed.players[:-1]
    after = hand_decision_timeline(changed)
    assert before.decisions is not None and after.decisions is not None
    assert before.decisions["PREFLOP", 0] == after.decisions["PREFLOP", 0]
    assert "Ghost" not in after.decisions["PREFLOP", 0].responders


def test_legacy_hand_without_source_seats_is_explicitly_unverified():
    hand = _hand()
    del hand._source_seats
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    assert timeline.participation_provenance == "legacy_unverified"
    assert timeline.decisions["PREFLOP", 0].source_id is None


def test_parser_seats_survive_end_of_hand_cleanup():
    from tests.test_raise_eligibility import _no_responder_hand_text, _parsed_stats

    hand, stats = _parsed_stats(_no_responder_hand_text())
    timeline = hand_decision_timeline(hand)
    assert timeline.participation_provenance == "source_seats"
    assert timeline.decisions is not None
    for (street, index), decision in timeline.decisions.items():
        source = decision.source_id
        assert source is not None
        row = stats.handsactions[source.source_action]
        assert row["actionNo"] == source.source_action
        assert row["street"] == hand.actionStreets.index(street) - 1
        assert row["streetActionNo"] == index + 1
        assert row["player"] == hand.actions[street][index][0]
    changed = deepcopy(hand)
    changed.players = []
    changed.sitout.update(p[1] for p in hand.players)
    assert hand_decision_timeline(changed).decisions == timeline.decisions


def test_sitting_out_actor_in_action_stream_is_not_silently_promoted():
    hand = _hand()
    hand.actions["FLOP"].append(("Ghost", "folds"))
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is None
    assert timeline.unsupported_reason == "unsupported_action_tuple"


def test_call_short_all_in_and_full_raise_are_separate():
    state = PreActionBettingState({"A": D(100), "B": D(16), "C": D(100)}, minimum_raise=D(1))
    state.apply(BettingAction("A", "bet", D(10)))
    short = state.decision("B")
    assert short.can_raise and short.can_short_all_in_raise and not short.can_full_raise
    assert not short.can_call_all_in
    deep = state.decision("C")
    assert deep.can_full_raise and not deep.can_short_all_in_raise
    call = PreActionBettingState({"A": D(100), "B": D(10)}, minimum_raise=D(1))
    call.apply(BettingAction("A", "bet", D(10)))
    assert call.decision("B").can_call_all_in


def test_explicit_reopening_policies_differ_only_after_short_raises():
    def state(policy):
        result = PreActionBettingState(
            {"A": D(100), "B": D(16), "C": D(20), "D": D(100)},
            minimum_raise=D(1),
            reopening_policy=policy,
        )
        result.apply(BettingAction("A", "bet", D(10)))
        result.apply(BettingAction("B", "raise", D(16), total_to=D(16), all_in=True))
        result.apply(BettingAction("C", "raise", D(20), total_to=D(20), all_in=True))
        return result

    cumulative = state("cumulative_full_increment")
    individual = state("individual_full_increment")
    assert cumulative.decision("A").can_raise
    assert not individual.decision("A").can_raise
    assert individual.decision("D").can_raise


def test_cumulative_reopening_is_measured_from_each_players_last_action():
    state = PreActionBettingState(
        {"A": D(100), "B": D(16), "C": D(100), "D": D(20), "E": D(100)},
        minimum_raise=D(1),
        reopening_policy="cumulative_full_increment",
    )
    state.apply(BettingAction("A", "bet", D(10)))
    state.apply(BettingAction("B", "raise", D(16), total_to=D(16), all_in=True))
    state.apply(BettingAction("C", "call", D(16)))
    state.apply(BettingAction("D", "raise", D(20), total_to=D(20), all_in=True))
    assert state.decision("A").can_raise
    assert not state.decision("C").can_raise
    assert state.decision("E").can_raise


def test_native_timeline_keeps_unknown_reopening_local_and_accepts_explicit_policy():
    hand = _hand()
    hand.players = [(1, "A", "100"), (2, "B", "16"), (3, "C", "100"), (4, "D", "20"), (5, "E", "100")]
    hand._source_seats = tuple((*player, False) for player in hand.players)
    hand.actions = {
        "BLINDSANTES": [],
        "PREFLOP": [],
        "FLOP": [
            ("A", "bets", D(10), False),
            ("B", "raises", D(6), D(16), D(10), True),
            ("C", "calls", D(16), False),
            ("D", "raises", D(4), D(20), D(16), True),
            ("E", "calls", D(20), False),
            ("A", "folds"),
            ("C", "folds"),
        ],
    }
    legacy = hand_decision_timeline(hand).decisions
    cumulative = hand_decision_timeline(hand, reopening_policy="cumulative_full_increment").decisions
    individual = hand_decision_timeline(hand, reopening_policy="individual_full_increment").decisions
    assert legacy is not None and cumulative is not None and individual is not None
    assert legacy["FLOP", 0].can_raise is True
    assert legacy["FLOP", 5].reopening_policy == "unverified"
    assert legacy["FLOP", 5].can_raise is None
    assert legacy["FLOP", 5].action_reopened is None
    assert legacy["FLOP", 5].reason == "unknown_reopening_policy"
    assert "cumulative_reopening_policy" in legacy["FLOP", 5].unsupported_rules
    assert legacy["FLOP", 5].permits_raise_to(D(30)) is None
    assert legacy["FLOP", 5].permits_raise_to(D(29)) is False
    assert legacy["FLOP", 6].can_raise is False
    assert cumulative["FLOP", 5].can_raise
    assert not individual["FLOP", 5].can_raise
    assert not cumulative["FLOP", 6].can_raise
