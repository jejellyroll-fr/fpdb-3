"""Independent checks for observed exchanges and explicitly evidenced intent."""

from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.draw_choice_origin import (
    ChoiceEvidence,
    ChoiceKind,
    ChoiceOrigin,
    DrawObservationScope,
    TimeoutPatRule,
    resolve_draw_choice,
    summarize_voluntary_pat,
)
from fpdb_3_legacy.player_situations import DrawObservation, decision_contexts


def _observation(count=0, explicit=True, **changes):
    return replace(
        DrawObservation("Alice", 2, count, explicit, 17, None if explicit else count),
        **changes,
    )


def _evidence(kind=ChoiceKind.MANUAL, **changes):
    return replace(
        ChoiceEvidence(101, "Alice", 2, 17, kind, "fixture-export-v1", "fixture-rules-v1"),
        **changes,
    )


def _resolve(observations=None, evidence=(), **changes):
    args = dict(
        hand_id=101,
        player_id="Alice",
        draw_number=2,
        variant="a5_3draw",
        observations=DrawObservationScope(
            changes.get("hand_id", 101),
            changes.get("variant", "a5_3draw"),
            tuple((_observation(),) if observations is None else observations),
        ),
        evidence=evidence,
        timeout_rules=(TimeoutPatRule("a5_3draw", "fixture-export-v1", "fixture-rules-v1"),),
    )
    args.update(changes)
    return resolve_draw_choice(**args)


@pytest.mark.parametrize(
    ("observation", "kind", "origin", "count", "reason"),
    [
        (_observation(), ChoiceKind.MANUAL, ChoiceOrigin.VOLUNTARY, 0, None),
        (_observation(2, False), ChoiceKind.MANUAL, ChoiceOrigin.VOLUNTARY, 2, None),
        (_observation(), ChoiceKind.AUTO_PAT, ChoiceOrigin.AUTOMATIC, 0, None),
        (_observation(), ChoiceKind.DRAW_TIMEOUT, ChoiceOrigin.AUTOMATIC, 0, None),
        (_observation(), ChoiceKind.PRESELECTION, ChoiceOrigin.UNKNOWN, 0, "unconfirmed_choice"),
        (_observation(2, False), ChoiceKind.AUTO_PAT, ChoiceOrigin.UNKNOWN, 2, "contradictory_origin"),
    ],
)
def test_explicit_cause_requires_a_matching_observed_exchange(observation, kind, origin, count, reason):
    result = _resolve((observation,), (_evidence(kind),))
    assert (result.origin, result.cards_drawn, result.reason) == (origin, count, reason)


@pytest.mark.parametrize(
    "changes",
    [
        {"hand_id": 102},
        {"player_id": "Bob"},
        {"draw_number": 1},
        {"source_action_no": 18},
        {"source_version": ""},
        {"rule_version": ""},
    ],
)
def test_unrelated_or_unversioned_timeout_never_proves_automatic_pat(changes):
    result = _resolve(evidence=(_evidence(ChoiceKind.DRAW_TIMEOUT, **changes),))
    assert result.origin == ChoiceOrigin.UNKNOWN
    assert result.cards_drawn == 0


def test_absent_ambiguous_and_conflicting_rows_do_not_create_choices():
    assert _resolve().origin == ChoiceOrigin.UNKNOWN
    assert _resolve((), (_evidence(),)).cards_drawn is None
    assert _resolve((_observation(0, False),), (_evidence(),)).cards_drawn is None
    assert _resolve((_observation(6, False),), (_evidence(),)).cards_drawn is None
    assert _resolve((_observation(), _observation()), (_evidence(),)).cards_drawn is None
    conflicting = (_evidence(), _evidence(ChoiceKind.AUTO_PAT))
    assert _resolve(evidence=conflicting).origin == ChoiceOrigin.UNKNOWN
    assert _resolve((_observation(reported_num_discarded=2),), (_evidence(),)).cards_drawn is None


@pytest.mark.parametrize("changes", [{"hand_id": 101.0}, {"draw_number": 2.0}, {"source_action_no": 17.0}])
def test_numeric_lookalike_evidence_cannot_prove_a_manual_choice(changes):
    result = _resolve(evidence=(_evidence(**changes),))
    assert (result.origin, result.cards_drawn, result.reason) == (ChoiceOrigin.UNKNOWN, 0, "conflicting_evidence")


@pytest.mark.parametrize("count,explicit,reported", [(0, True, 0.0), (0, True, False), (2, False, 2.0)])
def test_noninteger_reported_counts_cannot_establish_an_observation(count, explicit, reported):
    observation = _observation(count, explicit, reported_num_discarded=reported)
    result = _resolve((observation,), (_evidence(),))
    assert (result.origin, result.cards_drawn, result.reason) == (ChoiceOrigin.UNKNOWN, None, "invalid_observation")


@pytest.mark.parametrize("changes", [{"player_id": "Bob"}, {"draw_number": 1}])
def test_source_action_cannot_belong_to_two_draw_choices(changes):
    duplicate_id = _observation(**changes)
    result = _resolve((_observation(), duplicate_id), (_evidence(),))
    assert (result.origin, result.cards_drawn) == (ChoiceOrigin.UNKNOWN, None)


def test_timeout_needs_verified_draw_specific_rule_and_does_not_transfer_rounds():
    wrong_round = _evidence(ChoiceKind.DRAW_TIMEOUT, draw_number=3)
    assert _resolve(evidence=(wrong_round,)).origin == ChoiceOrigin.UNKNOWN
    no_rule = _evidence(ChoiceKind.DRAW_TIMEOUT, rule_version="")
    assert _resolve(evidence=(no_rule,)).origin == ChoiceOrigin.UNKNOWN


@pytest.mark.parametrize("variant, round_no", [("a5_1draw", 2), ("a5_3draw", 4), ("fivedraw", 0)])
def test_rounds_outside_the_variant_are_never_choices(variant, round_no):
    observation = _observation(draw_number=round_no)
    evidence = _evidence(draw_number=round_no)
    result = _resolve((observation,), (evidence,), variant=variant, draw_number=round_no)
    assert (result.origin, result.cards_drawn, result.reason) == (ChoiceOrigin.UNKNOWN, None, "unsupported_round")
    counts = summarize_voluntary_pat((result,))
    assert (counts.unsupported, counts.unknown) == (1, 0)


@pytest.mark.parametrize(
    ("reached", "unknown", "not_reached", "reach_unknown"),
    [(True, 1, 0, 0), (False, 0, 1, 0), (None, 0, 0, 1)],
)
def test_missing_draw_requires_independent_round_reach(reached, unknown, not_reached, reach_unknown):
    result = resolve_draw_choice(
        hand_id=101,
        player_id="Alice",
        draw_number=2,
        variant="a5_3draw",
        observations=DrawObservationScope(101, "a5_3draw", (), round_reached=reached),
        evidence=(),
    )
    counts = summarize_voluntary_pat((result,))
    assert (counts.unknown, counts.not_reached, counts.reach_unknown) == (unknown, not_reached, reach_unknown)
    assert counts.denominator == 0


def test_unreached_round_cannot_override_a_conflicting_observation():
    result = resolve_draw_choice(
        hand_id=101,
        player_id="Alice",
        draw_number=2,
        variant="a5_3draw",
        observations=DrawObservationScope(101, "a5_3draw", (_observation(),), round_reached=False),
        evidence=(_evidence(),),
    )
    assert (result.cards_drawn, result.origin, result.reason) == (None, ChoiceOrigin.UNKNOWN, "conflicting_round_reach")


def test_all_in_player_can_draw_without_proven_intent(tmp_path, legacy_config):
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    fixture = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    source = fixture.read_text().replace("Player1 ($100.00 in chips)", "Player1 ($2.00 in chips)")
    source = source.replace("raises $1.00 to $2.00", "raises $1.00 to $2.00 and is all-in")
    source = source.replace("Player1: stands pat", "Player1: discards 2 cards")
    source = source.replace("Player2: checks\nPlayer1: bets $1.00\nPlayer2: calls $1.00\n", "")
    source = source.replace("Total pot $6.00", "Total pot $4.00")
    path = tmp_path / "all_in_draw.txt"
    path.write_text(source)
    hand = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]
    hand.stats.getStats(hand)
    rows = sorted(hand.stats.getHandsActions().values(), key=lambda row: row["actionNo"])
    shove = next(row for row in rows if row["player"] == "Player1" and row["actionType"] == "raises")
    draw = next(row for row in rows if row["player"] == "Player1" and row["actionType"] == "discards")
    assert shove["allIn"] is True
    assert shove["actionNo"] < draw["actionNo"]
    assert draw["numDiscarded"] == 2
    observation = DrawObservation("Player1", 1, 2, False, draw["actionNo"], 2)
    result = resolve_draw_choice(
        hand_id=101,
        player_id="Player1",
        draw_number=1,
        variant="fivedraw",
        observations=DrawObservationScope(101, "fivedraw", (observation,)),
        evidence=(),
    )
    assert (result.cards_drawn, result.origin) == (2, ChoiceOrigin.UNKNOWN)


def test_unversioned_timeout_rule_is_not_implicitly_registered():
    result = resolve_draw_choice(
        hand_id=101,
        player_id="Alice",
        draw_number=2,
        variant="a5_3draw",
        observations=DrawObservationScope(101, "a5_3draw", (_observation(),)),
        evidence=(_evidence(ChoiceKind.DRAW_TIMEOUT),),
    )
    assert (result.origin, result.reason) == (ChoiceOrigin.UNKNOWN, "unverified_timeout_rule")
    other_variant = resolve_draw_choice(
        hand_id=101,
        player_id="Alice",
        draw_number=2,
        variant="27_3draw",
        observations=DrawObservationScope(101, "27_3draw", (_observation(),)),
        evidence=(_evidence(ChoiceKind.DRAW_TIMEOUT),),
        timeout_rules=(TimeoutPatRule("a5_3draw", "fixture-export-v1", "fixture-rules-v1"),),
    )
    assert (other_variant.origin, other_variant.reason) == (ChoiceOrigin.UNKNOWN, "unverified_timeout_rule")


def test_observed_pat_is_unchanged_when_only_cause_changes():
    observations = (_observation(),)
    manual = _resolve(observations, (_evidence(ChoiceKind.MANUAL),))
    automatic = _resolve(observations, (_evidence(ChoiceKind.AUTO_PAT),))
    unknown = _resolve(observations)
    assert [r.cards_drawn for r in (manual, automatic, unknown)] == [0, 0, 0]
    assert [r.origin for r in (manual, automatic, unknown)] == [
        ChoiceOrigin.VOLUNTARY,
        ChoiceOrigin.AUTOMATIC,
        ChoiceOrigin.UNKNOWN,
    ]


def test_voluntary_denominator_excludes_automatic_and_unknown_and_deduplicates():
    manual = _resolve(evidence=(_evidence(),))
    draw = _resolve((_observation(2, False),), (_evidence(hand_id=103),), hand_id=103)
    automatic = _resolve(evidence=(_evidence(ChoiceKind.AUTO_PAT, hand_id=102),), hand_id=102)
    # Construct distinct hand identities for the independent observations.
    unknown = _resolve(hand_id=104)
    counts = summarize_voluntary_pat((manual, draw, automatic, unknown))
    assert (counts.numerator, counts.denominator, counts.automatic, counts.unknown) == (1, 2, 1, 1)
    assert counts.rate == 0.5
    with pytest.raises(ValueError, match="duplicate"):
        summarize_voluntary_pat((manual, manual))
    assert summarize_voluntary_pat((unknown,)).rate is None


def test_native_import_reconstruction_preserves_observed_counts_without_inventing_intent(
    importer, fresh_db, legacy_config
):
    from fpdb_3_legacy.Hand import hand_factory

    path = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()

    def observations():
        hand = hand_factory(hand_id, legacy_config, fresh_db)
        for player in hand.players:
            if player[4] is None or str(player[4]).lower() == "none":
                player[4] = "0"
        hand.stats.getStats(hand)
        contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions())
        assert any(c.draw_number == 1 and c.cards_drawn == 0 for c in contexts), [
            (c.player_id, c.draw_number, c.cards_drawn, c.draw_observations) for c in contexts
        ]
        context = next(c for c in contexts if c.draw_number == 1 and c.cards_drawn == 0)
        return context, context.draw_observations

    before, rows = observations()
    result = resolve_draw_choice(
        hand_id=hand_id,
        player_id=before.player_id,
        draw_number=1,
        variant=before.variant,
        observations=DrawObservationScope(hand_id, before.variant, rows),
        evidence=(),
    )
    assert result.cards_drawn == 0
    assert result.origin == ChoiceOrigin.UNKNOWN
    importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    fresh_db.rebuild_cache(None, None, "HudCache")
    after, after_rows = observations()
    assert after_rows == rows
    assert after.cards_drawn == before.cards_drawn


@pytest.mark.parametrize(
    "scope",
    [
        DrawObservationScope(102, "a5_3draw", (_observation(),)),
        DrawObservationScope(101, "27_3draw", (_observation(),)),
    ],
)
def test_observations_from_another_hand_or_variant_are_rejected(scope):
    result = resolve_draw_choice(
        hand_id=101, player_id="Alice", draw_number=2, variant="a5_3draw", observations=scope, evidence=(_evidence(),)
    )
    assert (result.origin, result.cards_drawn, result.reason) == (
        ChoiceOrigin.UNKNOWN,
        None,
        "observation_scope_mismatch",
    )
