"""Synthetic controls for business mutation regression tests."""

from dataclasses import replace

from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_hero_draw
from tests.test_draw_evidence_source_identity import _context


def test_source_must_precede_decision():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, source_action_no=ctx.action_no), opponent)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN


def test_boolean_is_not_a_draw_count():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, cards_drawn=False), opponent)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN


def test_prior_round_cannot_supply_current_draw():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, draw_number=1), opponent)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN


def test_missing_count_does_not_become_pat():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, cards_drawn=None, explicit_pat=False, reported_num_discarded=None), opponent)
    assert resolve_hero_draw(ctx).count is None


def test_actor_must_match_source():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, player_id="Other"),)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN


def test_source_index_must_be_strictly_before_decision():
    from fpdb_3_legacy.draw_evidence import _source_precedes_decision

    assert _source_precedes_decision(19, 20) is True
    assert _source_precedes_decision(20, 20) is False
    assert _source_precedes_decision(21, 20) is False
