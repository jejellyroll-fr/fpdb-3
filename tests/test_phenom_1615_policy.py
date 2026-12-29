"""Phenom 2-7 cash evidence and explicitly synthetic policy controls."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

import fpdb_3_legacy.draw_room_evidence as evidence
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound
from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile
from fpdb_3_legacy.PhenomToFpdb import Phenom
from tests.test_phenom_converter import HISTORY, make_legacy_config


def hand(**changes):
    game = {"type": "ring", "base": "draw", "category": "27_3draw", "limitType": "fl", "currency": "USD", "bb": "100"}
    game.update(changes)
    return SimpleNamespace(sitename="Phenom", gametype=game)


def synthetic_candidate():
    candidate = evidence.PHENOM_27_3DRAW_RING_FL
    return replace(
        candidate,
        provenance=replace(candidate.provenance, hand_jurisdiction="test", effective_date="2026-01-01",
                           effective_until="2027-01-01"),
        policy=replace(candidate.policy, heads_up=replace(candidate.policy.heads_up, heads_up_population="nonfolded")),
        verification=replace(candidate.verification, sizing_verified=True, decision_verified=True, production_enabled=True),
    )


def test_evidence_scope_and_unknowns():
    candidate = evidence.resolve_draw_room_evidence(hand())
    assert candidate == evidence.PHENOM_27_3DRAW_RING_FL
    assert candidate.policy.sizing_multipliers == (1, 1, 2, 2)
    assert candidate.policy.cap == evidence.DrawCapPolicy(4, False, True, None)
    assert candidate.policy.heads_up.cash_heads_up_timing == "round_start"
    assert candidate.policy.heads_up.tournament_heads_up_timing == "tournament_field"
    assert candidate.policy.heads_up.heads_up_population == "unknown"
    assert candidate.policy.reopening == evidence.DrawReopeningPolicy(None, None)
    assert candidate.verification.parser_capability.status == "verified"
    assert "effective_date_unverified" in candidate.activation_blockers
    assert resolve_fixed_limit_profile(hand()) is None
    for changes in ({"type": "tour"}, {"limitType": "pl"}, {"currency": "EUR"}, {"category": "a5_3draw"}):
        other = hand(**changes)
        assert evidence.resolve_draw_room_evidence(other) != candidate
        assert resolve_fixed_limit_profile(other) is None


def test_native_parser_sizing_and_synthetic_date_boundaries(tmp_path, monkeypatch):
    import re

    source = re.sub(r"\$(\d+(?:\.\d+)?)", lambda match: "$" + str(D(match[1]) * 100), HISTORY)
    path = tmp_path / "synthetic.txt"
    path.write_text(source, encoding="utf-8")
    (parsed,) = Phenom(config=make_legacy_config(tmp_path), in_path=str(path), autostart=True).getProcessedHands()
    assert (D(parsed.gametype["sb"]), D(parsed.gametype["bb"]), parsed.gametype["currency"]) == (50, 100, "USD")
    candidate = synthetic_candidate()
    monkeypatch.setattr(evidence, "_CANDIDATES", (candidate,))
    parsed.rule_jurisdiction = "test"
    for day, expected in (("2025-12-31", False), ("2026-01-01", True), ("2026-12-31", True), ("2027-01-01", False)):
        parsed.startTime = datetime.fromisoformat(day)
        profile = resolve_fixed_limit_profile(parsed)
        assert (profile is not None) is expected
        if profile:
            assert dict(profile.bet_sizes_by_street) == {0: 100, 1: 100, 2: 200, 3: 200}
    parsed.startTime = datetime(2026, 6, 1)
    parsed.rule_jurisdiction = "other"
    assert resolve_fixed_limit_profile(parsed) is None
    parsed.rule_jurisdiction = "test"
    monkeypatch.setattr(evidence, "_CANDIDATES", (candidate, replace(candidate, provenance=replace(candidate.provenance, version="conflict"))))
    assert resolve_fixed_limit_profile(parsed) is None


@pytest.mark.parametrize(("raises", "allowed"), [(3, True), (4, False)])
def test_four_chargeable_bets_excludes_blind(raises, allowed, monkeypatch):
    monkeypatch.setattr(evidence, "_CANDIDATES", (synthetic_candidate(),))
    parsed = hand(bb="1")
    parsed.rule_jurisdiction, parsed.startTime = "test", datetime(2026, 6, 1)
    rules = resolve_fixed_limit_profile(parsed).rules_for_street(0)
    state = FixedLimitRound({p: D(100) for p in "ABCDEZ"}, {})
    state.apply("Z", "post", D(1), live_post=True, rules=rules)
    assert state.full_bets_used == 0
    for price, player in enumerate("ABCD"[:raises], 2):
        state.apply(player, "raises", D(price), total_to=D(price), rules=rules)
    assert state.full_bets_used == raises
    assert state.decision("E", rules).can_raise is allowed


def test_round_start_and_all_in_population_remain_distinct():
    from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules

    rules = FixedLimitRules(D(1), 4, heads_up_uncapped=True, heads_up_timing="round_start", heads_up_population="unknown")
    state = FixedLimitRound({p: D(20) for p in "ABCDEF"}, {}, live_price=D(4), full_bets_used=4)
    state.folded.update("CDEF")
    assert state.decision("A", rules).can_raise is False
    next_round = FixedLimitRound({p: D(20) for p in "AB"}, {}, live_price=D(4), full_bets_used=4)
    assert next_round.decision("A", rules).can_raise is True
    mixed = FixedLimitRound({"A": D(20), "B": D(20), "C": D(0)}, {}, live_price=D(4), full_bets_used=4, all_in={"C"})
    assert mixed.decision("A", rules).can_raise is None


def test_short_all_in_does_not_establish_a_room_threshold():
    from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules

    # Synthetic replay of the amounts indexed in #1558, with no inferred rule.
    rules = FixedLimitRules(D(".50"), 4, heads_up_timing="never", partial_all_in_counts_toward_cap=None)
    state = FixedLimitRound({p: D(20) for p in "ABCD"}, {}, live_price=D(1), full_bets_used=2)
    state.apply("A", "raises", D("1.50"), total_to=D("1.50"), rules=rules)
    state.apply("B", "raises", D("1.92"), total_to=D("1.92"), all_in=True, rules=rules)
    before = state.decision("C", rules)
    assert before.to_call == D("1.92")
    assert before.ledger_facts()["all_in_full_bet_fraction"] is None
    assert before.uncertain_cap_units == 1
    state.apply("C", "raises", D("2.42"), total_to=D("2.42"), rules=rules)
    other = FixedLimitRound({p: D(20) for p in "ABCD"}, {}, live_price=D(1), full_bets_used=2)
    other.apply("A", "raises", D("1.50"), total_to=D("1.50"), rules=rules)
    other.apply("B", "raises", D("1.92"), total_to=D("1.92"), all_in=True, rules=rules)
    assert other.decision("C", rules) == before
    other.apply("C", "calls", D("1.92"), rules=rules)


def test_synthetic_profile_research_ledger_survives_reload(importer, fresh_db, tmp_path, monkeypatch):
    from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research

    path = tmp_path / "synthetic-phenom.txt"
    path.write_text(HISTORY, encoding="utf-8")
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 1
    parsed = hand(bb="1")
    parsed.rule_jurisdiction, parsed.startTime = "test", datetime(2026, 6, 1)
    assert resolve_fixed_limit_profile(parsed) is None
    monkeypatch.setattr(evidence, "_CANDIDATES", (synthetic_candidate(),))
    profile = resolve_fixed_limit_profile(parsed)

    def ledger(policy):
        report = run_draw_advantage_research(fresh_db, {}, rule_profile_for_hand=lambda _: policy)
        return {(tuple(row["decision_id"]), row["metric"]): row for row in report.decision_ledger}

    unknown, explicit = ledger(None), ledger(profile)
    assert unknown and unknown.keys() == explicit.keys()
    assert all(row["fixed_limit_facts"] is None for row in unknown.values())
    assert all(row["rule_version"] == profile.version for row in explicit.values())
    assert all(row["fixed_limit_facts"]["all_in_full_bet_fraction"] is None for row in explicit.values())
    importer.addImportFile(str(path), "Phenom")
    importer.runImport()
    assert ledger(profile) == explicit
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert ledger(profile) == explicit


def test_published_capabilities_match_disabled_candidate():
    import csv
    from pathlib import Path

    candidate = evidence.PHENOM_27_3DRAW_RING_FL
    path = Path(__file__).resolve().parents[1] / "docs" / "wave10-room-capabilities.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if row["version"] == candidate.provenance.version]
    assert len(rows) == len(candidate.evidence)
    assert {row["property"] for row in rows} == {item.property_name for item in candidate.evidence}
    by_property = {item.property_name: item for item in candidate.evidence}
    for row in rows:
        item = by_property[row["property"]]
        assert row["currency"] == (candidate.scope.currency or "unknown")
        assert row["parser_scope_status"] == candidate.verification.parser_capability.status
        assert row["evidence_level"] == item.level
        assert row["source"] == (item.source_url or "")
        assert row["accessed_on"] == item.accessed_on
        assert row["effective_date"] == "unknown"
        assert row["production_enabled"] == "False"
        assert row["blockers"].split("; ") == list(candidate.activation_blockers)
    values = {row["property"]: row["value"] for row in rows}
    assert values["variant"] == candidate.scope.variant
    assert values["cap"] == str(candidate.policy.cap.max_full_bets)
    assert values["heads_up_cash"] == candidate.policy.heads_up.cash_heads_up_timing
    assert values["sizing"] == str(candidate.policy.sizing_multipliers)
    assert values["blind_accounting"] == str(candidate.policy.cap.blind_counts_toward_cap)
    assert values["heads_up_tournament"] == candidate.policy.heads_up.tournament_heads_up_timing
    for name in ("all_in_population", "reopening", "accumulation", "partial_cap"):
        assert values[name] == "unknown"
