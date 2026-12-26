"""Contracts for the opt-in Fold-after-open projection."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.player_situations import decision_contexts, enumerate_situations
from fpdb_3_legacy.raise_eligibility import BettingAction, PreActionBettingState
from fpdb_3_legacy.statistical_decisions import fold_to_3bet_after_open


def fixture_decisions():
    hand = SimpleNamespace(
        handid=77,
        sitename="fixture",
        gametype={"category": "holdem", "limitType": "nl", "bb": 2},
        maxseats=3,
        hero="A",
        board={},
        actionStreets=["BLINDSANTES", "PREFLOP"],
    )
    players = {name: {"position": pos} for pos, name in enumerate(("A", "B", "C"))}
    rows = [
        {"actionNo": 1, "street": 0, "player": "A", "actionType": "raises", "raiserCount": 0, "toCall": 2},
        {
            "actionNo": 2,
            "street": 0,
            "player": "B",
            "actionType": "raises",
            "raiserCount": 1,
            "toCall": 6,
            "facingActionType": "raises",
        },
        {
            "actionNo": 3,
            "street": 0,
            "player": "A",
            "actionType": "folds",
            "raiserCount": 2,
            "toCall": 8,
            "facingActionType": "raises",
        },
    ]
    state = PreActionBettingState({"A": 100, "B": 100, "C": 100}, minimum_raise=2)
    legal = {}
    for number, action in enumerate(
        (BettingAction("A", "raises", 6, 6), BettingAction("B", "raises", 14, 14), BettingAction("A", "folds")), start=1
    ):
        legal[(0, number)] = state.decision(action.player)
        state.apply(action)
    situations = enumerate_situations(hand, players, rows)
    contexts = decision_contexts(hand, players, rows, legal)
    return situations, contexts


def test_fold_after_open_reuses_existing_decisions_and_keeps_raise_right_separate():
    situations, contexts = fixture_decisions()
    situation = next(s for s in situations if s.action_no == 3)
    context = next(c for c in contexts if c.action_no == 3)
    assert {"facing_3bet", "opener_vs_3bet"}.issubset(situation.labels)
    projected = fold_to_3bet_after_open(situation, replace(context, can_raise=False))
    assert (projected.event, projected.opportunity, projected.can_raise) == (True, True, False)
    assert projected.exclusion_reason is None
    assert fold_to_3bet_after_open(replace(situation, response="call"), context).event is False


def test_missing_legality_is_unknown_and_other_spots_are_excluded():
    situations, contexts = fixture_decisions()
    situation = next(s for s in situations if s.action_no == 3)
    context = next(c for c in contexts if c.action_no == 3)
    assert fold_to_3bet_after_open(situation, None).opportunity is None
    assert fold_to_3bet_after_open(situation, replace(context, can_fold=None)).event is None
    excluded = fold_to_3bet_after_open(situations[1], contexts[1])
    assert (excluded.event, excluded.opportunity, excluded.exclusion_reason) == (False, False, "OUTSIDE_CONTRACT")
    with pytest.raises(ValueError, match="identities"):
        fold_to_3bet_after_open(situation, contexts[0])


def test_legal_fold_unavailable_and_unknown_response():
    situations, contexts = fixture_decisions()
    situation, context = situations[-1], contexts[-1]
    result = fold_to_3bet_after_open(situation, replace(context, can_fold=False))
    assert (result.event, result.opportunity, result.exclusion_reason) == (None, None, "RESPONSE_UNSUPPORTED")
    nonfold = fold_to_3bet_after_open(replace(situation, response="call"), replace(context, can_fold=False))
    assert (nonfold.event, nonfold.opportunity, nonfold.exclusion_reason) == (False, False, "FOLD_UNAVAILABLE")
    assert fold_to_3bet_after_open(replace(situation, response="unknown"), context).event is None


@pytest.mark.parametrize("game,limit", [("omaha", "pl"), ("holdem", "fl"), ("27_3draw", "nl")])
def test_unsupported_betting_structures_remain_unknown(game, limit):
    situations, contexts = fixture_decisions()
    situation = replace(situations[-1], game=game, limit_type=limit)
    projected = fold_to_3bet_after_open(situation, contexts[-1])
    assert (projected.event, projected.opportunity) == (None, None)
    assert projected.exclusion_reason == "UNSUPPORTED_BETTING_STRUCTURE"


@pytest.mark.parametrize("change", [{"variant": "omaha"}, {"to_call": 999}, {"facing_player": "other"}])
def test_mismatched_factual_context_is_rejected(change):
    situations, contexts = fixture_decisions()
    with pytest.raises(ValueError, match="context"):
        fold_to_3bet_after_open(situations[-1], replace(contexts[-1], **change))


@pytest.mark.parametrize(
    "response,rights",
    [("raise", {"can_raise": False}), ("call", {"can_call": False}), ("bet", {}), ("complete", {})],
)
def test_contradictory_response_remains_unknown(response, rights):
    situations, contexts = fixture_decisions()
    result = fold_to_3bet_after_open(replace(situations[-1], response=response), replace(contexts[-1], **rights))
    assert (result.event, result.opportunity, result.exclusion_reason) == (None, None, "RESPONSE_UNSUPPORTED")
