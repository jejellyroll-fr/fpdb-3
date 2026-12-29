"""Cross-consumer evidence controls for #1563.

All contexts here are synthetic. Duplicate copies share a source identity
only when explicitly marked authoritative, as required by #1614.
"""

from dataclasses import replace
from itertools import permutations
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.draw_advantage import classify_heads_up_draw_bet, fold_vs_pat, summarize_heads_up_draw_decisions
from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_hero_draw, resolve_opponent_draw
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
)
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.player_situations import DrawObservation, decision_contexts
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import _context_with_source_draw_evidence, _hand_decisions
from tests.test_hh1619_draw_research import SYNTHETIC_HAND, _profile


def context(metric):
    hero, opponent = {"opening": (0, 2), "fold": (2, 0), "raise": (0, 2), "check_raise": (3, 2)}[metric]
    opening = metric == "opening"
    return SimpleNamespace(
        hand_id=81,
        database_hand_id=90001,
        player_id="Hero",
        variant="27_td",
        draw_number=2,
        action_no=20,
        cards_drawn=hero,
        opponent_cards_drawn=(("Villain", opponent),),
        opponent_draw_rounds=(("Villain", 2),),
        active_opponents=("Villain",),
        opponents_able_to_respond=("Villain",),
        draw_observations_authoritative=True,
        draw_observations=(
            DrawObservation("Hero", 2, hero, hero == 0, 11, hero),
            DrawObservation("Villain", 2, opponent, opponent == 0, 12, opponent),
        ),
        facing_action=None if opening else "bets",
        facing_player=None if opening else "Villain",
        to_call=0 if opening else 1,
        can_check=True,
        can_bet=True,
        can_call=True,
        can_fold=True,
        can_raise=True,
        rule_version="synthetic-v1",
        prior_actions=(DrawBettingAction(1, "Hero", "checks"), DrawBettingAction(2, "Villain", "bets")),
    )


def classify(metric, ctx):
    if metric == "opening":
        return classify_heads_up_draw_bet(ctx, "bets")
    if metric == "fold":
        return fold_vs_pat(ctx, "folds")
    if metric == "raise":
        return classify_raise_pat_vs_draw(ctx, "raises")
    return classify_check_raise_draw_disadvantage(ctx, "raises")


@pytest.mark.parametrize("metric", ["opening", "fold", "raise", "check_raise"])
def test_consumers_use_same_actor_round_and_strict_prefix(metric):
    ctx = context(metric)
    assert classify(metric, ctx).eligible
    hero, villain = ctx.draw_observations
    unrelated = DrawObservation("Other", 2, 0, True, 9, 0)
    future = DrawObservation("Villain", 2, 0, True, 20, 0)
    for ordering in permutations((hero, villain, unrelated, future)):
        ctx.draw_observations = ordering
        assert classify(metric, ctx).eligible
        assert resolve_hero_draw(ctx).source_action_no == 11
        assert resolve_opponent_draw(ctx, "Villain").source_action_no == 12

    # An unproved second event for the same actor/round is ambiguous, even
    # when it repeats the count. Test both orders and conflicting counts.
    for count in (villain.cards_drawn, 1):
        extra = replace(
            villain, source_action_no=13, cards_drawn=count, explicit_pat=False, reported_num_discarded=count
        )
        for ordering in permutations((hero, villain, extra)):
            ctx.draw_observations = ordering
            evidence = resolve_opponent_draw(ctx, "Villain")
            assert (evidence.state, evidence.reason) == (EvidenceState.AMBIGUOUS, "draw_ambiguous")
            assert not classify(metric, ctx).eligible

    # A missing matching event cannot be supplied by another actor or round.
    for bad in (replace(villain, player_id="Other"), replace(villain, draw_number=1)):
        for ordering in permutations((hero, bad)):
            ctx.draw_observations = ordering
            assert resolve_opponent_draw(ctx, "Villain").count is None
            assert not classify(metric, ctx).eligible


@pytest.mark.parametrize("metric", ["opening", "fold", "raise", "check_raise"])
@pytest.mark.parametrize(
    "bad_count,explicit,reported",
    [
        (0, False, 0),
        (0, True, 2),
        (True, False, True),
        (False, True, 0),
        (6, False, 6),
    ],
)
def test_bad_count_and_pat_provenance_never_enter_consumers(metric, bad_count, explicit, reported):
    ctx = context(metric)
    hero, villain = ctx.draw_observations
    bad = replace(villain, cards_drawn=bad_count, explicit_pat=explicit, reported_num_discarded=reported)
    for ordering in permutations((hero, bad)):
        ctx.draw_observations = ordering
        assert resolve_opponent_draw(ctx, "Villain").state != EvidenceState.KNOWN
        assert not classify(metric, ctx).eligible


def test_identical_source_copies_and_conflicting_copies_are_order_independent():
    ctx = context("raise")
    hero, villain = ctx.draw_observations
    for ordering in set(permutations((hero, hero, villain, villain))):
        ctx.draw_observations = ordering
        assert classify("raise", ctx).eligible
    conflict = replace(hero, cards_drawn=1, explicit_pat=False, reported_num_discarded=1)
    for ordering in permutations((hero, conflict, villain)):
        ctx.draw_observations = ordering
        assert resolve_hero_draw(ctx).state == EvidenceState.AMBIGUOUS
        assert not classify("raise", ctx).eligible


def test_fold_response_uses_only_bettor_evidence_and_respects_rights():
    ctx = context("fold")
    hero, villain = ctx.draw_observations
    # Folding to a known PAT does not require the hero's own draw count.
    ctx.draw_observations = (replace(hero, cards_drawn=0, explicit_pat=False, reported_num_discarded=0), villain)
    assert resolve_hero_draw(ctx).state == EvidenceState.INVALID
    assert fold_vs_pat(ctx, "folds").eligible
    ctx.can_raise = None
    assert fold_vs_pat(ctx, "raises").eligible
    ctx.can_raise = False
    assert not fold_vs_pat(ctx, "raises").eligible
    counts = summarize_heads_up_draw_decisions([(ctx, "folds"), (ctx, "calls"), (ctx, "raises")])
    assert counts["27_td"]["fold_vs_pat"] == {"numerator": 1, "denominator": 2, "unknown": 1, "unsupported": 0}


def test_badugi_limit_and_projection_disagreement():
    ctx = context("opening")
    ctx.variant = "badugi"
    hero, villain = ctx.draw_observations
    ctx.draw_observations = (hero, replace(villain, cards_drawn=5, reported_num_discarded=5))
    ctx.opponent_cards_drawn = (("Villain", 5),)
    assert resolve_opponent_draw(ctx, "Villain").state == EvidenceState.INVALID
    assert not classify("opening", ctx).eligible
    ctx.draw_observations = (hero, villain)
    ctx.opponent_cards_drawn = (("Villain", 3),)
    assert resolve_opponent_draw(ctx, "Villain").count is None
    assert not classify("opening", ctx).eligible


def test_drawmaha_preserves_five_card_draw_evidence():
    ctx = context("opening")
    ctx.variant = "drawmaha"
    hero, villain = ctx.draw_observations
    ctx.draw_observations = (hero, replace(villain, cards_drawn=5, reported_num_discarded=5))
    ctx.opponent_cards_drawn = (("Villain", 5),)
    assert resolve_hero_draw(ctx).count == 0
    assert resolve_opponent_draw(ctx, "Villain").count == 5


@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_native_format_rows_survive_reload_and_rebuild(
    importer,
    fresh_db,
    legacy_config,
    tmp_path,
    reverse,
):
    # Synthetic conflict: two different source actions claim Player2's
    # first draw, one PAT and one discard. Player3 has no draw observation.
    records = ["Player2: stands pat", "Player2: discards 1 card"]
    if reverse:
        records.reverse()
    text = SYNTHETIC_HAND.replace(
        "Player2: stands pat\nPlayer3: discards 1 card",
        "\n".join(records),
        1,
    )
    path = tmp_path / "conflicting-draw.txt"
    path.write_text(text, encoding="utf-8")
    direct = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    db_id = cursor.fetchone()[0]

    def ledger(hand, database_id=None):
        decisions, _available, _invalid = _hand_decisions(hand, _profile(hand), database_id)
        rows = {}
        for ctx, action in decisions:
            if ctx.street != 1:
                continue
            own = resolve_hero_draw(ctx)
            other = resolve_opponent_draw(ctx, "Player2")
            missing = resolve_opponent_draw(ctx, "Player3")
            rows[(ctx.player_id, ctx.action_no, action)] = (
                own.state,
                own.count,
                other.state,
                other.count,
                missing.state,
                missing.count,
            )
        return rows

    expected = ledger(direct)
    assert expected
    p2 = [row for (player, _number, _action), row in expected.items() if player == "Player2"]
    assert p2 and all(row[0] == EvidenceState.AMBIGUOUS and row[1] is None for row in p2)
    p1 = [row for (player, _number, _action), row in expected.items() if player == "Player1"]
    assert p1 and all(row[2] == EvidenceState.AMBIGUOUS and row[3] is None for row in p1)
    assert ledger(hand_factory(db_id, legacy_config, fresh_db), db_id) == expected
    result = AnalyticsRebuilder(fresh_db, None).run(["action_events"])
    assert result.rebuilt == 1 and result.failed == 0
    assert ledger(hand_factory(db_id, legacy_config, fresh_db), db_id) == expected


@pytest.mark.parametrize("bad_source", [0, -1, True, None])
@pytest.mark.parametrize("metric", ["opening", "fold", "raise", "check_raise"])
def test_nonpositive_or_untyped_source_cannot_enter_any_consumer(metric, bad_source):
    ctx = context(metric)
    hero, villain = ctx.draw_observations
    ctx.draw_observations = (hero, replace(villain, source_action_no=bad_source))
    assert resolve_opponent_draw(ctx, "Villain").state != EvidenceState.KNOWN
    assert not classify(metric, ctx).eligible


@pytest.mark.parametrize("explicit", [0, 1, "true", None])
def test_pat_requires_boolean_provenance(explicit):
    ctx = context("fold")
    hero, villain = ctx.draw_observations
    ctx.draw_observations = (hero, replace(villain, explicit_pat=explicit))
    assert resolve_opponent_draw(ctx, "Villain").state == EvidenceState.INVALID
    assert not fold_vs_pat(ctx, "folds").eligible


@pytest.mark.parametrize("metric", ["opening", "fold", "raise", "check_raise"])
def test_authoritative_missing_source_cannot_use_projected_pat(metric):
    ctx = context(metric)
    ctx.draw_observations = ()
    assert resolve_hero_draw(ctx).state == EvidenceState.MISSING
    assert resolve_opponent_draw(ctx, "Villain").state == EvidenceState.MISSING
    assert not classify(metric, ctx).eligible


def test_research_projection_ignores_future_and_rejects_malformed_sources(tmp_path, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(SYNTHETIC_HAND, encoding="utf-8")
    synthetic_hand = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]
    decisions, _available, _invalid = _hand_decisions(synthetic_hand, _profile(synthetic_hand))
    ctx = next(d.context for d, _action in decisions if d.context.street == 1 and d.context.player_id == "Player1")
    own = next(o for o in ctx.draw_observations if o.player_id == "Player1")
    pat = next(o for o in ctx.draw_observations if o.player_id == "Player2")
    missing = _context_with_source_draw_evidence(replace(ctx, draw_observations=()))
    assert missing.cards_drawn is None
    assert all(count is None for _player, count in missing.opponent_cards_drawn)
    assert resolve_hero_draw(missing).state == EvidenceState.MISSING
    future = replace(own, source_action_no=ctx.action_no + 1, cards_drawn=3, reported_num_discarded=3)
    for ordering in permutations((own, pat, future)):
        prepared = _context_with_source_draw_evidence(replace(ctx, draw_observations=ordering))
        assert prepared.cards_drawn == 2
        assert resolve_hero_draw(prepared).source_action_no == own.source_action_no
        assert resolve_opponent_draw(prepared, "Player2").count == 0
    for invalid in (
        replace(own, source_action_no=0),
        replace(own, explicit_pat=1),
        replace(own, explicit_pat="false"),
    ):
        prepared = _context_with_source_draw_evidence(replace(ctx, draw_observations=(invalid, pat)))
        assert prepared.cards_drawn is None
        assert resolve_hero_draw(prepared).state != EvidenceState.KNOWN


@pytest.mark.parametrize("missing", ["draw", "decision"])
def test_positional_fallback_cannot_prove_source_or_boundary(tmp_path, legacy_config, missing):
    path = tmp_path / "synthetic.txt"
    path.write_text(SYNTHETIC_HAND, encoding="utf-8")
    hand = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]
    hand.totalPot()
    hand.stats.getStats(hand)
    actions = {key: dict(row) for key, row in hand.stats.getHandsActions().items()}
    target = next(
        row
        for row in actions.values()
        if row["player"] == "Player2"
        and row["street"] == 1
        and row["actionType"] == ("stands pat" if missing == "draw" else "checks")
    )
    del target["actionNo"]
    contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), actions)
    ctx = next(c for c in contexts if c.player_id == "Player2" and c.street == 1)
    assert ctx.draw_observations_authoritative
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN
    if missing == "decision":
        assert not ctx.draw_observations
    else:
        assert any(o.player_id == "Player2" and o.source_action_no is None for o in ctx.draw_observations)
