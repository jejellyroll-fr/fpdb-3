"""Draw evidence is tied to a player, round and source event."""

from itertools import permutations
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_hero_draw, resolve_opponent_draw


def event(player, round_no, count, source, *, pat=False, reported=None):
    return SimpleNamespace(
        player_id=player,
        draw_number=round_no,
        cards_drawn=count,
        explicit_pat=pat,
        source_action_no=source,
        reported_num_discarded=reported,
    )


def context(*, events=(), counts=(("B", 2),), rounds=(("B", 2),), own=1, **overrides):
    fields = dict(
        hand_id=81,
        player_id="Hero",
        variant="27_td",
        draw_number=2,
        action_no=20,
        active_opponents=("B",),
        cards_drawn=own,
        opponent_cards_drawn=counts,
        opponent_draw_rounds=rounds,
        draw_observations=events,
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_source_events_are_selected_by_player_and_round_in_any_order():
    events = (event("B", 1, 4, 4), event("B", 2, 2, 8), event("C", 2, 0, 9, pat=True))
    for ordering in permutations(events):
        result = resolve_opponent_draw(context(events=ordering), "B")
        assert (result.state, result.count, result.source_action_no) == (EvidenceState.KNOWN, 2, 8)


def test_source_keeps_database_and_site_hand_identifiers_separate():
    result = resolve_opponent_draw(context(events=(event("B", 2, 2, 8),), database_hand_id=90001), "B")
    assert result.source.site_hand_id == 81
    assert result.source.database_hand_id == 90001
    assert result.source.variant == "27_td"
    assert result.source.action_no == 8


@pytest.mark.parametrize("counts", [(1, 2), (2, 1), (2, 2)])
def test_distinct_events_for_same_player_and_round_are_ambiguous(counts):
    events = tuple(event("B", 2, count, index + 10) for index, count in enumerate(counts))
    for ordering in permutations(events):
        result = resolve_opponent_draw(context(events=ordering), "B")
        assert result.state == EvidenceState.AMBIGUOUS
        assert result.count is None


def test_repeated_same_source_is_still_rejected_until_identity_is_reconciled():
    row = event("B", 2, 2, 8)
    assert resolve_opponent_draw(context(events=(row, row)), "B").state == EvidenceState.AMBIGUOUS


@pytest.mark.parametrize("rounds", [(("B", 1), ("B", 2)), (("B", 2), ("B", 1)), (("B", 2), ("B", 2))])
def test_unproven_duplicate_round_projection_is_ambiguous(rounds):
    result = resolve_opponent_draw(context(rounds=rounds), "B")
    assert result.state == EvidenceState.AMBIGUOUS
    assert result.count is None


@pytest.mark.parametrize("count", [True, False, -1, 6, 1.5, "2"])
def test_invalid_counts_never_become_known(count):
    assert resolve_opponent_draw(context(counts=(("B", count),)), "B").count is None


def test_zero_discard_is_not_explicit_pat():
    discard = event("B", 2, 0, 8, reported=0)
    pat = event("B", 2, 0, 8, pat=True, reported=0)
    assert resolve_opponent_draw(context(events=(discard,), counts=(("B", None),)), "B").count is None
    assert resolve_opponent_draw(context(events=(pat,), counts=(("B", 0),)), "B").count == 0


@pytest.mark.parametrize("reported", [False, True, 1, -1, "0"])
def test_pat_with_invalid_reported_discard_count_is_not_known(reported):
    pat = event("B", 2, 0, 8, pat=True, reported=reported)
    result = resolve_opponent_draw(context(events=(pat,), counts=(("B", 0),)), "B")
    assert result.state == EvidenceState.INVALID


@pytest.mark.parametrize("source", [12, 13, -1, True, None])
def test_source_event_must_precede_the_decision(source):
    row = event("B", 2, 2, source)
    result = resolve_opponent_draw(context(events=(row,), action_no=12, counts=(), rounds=()), "B")
    expected = (
        EvidenceState.MISSING
        if isinstance(source, int) and not isinstance(source, bool) and source >= 12
        else EvidenceState.INVALID
    )
    assert result.state == expected


def test_wrong_round_inactive_player_and_unknown_variant_are_not_known():
    assert resolve_opponent_draw(context(events=(event("B", 1, 2, 4),)), "B").count is None
    assert resolve_opponent_draw(context(), "C").count is None
    assert resolve_opponent_draw(context(variant="unknown"), "B").state == EvidenceState.UNSUPPORTED


def test_inactive_opponent_with_complete_projection_is_not_evidence():
    ctx = context(counts=(("C", 2),), rounds=(("C", 2),))
    result = resolve_opponent_draw(ctx, "C")
    assert result.state == EvidenceState.UNKNOWN
    assert result.reason == "draw_player_not_active"


def test_hero_uses_the_same_round_and_source_validation():
    events = (event("Hero", 1, 3, 2), event("Hero", 2, 1, 7))
    assert resolve_hero_draw(context(events=events)).source_action_no == 7
    assert resolve_hero_draw(context(events=events, own=2)).count is None


def test_variant_limit_and_future_events():
    events = (event("B", 2, 4, 8), event("B", 3, 1, 12))
    assert resolve_opponent_draw(context(events=events, counts=(("B", 4),)), "B").count == 4
    assert resolve_opponent_draw(context(counts=(("B", 5),), variant="badugi"), "B").count is None


@pytest.mark.parametrize("decision_no", [None, False, "12", -1])
def test_source_requires_a_known_decision_boundary(decision_no):
    row = event("B", 2, 2, 8)
    result = resolve_opponent_draw(context(events=(row,), action_no=decision_no), "B")
    assert result.state == EvidenceState.INVALID
    assert result.count is None


def test_future_source_cannot_change_a_past_decision():
    past = event("B", 2, 2, 8)
    future = event("B", 2, 0, 15, pat=True)
    for ordering in permutations((past, future)):
        result = resolve_opponent_draw(context(events=ordering, action_no=12), "B")
        assert (result.state, result.count, result.source_action_no) == (EvidenceState.KNOWN, 2, 8)


def test_future_source_with_unknown_round_cannot_change_a_past_decision():
    past = event("B", 2, 2, 8)
    future = event("B", None, 0, 15, pat=True)
    for ordering in permutations((past, future)):
        result = resolve_opponent_draw(context(events=ordering, action_no=12), "B")
        assert (result.state, result.count) == (EvidenceState.KNOWN, 2)


@pytest.mark.parametrize("hero", [True, False])
@pytest.mark.parametrize("player", ["Hero", "B", "C"])
def test_future_or_unrelated_sources_do_not_select_evidence_mode(hero, player):
    resolver = resolve_hero_draw if hero else lambda ctx: resolve_opponent_draw(ctx, "B")
    baseline = resolver(context())
    future = event(player, 3, 3, 21)
    assert resolver(context(events=(future,))) == baseline
    if player != ("Hero" if hero else "B"):
        unrelated = event(player, 2, 4, 5)
        assert resolver(context(events=(unrelated,))) == baseline


@pytest.mark.parametrize("hero", [True, False])
def test_unidentified_source_for_requested_player_remains_invalid(hero):
    player = "Hero" if hero else "B"
    row = event(player, 2, 1 if hero else 2, None)
    ctx = context(events=(row,))
    result = resolve_hero_draw(ctx) if hero else resolve_opponent_draw(ctx, "B")
    assert result.state == EvidenceState.INVALID


@pytest.mark.parametrize("hero", [True, False])
@pytest.mark.parametrize(
    "events",
    [
        (),
        (event("C", 2, 2, 5),),
        (event("B", 2, 2, 21), event("Hero", 2, 1, 21)),
    ],
)
def test_authoritative_context_never_substitutes_projection_for_missing_source(hero, events):
    ctx = context(events=events, draw_observations_authoritative=True)
    result = resolve_hero_draw(ctx) if hero else resolve_opponent_draw(ctx, "B")
    assert result.state == EvidenceState.MISSING
    assert result.count is None
