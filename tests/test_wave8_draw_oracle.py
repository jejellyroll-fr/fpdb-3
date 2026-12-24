"""Independent decision counts and invariants for the Wave 8 Draw contract.

Expected cells and counts below are hand enumerated. The classifiers are used
only for the observed results, never to calculate expectations.
"""

from __future__ import annotations

from itertools import permutations
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import (
    classify_heads_up_draw_bet,
    fold_vs_pat,
    summarize_heads_up_draw_decisions,
)
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
    summarize_draw_raise_responses,
)


def _decision(own=1, other=2, **changes):
    fields = dict(
        player_id="Hero",
        variant="27_td",
        draw_number=1,
        cards_drawn=own,
        opponent_cards_drawn=(("B", other),),
        opponent_draw_rounds=(("B", 1),),
        active_opponents=("B",),
        opponents_able_to_respond=("B",),
        can_check=True,
        can_bet=True,
        can_raise=True,
        can_call=True,
        can_fold=True,
        to_call=0,
        facing_action=None,
        facing_player=None,
        rule_version="fixture-v1",
        action_no=4,
        prior_actions=(),
    )
    fields.update(changes)
    return SimpleNamespace(**fields)


def _response(own, other, **changes):
    fields = dict(to_call=1, facing_action="bets", facing_player="B")
    fields.update(changes)
    return _decision(own, other, **fields)


@pytest.mark.parametrize(
    ("metric", "own", "other", "action", "expected"),
    [
        ("bet_draw_advantage", 1, 2, "bets", (1, 1)),
        ("bet_draw_advantage", 3, 4, "checks", (0, 1)),
        ("bet_draw_disadvantage", 2, 1, "bets", (1, 1)),
        ("bet_draw_disadvantage", 1, 0, "checks", (0, 1)),
        ("bet_equal_draw", 0, 0, "bets", (1, 1)),
        ("bet_equal_draw", 2, 2, "checks", (0, 1)),
        ("bet_pat_vs_draw", 0, 1, "bets", (1, 1)),
        ("bet_pat_vs_draw", 0, 4, "checks", (0, 1)),
    ],
)
def test_opening_metrics_against_hand_counted_rows(metric, own, other, action, expected):
    counts = summarize_heads_up_draw_decisions([(_decision(own, other), action)])["27_td"][metric]
    assert counts == {
        "numerator": expected[0],
        "denominator": expected[1],
        "unknown": 0,
        "unsupported": 0,
    }


@pytest.mark.parametrize(
    ("metric", "own", "other", "action", "expected"),
    [
        ("fold_vs_pat", 2, 0, "folds", (1, 1)),
        ("fold_vs_pat", 2, 0, "calls", (0, 1)),
        ("fold_vs_pat", 2, 0, "raises", (0, 1)),
        ("raise_pat_vs_draw", 0, 2, "raises", (1, 1)),
        ("raise_pat_vs_draw", 0, 2, "calls", (0, 1)),
        ("check_raise_draw_disadvantage", 3, 2, "raises", (1, 1)),
        ("check_raise_draw_disadvantage", 3, 2, "calls", (0, 1)),
    ],
)
def test_response_metrics_against_hand_counted_rows(metric, own, other, action, expected):
    prefix = (DrawBettingAction(1, "Hero", "checks"), DrawBettingAction(2, "B", "bets"))
    context = _response(own, other, prior_actions=prefix)
    if metric == "fold_vs_pat":
        counts = summarize_heads_up_draw_decisions([(context, action)])["27_td"][metric]
    else:
        counts = summarize_draw_raise_responses([(context, action)])["27_td"]["fixture-v1"][metric]
    assert counts == {
        "numerator": expected[0],
        "denominator": expected[1],
        "unknown": 0,
        "unsupported": 0,
    }


@pytest.mark.parametrize("own,other,cell", [(0, 1, "advantage"), (1, 2, "advantage"),
                                              (2, 1, "disadvantage"), (3, 4, "advantage"),
                                              (4, 3, "disadvantage"), (1, 1, "equal")])
def test_inactive_evidence_order_cannot_change_active_comparison(own, other, cell):
    for observations in permutations((("B", other), ("C", 0), ("D", 5))):
        context = _decision(own, other, opponent_cards_drawn=observations,
                            opponent_draw_rounds=(("C", 1), ("B", 1), ("D", 1)))
        result = classify_heads_up_draw_bet(context, "bets")
        assert (result.eligible, result.cell) == (True, cell)


@pytest.mark.parametrize("extra", [0, 2, None])
def test_duplicate_active_evidence_never_adds_a_denominator(extra):
    context = _decision(1, 2, opponent_cards_drawn=(("B", 2), ("B", extra)))
    counts = summarize_heads_up_draw_decisions([(context, "bets")])["27_td"]
    for name in ("bet_draw_advantage", "bet_draw_disadvantage", "bet_equal_draw", "bet_pat_vs_draw"):
        assert counts[name] == {"numerator": 0, "denominator": 0, "unknown": 1, "unsupported": 0}


def test_unknown_raise_rights_preserve_observed_fold_population_only():
    context = _response(1, 0, can_raise=None)
    decisions = [(context, action) for action in ("folds", "calls", "raises")]
    counts = summarize_heads_up_draw_decisions(decisions)["27_td"]["fold_vs_pat"]
    assert counts == {"numerator": 1, "denominator": 3, "unknown": 0, "unsupported": 0}
    assert fold_vs_pat(_response(1, 0, can_raise=False), "raises").eligible is False
    raise_result = classify_raise_pat_vs_draw(_response(0, 2, can_raise=None), "raises")
    assert (raise_result.eligible, raise_result.reason) == (False, "unknown_raise_eligibility")


def test_disjoint_variant_populations_reconcile_without_pooling():
    first = [(_decision(1, 2), "bets"), (_decision(2, 1), "checks")]
    second = [(_decision(0, 2, variant="a5_td"), "checks"),
              (_decision(2, 2, variant="a5_td"), "bets")]
    left = summarize_heads_up_draw_decisions(first)
    right = summarize_heads_up_draw_decisions(second)
    combined = summarize_heads_up_draw_decisions(first + second)
    assert set(combined) == {"27_td", "a5_td"}
    assert combined["27_td"] == left["27_td"]
    assert combined["a5_td"] == right["a5_td"]
    assert sum(group["bet_draw_advantage"]["denominator"] for group in combined.values()) == 2


def test_rule_change_only_changes_legality_dependent_responses():
    known = _response(0, 2, can_raise=True)
    unknown = _response(0, 2, can_raise=None, rule_version="fixture-v2")
    assert classify_raise_pat_vs_draw(known, "raises").eligible is True
    assert classify_raise_pat_vs_draw(unknown, "raises").reason == "unknown_raise_eligibility"
    for right in (True, None):
        assert fold_vs_pat(_response(1, 0, can_raise=right), "raises").eligible is True


def test_check_raise_requires_one_opening_bet_and_no_intervening_raise():
    check = DrawBettingAction(1, "Hero", "checks")
    bet = DrawBettingAction(2, "B", "bets")
    call = DrawBettingAction(3, "C", "calls")
    raise_action = DrawBettingAction(3, "C", "raises")
    valid = _response(3, 2, prior_actions=(check, bet, call))
    invalid = _response(3, 2, prior_actions=(check, bet, raise_action))
    assert classify_check_raise_draw_disadvantage(valid, "raises").eligible is True
    assert classify_check_raise_draw_disadvantage(invalid, "raises").eligible is False


def test_native_draw_context_does_not_read_later_actions():
    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.player_situations import decision_contexts
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    fixture = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    config = Configuration.Config(file="HUD_config.xml")
    (hand,) = PokerStars(config=config, in_path=str(fixture), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    players = hand.stats.getHandsPlayers()
    actions = dict(hand.stats.getHandsActions())
    before = decision_contexts(hand, players, actions)
    # The fixture contains an opening choice at action 7. Change a later row
    # and compare the earlier context, including its draw observations.
    later_key = next(key for key, row in actions.items() if int(row["actionNo"]) > 7)
    actions[later_key] = {**actions[later_key], "actionType": "stands pat", "numDiscarded": 0}
    after = decision_contexts(hand, players, actions)
    earlier_before = [context for context in before if context.action_no <= 7]
    earlier_after = [context for context in after if context.action_no <= 7]
    assert earlier_before
    assert earlier_after == earlier_before
