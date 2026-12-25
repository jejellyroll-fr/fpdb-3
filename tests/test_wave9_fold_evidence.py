"""Fold vs Pat must not choose an arbitrary observation from a conflicting history."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import estimate_draw_rate, fold_vs_pat, summarize_heads_up_draw_decisions
from fpdb_3_legacy.player_situations import DrawObservation


def _context(*, rounds=(("B", 2),), counts=(("B", 0),), **overrides):
    values = dict(
        variant="27_td",
        draw_number=2,
        action_no=10,
        cards_drawn=1,
        active_opponents=("B",),
        facing_player="B",
        facing_action="bets",
        to_call=1,
        opponent_cards_drawn=counts,
        opponent_draw_rounds=rounds,
        can_fold=None,
        can_call=None,
        can_raise=None,
    )
    return SimpleNamespace(**(values | overrides))


@pytest.mark.parametrize(
    "rounds", [(("B", 1), ("B", 2)), (("B", 2), ("B", 1)), (("B", 2), ("B", 2)), (), (("B", 1),), (("B", 3),)]
)
@pytest.mark.parametrize("action", ["folds", "calls", "raises"])
def test_round_evidence_must_be_unique_and_match(rounds, action):
    ctx = _context(rounds=rounds)
    result = fold_vs_pat(ctx, action)
    assert not result.eligible
    counts = summarize_heads_up_draw_decisions([(ctx, action)])["27_td"]["fold_vs_pat"]
    assert counts == {"numerator": 0, "denominator": 0, "unknown": 1, "unsupported": 0}


@pytest.mark.parametrize(
    "counts",
    [
        (("B", 0), ("B", 1)),
        (("B", 1), ("B", 0)),
        (("B", 0), ("B", 0)),
        (("B", None),),
        (("B", False),),
        (("B", -1),),
        (("B", 6),),
        (("C", 0),),
    ],
)
def test_bettor_count_must_be_unique_explicit_and_valid(counts):
    ctx = _context(counts=counts)
    assert not fold_vs_pat(ctx, "folds").eligible


def test_unrelated_observations_do_not_change_bettor_evidence():
    for rounds in ((("B", 2), ("C", 1)), (("C", 1), ("B", 2))):
        for counts in ((("B", 0), ("C", 3)), (("C", 3), ("B", 0))):
            assert fold_vs_pat(_context(rounds=rounds, counts=counts), "folds").eligible


def test_source_events_separate_legitimate_rounds_from_ambiguous_evidence():
    earlier = DrawObservation("B", 1, 2, False, 3, 2)
    current = DrawObservation("B", 2, 0, True, 8, 0)
    duplicate = DrawObservation("B", 2, 1, False, 9, 1)
    for observations in ((earlier, current), (current, earlier)):
        assert fold_vs_pat(_context(draw_observations=observations), "folds").eligible
    for observations in ((earlier, current, duplicate), (duplicate, current, earlier)):
        assert not fold_vs_pat(_context(draw_observations=observations), "folds").eligible


@pytest.mark.parametrize(
    "observation",
    [
        DrawObservation("B", 2, 0, False, 8, 0),  # A zero discard is not an explicit PAT.
        DrawObservation("B", 2, 0, True, 8, 1),  # Conflicting PAT and discard count.
        DrawObservation("B", 2, 0, True, 8, False),
        DrawObservation("B", 2, 0, True, 11, 0),  # The event occurs after this decision.
    ],
)
def test_source_events_cannot_fabricate_pat(observation):
    assert not fold_vs_pat(_context(counts=(), rounds=(), draw_observations=(observation,)), "folds").eligible


@pytest.mark.parametrize("variant", ["27_td", "a5_3draw"])
def test_observed_responses_keep_unknown_raise_rights_in_denominator(variant):
    decisions = [
        (_context(variant=variant), action)
        for action, count in (("folds", 40), ("calls", 40), ("raises", 20))
        for _ in range(count)
    ]
    counts = summarize_heads_up_draw_decisions(decisions)[variant]["fold_vs_pat"]
    assert counts == {
        "numerator": 40,
        "denominator": 100,
        "unknown": 0,
        "unsupported": 0,
    }
    assert estimate_draw_rate(counts).rate == 0.4
    assert not fold_vs_pat(_context(can_raise=False), "raises").eligible


def test_unsupported_variant_is_not_missing_bettor_evidence():
    context = _context(variant="unlisted_draw")
    counts = summarize_heads_up_draw_decisions([(context, "folds")])["unlisted_draw"]["fold_vs_pat"]
    assert counts == {"numerator": 0, "denominator": 0, "unknown": 0, "unsupported": 1}


@pytest.mark.parametrize(
    ("observation", "reason"),
    [
        (DrawObservation("B", 2, 0, False, 8, 0), "bettor_draw_invalid"),
        (DrawObservation("B", 2, None, False, 8, None), "bettor_draw_missing"),
    ],
)
def test_exclusion_keeps_specific_draw_evidence_reason(observation, reason):
    ctx = _context(draw_observations=(observation,))
    assert fold_vs_pat(ctx, "folds").reason == reason
    counts = summarize_heads_up_draw_decisions([(ctx, "folds")])["27_td"]["fold_vs_pat"]
    assert counts == {"numerator": 0, "denominator": 0, "unknown": 1, "unsupported": 0}


def test_explicit_unknown_projection_keeps_legacy_reason():
    context = _context(counts=(("B", None),))
    result = fold_vs_pat(context, "folds")
    assert not result.eligible
    assert result.reason == "bettor_draw_unknown"


@pytest.mark.parametrize("player", ["B", "C"])
@pytest.mark.parametrize("round_no", [2, 3, None])
def test_future_observation_cannot_disable_projection_fallback(player, round_no):
    future = DrawObservation(player, round_no, 2, False, 20, 2)
    baseline = _context()
    changed = _context(draw_observations=(future,))
    assert fold_vs_pat(changed, "folds") == fold_vs_pat(baseline, "folds")
    assert summarize_heads_up_draw_decisions([(changed, "folds")]) == summarize_heads_up_draw_decisions(
        [(baseline, "folds")]
    )


def test_other_players_past_source_cannot_disable_projection_fallback():
    other = DrawObservation("C", 2, 2, False, 5, 2)
    assert fold_vs_pat(_context(draw_observations=(other,)), "folds").eligible
