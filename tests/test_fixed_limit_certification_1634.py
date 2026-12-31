"""Independent pre-action Fixed Limit policy controls for #1634."""

import json
from decimal import Decimal as D

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules, fixed_limit_timeline
from tests.helpers.declared_history import NATIVE_POKERSTARS


@pytest.mark.parametrize(("cumulative", "original"), [(True, True), (False, False), (None, None)])
@pytest.mark.parametrize(("second", "total"), [("1.8", "0.8"), ("2", "1")])
def test_short_increases_are_measured_from_each_actor(cumulative, original, second, total):
    rules = FixedLimitRules(
        D(1), 4, D(".75"), heads_up_uncapped=False,
        partial_all_in_counts_toward_cap=False, cumulative_short_all_ins=cumulative,
    )
    state = FixedLimitRound({"A": D(10), "B": D("1.4"), "C": D(second), "D": D(10), "E": D(10)}, {})
    state.apply("A", "bets", D(1), total_to=D(1), rules=rules)
    state.apply("B", "raises", D("1.4"), total_to=D("1.4"), all_in=True, rules=rules)
    state.apply("D", "calls", D("1.4"), rules=rules)
    state.apply("C", "raises", D(second), total_to=D(second), all_in=True, rules=rules)
    a, d, e = (state.decision(name, rules) for name in ("A", "D", "E"))
    assert a.to_call == D(total)
    assert a.can_raise is (original if second == "2" else False)
    assert d.to_call == D(second) - D("1.4")
    assert d.can_raise is False
    assert e.can_raise is True
    assert a.full_bets_used == d.full_bets_used == 1


def test_fraction_only_caller_does_not_assume_cumulative_reopening():
    rules = FixedLimitRules(D(1), 4, D(".75"), heads_up_uncapped=False)
    state = FixedLimitRound({"A": D(10), "B": D("1.4"), "C": D(2), "D": D(10)}, {})
    state.apply("A", "bets", D(1), rules=rules)
    state.apply("B", "raises", D("1.4"), total_to=D("1.4"), all_in=True, rules=rules)
    state.apply("C", "raises", D(2), total_to=D(2), all_in=True, rules=rules)
    assert state.decision("A", rules).can_raise is None
    assert state.decision("D", rules).can_raise is True


def test_resolver_and_non_fixed_limit_controls():
    from types import SimpleNamespace

    from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile

    def resolve(base, category, limit):
        return resolve_fixed_limit_profile(SimpleNamespace(
            sitename="PokerStars.COM",
            gametype={"type": "ring", "base": base, "category": category, "limitType": limit, "bb": "1"},
        ))

    profile = resolve("draw", "27_3draw", "fl")
    assert profile is not None
    assert profile.rules.max_full_bets is None
    assert profile.rules.cumulative_short_all_ins is None
    assert profile.rules.all_in_full_bet_fraction is None
    assert resolve("hold", "holdem", "nl") is None
    assert resolve("hold", "omahahi", "pl") is None
    assert resolve("draw", "27_3draw", "pl") is None


@pytest.mark.parametrize("posted", [None, D(".4")])
def test_missing_or_short_big_blind_preserves_nominal_price_and_post_facts(posted):
    rules = FixedLimitRules(D(1), 4, D(".75"), heads_up_uncapped=False, blind_counts_toward_cap=None,
                            rule_provenance="1634-blind-v1")
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [("BB", "big blind", posted, posted is not None), ("D", "dead blind", D(".2"))],
         "PREFLOP": [("A", "calls", D(1))]},
        ("BLINDSANTES", "PREFLOP"), {"BB": D(".4"), "D": D(10), "A": D(10), "C": D(10)},
        {0: D(1)}, 4, rules_by_street={0: rules},
    )
    facts = json.loads(json.dumps(timeline[(0, 3)].ledger_facts()))
    assert facts["live_price"] == facts["nominal_big_blind"] == "1"
    assert facts["live_big_blind"] == (None if posted is None else "0.4")
    assert facts["short_big_blind"] is (None if posted is None else True)
    assert facts["dead_blind"] == facts["forced_dead"] == "0.2"
    assert facts["forced_post_amount_unknown"] is (posted is None)
    assert facts["uncertain_cap_units"] == 1
    assert facts["cap_accounting_reason"] == ("blind_post_amount_unknown" if posted is None else "cap_accounting_rule_unknown")
    assert facts["unbounded_cap_uncertainty"] is False


@pytest.mark.parametrize(("certain", "possible", "expected"), [(2, 1, True), (3, 1, None), (4, 0, False)])
def test_cap_bounds_and_unbounded_invalid_wager(certain, possible, expected):
    rules = FixedLimitRules(D(1), 4, D(1), heads_up_uncapped=False, partial_all_in_counts_toward_cap=None)
    state = FixedLimitRound(
        {"A": D(20), "B": D(20), "C": D(".4")}, {},
        live_price=D(certain), full_bets_used=certain,
        uncertain_cap_units=possible, cap_accounting_unknown=bool(possible),
        cap_accounting_reason="partial_all_in_rule_unknown" if possible else None,
    )
    decision = state.decision("A", rules)
    assert decision.can_raise is expected
    assert decision.can_call and decision.can_fold
    facts = json.loads(json.dumps(decision.ledger_facts()))
    assert facts["uncertain_cap_units"] == possible
    assert facts["unbounded_cap_uncertainty"] is False

    invalid = FixedLimitRound({"A": D(20), "B": D(20)}, {})
    invalid.apply("B", "bets", D(".4"), total_to=D(".4"), rules=rules)
    decision = invalid.decision("A", rules)
    assert decision.can_raise is None
    assert decision.ledger_facts()["unbounded_cap_uncertainty"] is True
    assert decision.cap_accounting_reason == "invalid_wager_sequence"


@pytest.mark.parametrize(("certain", "expected"), [(2, True), (3, None), (4, False)])
def test_cap_bounds_from_observed_wagers(certain, expected):
    rules = FixedLimitRules(D(1), 4, D(1), heads_up_uncapped=False, partial_all_in_counts_toward_cap=None)
    stacks = {name: D(20) for name in "ABCDE"}
    stacks["S"] = D(certain) + D(".4")
    state = FixedLimitRound(stacks, {})
    state.apply("A", "bets", D(1), rules=rules)
    for level, name in enumerate("BCD"[:certain - 1], 2):
        state.apply(name, "raises", D(level), total_to=D(level), rules=rules)
    if certain < 4:
        state.apply("S", "raises", D(certain) + D(".4"), total_to=D(certain) + D(".4"),
                    all_in=True, rules=rules)
    result = state.decision("E", rules)
    assert result.full_bets_used == certain
    assert result.uncertain_cap_units == int(certain < 4)
    assert result.can_raise is expected


@pytest.mark.parametrize("response", ["folds", "calls", "raises"])
@pytest.mark.parametrize("increment", [D(".74"), D(".75"), D(".76"), D(1)])
def test_last_draw_response_cannot_change_its_own_rights(response, increment):
    rules = FixedLimitRules(D(1), 4, D(".75"), heads_up_uncapped=False)
    state = FixedLimitRound({"A": D(10), "B": D(1) + increment, "C": D(10)}, {})
    state.apply("A", "bets", D(1), rules=rules)
    state.apply("B", "raises", D(1) + increment, total_to=D(1) + increment, all_in=True, rules=rules)
    before = state.decision("A", rules)
    assert before.to_call == increment
    assert before.last_full_raise == D(1)
    assert before.can_raise is (increment >= D(".75"))
    prefix = [("A", "bets", D(1)), ("B", "raises", D(1) + increment, D(1) + increment, True)]

    def timeline(action):
        return fixed_limit_timeline(
            {"BLINDSANTES": [], "DRAWTHREE": [*prefix, action]},
            ("BLINDSANTES", "DRAWTHREE"),
            {"A": D(10), "B": D(1) + increment, "C": D(10)},
            {0: D(1)}, 4, rules_by_street={0: rules},
        )

    action = (("A", "calls", increment) if response == "calls" else
              ("A", "raises", D(1) + increment, D(2) + increment, increment) if response == "raises"
              else ("A", "folds"))
    assert timeline(action)[(0, 3)] == timeline(("A", "calls", increment))[(0, 3)]
    assert before.ledger_facts()["live_price"] == str(D(1) + increment).rstrip("0").rstrip(".")


def test_sql_reconstruction_preserves_policy_facts_and_decision_ids(importer, fresh_db, legacy_config, tmp_path):
    from pathlib import Path

    from fpdb_3_legacy.fixed_limit_profiles import FixedLimitProfile, FixedLimitProfileRules
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research

    fixture = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    path = tmp_path / fixture.name
    path.write_bytes(fixture.read_bytes())
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    profile = FixedLimitProfile(
        "synthetic", "fivedraw", "ring", "1634-explicit-v1", ((0, D(1)), (1, D(1))),
        FixedLimitProfileRules(4, False, D(".75"), heads_up_timing="never", cumulative_short_all_ins=True),
        "synthetic certification",
    )
    blind_snapshots = []

    def report(policy):
        def load(hid):
            hand = hand_factory(hid, legacy_config, fresh_db)
            timeline = fixed_limit_timeline(
                hand.actions, hand.actionStreets, {p[1]: D(str(p[2])) for p in hand.players}, {0: D(1), 1: D(1)}, 4,
                rules_by_street={0: profile.rules_for_street(0)},
            )
            blind_snapshots.append(timeline[(0, 3)].ledger_facts())
            return hand
        return run_draw_advantage_research(
            fresh_db, {}, load_hand=load,
            rule_profile_for_hand=lambda _: policy,
        )

    unknown, explicit = report(None), report(profile)
    assert explicit.decision_ledger and unknown.decision_ledger
    def by_id(result):
        return {(tuple(row["decision_id"]), row["metric"]): row for row in result.decision_ledger}

    before, after = by_id(unknown), by_id(explicit)
    assert before.keys() == after.keys()
    assert all(row["fixed_limit_facts"] is None for row in before.values())
    facts = [row["fixed_limit_facts"] for row in after.values()]
    assert all(f and f["all_in_full_bet_fraction"] == "0.75" for f in facts)
    assert all(f["cumulative_short_all_ins"] is True for f in facts)
    assert blind_snapshots and all(f["nominal_big_blind"] == f["live_big_blind"] == "1" for f in blind_snapshots)
    blind_before = blind_snapshots[0]
    assert any(f["forced_dead"] == "0" and f["cap_accounting_reason"] is None for f in facts)
    assert all(row["rule_version"] == "1634-explicit-v1" for row in after.values())
    json.dumps(explicit.decision_ledger)
    importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    assert by_id(report(profile)) == after
    assert blind_snapshots[-1] == blind_before
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert by_id(report(profile)) == after
    assert blind_snapshots[-1] == blind_before
