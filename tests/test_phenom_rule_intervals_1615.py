"""Synthetic rule versions exercise Phenom's fail-closed selection (#1615)."""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

import fpdb_3_legacy.draw_room_evidence as evidence
from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile


def version(name, start, end=None, enabled=True):
    base = evidence.PHENOM_27_3DRAW_RING_FL
    return replace(
        base,
        provenance=replace(base.provenance, version=name, hand_jurisdiction="synthetic", effective_date=start,
                           effective_until=end),
        verification=replace(base.verification, sizing_verified=True, decision_verified=True, production_enabled=enabled),
    )


def hand(day, site="Phenom", **game_changes):
    game = {"type": "ring", "base": "draw", "category": "27_3draw", "limitType": "fl", "currency": "USD", "bb": "1"}
    return SimpleNamespace(sitename=site, gametype=game | game_changes, rule_jurisdiction="synthetic",
                           startTime=datetime.fromisoformat(day))


@pytest.mark.parametrize("day,expected", [
    ("2025-12-31", None), ("2026-01-01", "v1"), ("2026-01-31", "v1"),
    ("2026-02-01", "v2"), ("2026-03-01", "v2"),
])
def test_version_boundaries_and_alternating_scopes(monkeypatch, day, expected):
    monkeypatch.setattr(evidence, "_CANDIDATES", (
        version("v1", "2026-01-01", "2026-02-01"), version("v2", "2026-02-01"),
    ))
    target = hand(day)
    for other in (hand(day, category="a5_3draw"), hand(day, type="tour"), hand(day, currency="EUR"),
                  hand(day, limitType="pl")):
        assert resolve_fixed_limit_profile(other) is None
        profile = resolve_fixed_limit_profile(target)
        assert (profile.version if profile else None) == expected
    stars = hand(day, site="PokerStars.COM")
    assert resolve_fixed_limit_profile(stars) is not None
    profile = resolve_fixed_limit_profile(target)
    assert (profile.version if profile else None) == expected


@pytest.mark.parametrize("start,end", [("2026-01-15", None), (None, None), ("bad-date", None),
                                      ("2026-03-01", "2026-02-01")])
def test_unresolved_overlapping_version_blocks_activation(monkeypatch, start, end):
    monkeypatch.setattr(evidence, "_CANDIDATES", (
        version("enabled", "2026-01-01"), version("unverified", start, end, enabled=False),
    ))
    assert resolve_fixed_limit_profile(hand("2026-02-01")) is None


def test_invalid_interval_cannot_activate_on_its_own(monkeypatch):
    monkeypatch.setattr(evidence, "_CANDIDATES", (version("bad", "2026-03-01", "2026-02-01"),))
    assert resolve_fixed_limit_profile(hand("2026-02-15")) is None


def test_other_jurisdiction_does_not_conflict(monkeypatch):
    other = version("other", "2026-01-01")
    other = replace(other, provenance=replace(other.provenance, hand_jurisdiction="elsewhere"))
    monkeypatch.setattr(evidence, "_CANDIDATES", (version("local", "2026-01-01"), other))
    assert resolve_fixed_limit_profile(hand("2026-02-01")).version == "local"
