"""Response rights must use the same draw evidence as openings and matrix.

All rows are synthetic robustness cases. Expectations are hand annotated from
the source events, independently of any classifier or resolver.
"""

from itertools import permutations
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
)
from fpdb_3_legacy.player_situations import DrawObservation


def _context(hero, observations):
    return SimpleNamespace(
        player_id="Hero",
        variant="27_td",
        draw_number=2,
        action_no=12,
        cards_drawn=hero,
        opponent_cards_drawn=(("B", 2),),
        opponent_draw_rounds=(("B", 2),),
        active_opponents=("B",),
        facing_player="B",
        facing_action="bets",
        to_call=1,
        can_raise=True,
        can_call=True,
        can_fold=True,
        rule_version="fixture-v1",
        prior_actions=(DrawBettingAction(9, "Hero", "checks"), DrawBettingAction(10, "B", "bets")),
        draw_observations=observations,
    )


@pytest.mark.parametrize("metric,hero", [(classify_raise_pat_vs_draw, 0), (classify_check_raise_draw_disadvantage, 3)])
def test_response_uses_unique_current_source_events(metric, hero):
    own = DrawObservation("Hero", 2, hero, hero == 0, 5, hero)
    bettor = DrawObservation("B", 2, 2, False, 6, 2)
    earlier = DrawObservation("B", 1, 1, False, 2, 1)
    assert metric(_context(hero, (own, bettor)), "raises").eligible
    for observations in permutations((own, bettor, earlier)):
        assert metric(_context(hero, observations), "raises").eligible
    conflicting = DrawObservation("B", 2, 0, True, 7, 0)
    for observations in permutations((own, bettor, conflicting)):
        result = metric(_context(hero, observations), "raises")
        assert not result.eligible
        assert result.reason.startswith("unknown_")


@pytest.mark.parametrize("metric,hero", [(classify_raise_pat_vs_draw, 0), (classify_check_raise_draw_disadvantage, 3)])
@pytest.mark.parametrize(
    "bettor",
    [
        DrawObservation("B", 1, 2, False, 6, 2),
        DrawObservation("B", 3, 2, False, 6, 2),
        DrawObservation("B", 2, 2, False, 13, 2),
        DrawObservation("B", 2, 0, False, 6, 0),
        DrawObservation("C", 2, 2, False, 6, 2),
    ],
)
def test_unproven_bettor_source_cannot_create_a_raise_opportunity(metric, hero, bettor):
    own = DrawObservation("Hero", 2, hero, hero == 0, 5, hero)
    ctx = _context(hero, (own, bettor))
    # No projected bettor evidence is available in this case.
    ctx.opponent_cards_drawn = ()
    ctx.opponent_draw_rounds = ()
    result = metric(ctx, "raises")
    assert not result.eligible
    assert result.reason.startswith("unknown_")
