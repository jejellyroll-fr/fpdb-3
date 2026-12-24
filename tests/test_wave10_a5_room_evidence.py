"""A documented room candidate must not authorize an unverified native format."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

import fpdb_3_legacy.draw_room_evidence as room_evidence
from fpdb_3_legacy.draw_room_evidence import (
    PHENOM_A5_3DRAW_RING_FL,
    ParserCapability,
    resolve_draw_room_evidence,
)
from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile


def _hand(**overrides):
    game = {"type": "ring", "base": "draw", "category": "a5_3draw", "limitType": "fl", "bb": "1"}
    game.update(overrides)
    return SimpleNamespace(sitename="Phenom", gametype=game)


def test_phenom_candidate_retains_property_provenance_and_unknowns():
    candidate = resolve_draw_room_evidence(_hand())
    assert candidate == PHENOM_A5_3DRAW_RING_FL
    assert candidate.provenance.operator == "Phenom Poker S.A."
    assert candidate.provenance.license_jurisdiction == "Anjouan, Union of Comoros"
    assert candidate.provenance.hand_jurisdiction is None
    assert candidate.provenance.effective_date is None
    assert candidate.provenance.version
    assert candidate.policy.sizing_multipliers == (1, 1, 2, 2)
    assert candidate.policy.cap.max_full_bets == 4
    assert candidate.policy.cap.blind_counts_toward_cap is False
    assert candidate.policy.heads_up.cash_heads_up_timing == "round_start"
    assert candidate.policy.heads_up.tournament_heads_up_timing == "tournament_field"
    assert candidate.policy.heads_up.heads_up_population == "unknown"
    assert candidate.policy.reopening.all_in_full_bet_fraction is None
    assert candidate.policy.reopening.cumulative_short_all_ins is None
    assert candidate.policy.cap.partial_all_in_counts_toward_cap is None
    assert {e.property_name for e in candidate.evidence} >= {
        "variant",
        "sizing",
        "cap",
        "blind_accounting",
        "heads_up_cash",
        "heads_up_tournament",
        "all_in_population",
        "reopening",
        "accumulation",
        "partial_cap",
        "timeout",
    }
    assert candidate.verification.parser_capability.status == "unverified"
    assert "native_parser_unverified" in candidate.activation_blockers
    assert resolve_fixed_limit_profile(_hand()) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"type": "tour"},
        {"category": "a5_1draw"},
        {"category": "27_3draw"},
        {"limitType": "pl"},
        {"base": "stud"},
        {"category": "badugi"},
    ],
)
def test_candidate_requires_exact_variant_format_and_limit(changes):
    assert resolve_draw_room_evidence(_hand(**changes)) is None
    assert resolve_fixed_limit_profile(_hand(**changes)) is None


def test_candidate_requires_exact_operator_and_valid_game():
    hand = _hand()
    hand.sitename = "PokerStars.COM"
    assert resolve_draw_room_evidence(hand) is None
    assert resolve_fixed_limit_profile(hand) is None
    assert resolve_draw_room_evidence(SimpleNamespace(sitename="Phenom", gametype=None)) is None


def test_parser_capability_for_another_game_cannot_enable_candidate():
    candidate = PHENOM_A5_3DRAW_RING_FL
    other = ParserCapability("Phenom", "27_3draw", "ring", "fl", "verified", "native 2-7 sample")
    replaced = replace(
        candidate,
        verification=replace(
            candidate.verification,
            parser_capability=other,
            decision_verified=True,
            sizing_verified=True,
            production_enabled=True,
        ),
    )
    assert "native_parser_unverified" in replaced.activation_blockers


def test_activation_requires_matching_hand_jurisdiction_and_effective_date(monkeypatch):
    # This is an explicitly synthetic policy, not production evidence.
    candidate = PHENOM_A5_3DRAW_RING_FL
    verified = replace(
        candidate,
        provenance=replace(candidate.provenance, hand_jurisdiction="synthetic-test", effective_date="2026-01-01"),
        verification=replace(
            candidate.verification,
            parser_capability=replace(
                candidate.verification.parser_capability, status="verified", evidence="synthetic"
            ),
            sizing_verified=True,
            decision_verified=True,
            production_enabled=True,
        ),
        policy=replace(candidate.policy, heads_up=replace(candidate.policy.heads_up, heads_up_population="nonfolded")),
    )
    monkeypatch.setattr(room_evidence, "_CANDIDATES", (verified,))
    hand = _hand()
    assert resolve_fixed_limit_profile(hand) is None
    hand.rule_jurisdiction = "another-jurisdiction"
    hand.startTime = datetime(2026, 2, 1)
    assert resolve_fixed_limit_profile(hand) is None
    hand.rule_jurisdiction = "synthetic-test"
    hand.startTime = datetime(2025, 12, 31)
    assert resolve_fixed_limit_profile(hand) is None
    hand.startTime = datetime(2026, 2, 1)
    profile = resolve_fixed_limit_profile(hand)
    assert profile is not None
    assert profile.version == verified.provenance.version
    assert dict(profile.bet_sizes_by_street) == {0: Decimal(1), 1: Decimal(1), 2: Decimal(2), 3: Decimal(2)}
    assert profile.rules_for_street(2).all_in_full_bet_fraction is None
    assert profile.rules_for_street(2).partial_all_in_counts_toward_cap is None
    hand.gametype["bb"] = "NaN"
    assert resolve_fixed_limit_profile(hand) is None
