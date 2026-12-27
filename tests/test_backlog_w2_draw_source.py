"""Synthetic source-integrity controls for the #1563 backlog closure."""

from dataclasses import replace
from itertools import permutations

import pytest

from fpdb_3_legacy.draw_advantage import classify_heads_up_draw_bet, fold_vs_pat
from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_hero_draw, resolve_opponent_draw
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
)
from tests.test_draw_evidence_source_identity import _context


@pytest.mark.parametrize("kind", ["count", "actor", "round", "pat", "boolean"])
def test_conflicting_source_never_becomes_known_in_either_order(kind):
    ctx = _context(0, 2, collision=False)
    original, opponent = ctx.draw_observations
    changes = {
        "count": {"cards_drawn": 2, "reported_num_discarded": 2, "explicit_pat": False},
        "actor": {"player_id": "Other"},
        "round": {"draw_number": 1},
        "pat": {"explicit_pat": False},
        "boolean": {"cards_drawn": False},
    }
    conflict = replace(original, **changes[kind])
    for ordered in permutations((original, conflict, opponent)):
        ctx.draw_observations = ordered
        result = resolve_hero_draw(ctx)
        assert result.state == EvidenceState.AMBIGUOUS
        assert result.count is None


def test_m03_like_observation_and_corrected_copy_remain_distinct():
    # Synthetic XML zero without a stand-pat event is not evidence of PAT.
    ctx = _context(0, 2, collision=False, facing=None)
    original, opponent = ctx.draw_observations
    anomaly = replace(original, explicit_pat=False, cards_drawn=0, reported_num_discarded=0)
    corrected = replace(anomaly, explicit_pat=True)
    assert corrected != anomaly
    ctx.draw_observations = (anomaly, opponent)
    assert resolve_hero_draw(ctx).state == EvidenceState.INVALID
    assert not classify_heads_up_draw_bet(ctx, "bets").eligible
    ctx.draw_observations = (corrected, opponent)
    assert resolve_hero_draw(ctx).count == 0
    assert classify_heads_up_draw_bet(ctx, "bets").eligible
    assert anomaly.explicit_pat is False
    assert corrected.explicit_pat is True
    assert original == _context(0, 2, collision=False, facing=None).draw_observations[0]


def test_missing_exchange_does_not_become_pat_for_any_consumer():
    for hero_count, opponent_count, facing, prior, classifier, action in (
        (0, 2, None, (), classify_heads_up_draw_bet, "bets"),
        (2, 0, "bets", (), fold_vs_pat, "folds"),
        (0, 2, "bets", (), classify_raise_pat_vs_draw, "raises"),
        (
            3,
            2,
            "bets",
            (DrawBettingAction(1, "Hero", "checks"), DrawBettingAction(2, "Villain", "bets")),
            classify_check_raise_draw_disadvantage,
            "raises",
        ),
    ):
        ctx = _context(hero_count, opponent_count, collision=False, facing=facing, prior=prior)
        hero, opponent = ctx.draw_observations
        if hero_count == 0:
            hero = replace(hero, cards_drawn=None, explicit_pat=False, reported_num_discarded=None)
        else:
            opponent = replace(opponent, cards_drawn=None, explicit_pat=False, reported_num_discarded=None)
        ctx.draw_observations = (hero, opponent)
        assert not classifier(ctx, action).eligible
        result = resolve_hero_draw(ctx) if hero_count == 0 else resolve_opponent_draw(ctx, "Villain")
        assert result.count is None
