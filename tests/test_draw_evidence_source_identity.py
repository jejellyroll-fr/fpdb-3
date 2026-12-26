"""A normalized source action belongs to one actor and draw round (#1563)."""

import pytest

from fpdb_3_legacy.draw_advantage import classify_heads_up_draw_bet, fold_vs_pat
from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_hero_draw, resolve_opponent_draw
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
)
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.player_situations import DrawObservation
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import _hand_decisions
from tests.test_draw_response_advantage import decision
from tests.test_hh1619_draw_research import SYNTHETIC_HAND, _profile


def _context(hero_count, opponent_count, *, collision, facing="bets", prior=()):
    context = decision(
        hero_draw=hero_count,
        bettor_draw=opponent_count,
        round_no=2,
        bettor_round=2,
        action_no=20,
        facing=facing,
        to_call=1 if facing else 0,
        prior=prior,
    )
    context.hand_id = 81
    context.can_check = context.can_bet = True
    context.draw_observations_authoritative = True
    context.draw_observations = (
        DrawObservation("Hero", 2, hero_count, hero_count == 0, 11, hero_count),
        DrawObservation("Villain", 2, opponent_count, opponent_count == 0, 11 if collision else 12, opponent_count),
    )
    return context


@pytest.mark.parametrize("reverse", [False, True])
def test_one_source_action_cannot_supply_two_actors(reverse):
    context = _context(0, 2, collision=True, facing=None)
    if reverse:
        context.draw_observations = tuple(reversed(context.draw_observations))
    assert resolve_hero_draw(context).state != EvidenceState.KNOWN
    assert resolve_opponent_draw(context, "Villain").state != EvidenceState.KNOWN
    assert not classify_heads_up_draw_bet(context, "bets").eligible


@pytest.mark.parametrize("reverse", [False, True])
def test_one_source_action_cannot_supply_two_rounds(reverse):
    context = _context(0, 2, collision=False)
    extra = DrawObservation("Hero", 1, 0, True, 11, 0)
    context.draw_observations = (*context.draw_observations, extra)
    if reverse:
        context.draw_observations = tuple(reversed(context.draw_observations))
    assert resolve_hero_draw(context).state != EvidenceState.KNOWN


def test_response_consumers_reject_shared_source_action():
    fold = _context(2, 0, collision=True)
    raise_pat = _context(0, 2, collision=True)
    check_raise = _context(
        3,
        2,
        collision=True,
        prior=(DrawBettingAction(1, "Hero", "checks"), DrawBettingAction(2, "Villain", "bets")),
    )
    assert not fold_vs_pat(fold, "folds").eligible
    assert not classify_raise_pat_vs_draw(raise_pat, "raises").eligible
    assert not classify_check_raise_draw_disadvantage(check_raise, "raises").eligible


def test_distinct_source_actions_remain_eligible():
    opening = _context(0, 2, collision=False, facing=None)
    fold = _context(2, 0, collision=False)
    raise_pat = _context(0, 2, collision=False)
    check_raise = _context(
        3,
        2,
        collision=False,
        prior=(DrawBettingAction(1, "Hero", "checks"), DrawBettingAction(2, "Villain", "bets")),
    )
    assert classify_heads_up_draw_bet(opening, "bets").eligible
    assert fold_vs_pat(fold, "folds").eligible
    assert classify_raise_pat_vs_draw(raise_pat, "raises").eligible
    assert classify_check_raise_draw_disadvantage(check_raise, "raises").eligible


def test_identical_source_copies_are_idempotent_but_conflicts_are_not():
    context = _context(0, 2, collision=False)
    hero, opponent = context.draw_observations
    context.draw_observations = (hero, hero, opponent, opponent)
    assert resolve_hero_draw(context).state == EvidenceState.KNOWN
    assert resolve_opponent_draw(context, "Villain").count == 2
    conflict = DrawObservation("Hero", 2, 1, False, 11, 1)
    context.draw_observations = (hero, conflict, opponent)
    assert resolve_hero_draw(context).state == EvidenceState.AMBIGUOUS
    boolean_count = DrawObservation("Hero", 2, False, True, 11, 0)
    context.draw_observations = (hero, boolean_count, opponent)
    assert resolve_hero_draw(context).state == EvidenceState.AMBIGUOUS


def _draw_facts(hand, database_id=None):
    decisions, _available, _invalid = _hand_decisions(hand, _profile(hand), database_id)
    return {
        (context.player_id, context.street, context.action_no, action): (
            context.draw_number,
            resolve_hero_draw(context).state,
            resolve_hero_draw(context).count,
            resolve_hero_draw(context).source_action_no,
            tuple(
                (
                    opponent,
                    resolve_opponent_draw(context, opponent).state,
                    resolve_opponent_draw(context, opponent).count,
                    resolve_opponent_draw(context, opponent).source_action_no,
                )
                for opponent in context.active_opponents
            ),
        )
        for context, action in decisions
    }


def test_synthetic_draw_sources_survive_database_reload(importer, fresh_db, legacy_config, tmp_path):
    path = tmp_path / "synthetic.txt"
    path.write_text(SYNTHETIC_HAND, encoding="utf-8")
    direct = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    database_id = cursor.fetchone()[0]
    reloaded = hand_factory(database_id, legacy_config, fresh_db)
    expected = _draw_facts(direct)
    assert expected
    assert _draw_facts(reloaded, database_id) == expected
