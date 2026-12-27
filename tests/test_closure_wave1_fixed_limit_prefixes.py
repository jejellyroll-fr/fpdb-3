"""Verify the independent Draw cohort against actual fixed-limit action prefixes."""

from decimal import Decimal

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules
from fpdb_3_legacy.fixed_limit_profiles import FixedLimitProfile
from tests.test_closure_wave1_draw_ledger import _context, _raise_rows


def _prefix(kind):
    # The policy is synthetic and fixed before the response is assigned.
    rules = FixedLimitRules(
        Decimal("1"),
        1 if kind == "cap" else None if kind in ("missing", "absent_policy") else 4,
        all_in_full_bet_fraction=Decimal("0.5"),
        partial_all_in_counts_toward_cap=False,
        cumulative_short_all_ins=False,
        rule_provenance=None if kind == "absent_policy" else "synthetic-prefix-v1",
    )
    state = FixedLimitRound(stacks={"Hero": Decimal("20"), "V": Decimal("20"), "Short": Decimal("1.25")},
                            commitments={})
    state.apply("V", "bets", Decimal("1"), total_to=Decimal("1"), rules=rules)
    if kind == "no_reopening":
        state.apply("Hero", "calls", Decimal("1"), rules=rules)
        state.apply("Short", "raises", Decimal("1.25"), total_to=Decimal("1.25"), all_in=True, rules=rules)
    return state.decision("Hero", rules)


def _rows(kinds, responses):
    cases = []
    for index, (kind, response) in enumerate(zip(kinds, responses, strict=True)):
        right = _prefix(kind)
        assert right.rule_provenance == (None if kind == "absent_policy" else "synthetic-prefix-v1"), (
            "pre-action rule provenance", kind, right.rule_provenance
        )
        opponent = "Short" if kind == "no_reopening" else "V"
        context = _context(2000 + index, "Hero", 20, 0, {opponent: 1},
                           can_raise=right.can_raise, reason=right.reason)
        context.facing_action = "raises" if kind == "no_reopening" else "bets"
        context.to_call = right.to_call
        context.rule_provenance = right.rule_provenance
        context.rule_version = "synthetic-fixed-limit-v1"
        cases.append((context, response))
    return _raise_rows(cases)


def _expected(kinds, responses):
    labels = {
        "legal": ("eligible", "raise_open"),
        "cap": ("unsupported", "fixed_limit_cap"),
        "no_reopening": ("unsupported", "action_not_reopened"),
        "missing": ("unknown", "fixed_limit_rule_unknown"),
    }
    return {
        (2000 + i, "Hero", 1, 20, 20): (labels[kind][0], response == "raises", labels[kind][1])
        for i, (kind, response) in enumerate(zip(kinds, responses, strict=True))
    }


def test_fixed_limit_prefixes_match_independent_cohort_and_transformations():
    kinds = ["legal"] * 70 + ["cap"] * 15 + ["no_reopening"] * 10 + ["missing"] * 5
    responses = ["raises"] * 21 + ["calls"] * 79
    baseline = _rows(kinds, responses)
    assert baseline == _expected(kinds, responses)
    assert sum(state == "eligible" for state, _, _ in baseline.values()) == 70
    assert sum(event for _, event, _ in baseline.values()) == 21
    assert _prefix("no_reopening").action_reopened is False
    assert _prefix("missing").can_raise is None

    responses[21] = "raises"
    raised = _rows(kinds, responses)
    assert raised == _expected(kinds, responses)
    assert sum(event for _, event, _ in raised.values()) == 22
    responses[21] = "calls"
    kinds[95] = "legal"
    established = _rows(kinds, responses)
    assert established == _expected(kinds, responses)
    assert sum(state == "eligible" for state, _, _ in established.values()) == 71

    kinds[22], kinds[70] = kinds[70], kinds[22]
    swapped = _rows(kinds, responses)
    assert swapped != established
    assert sorted(swapped.values()) == sorted(established.values())
    assert {key for key in swapped if swapped[key] != established[key]} == {
        (2022, "Hero", 1, 20, 20), (2070, "Hero", 1, 20, 20)
    }


def test_absent_policy_keeps_provenance_unknown():
    right = _prefix("absent_policy")
    assert right.can_raise is None
    assert right.rule_provenance is None
    rows = _rows(["absent_policy"], ["calls"])
    assert rows == {(2000, "Hero", 1, 20, 20): ("unknown", False, "fixed_limit_rule_unknown")}


def test_pokerstars_second_draw_preserves_profile_version_and_rule_provenance(monkeypatch):
    from dataclasses import replace
    from pathlib import Path

    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
    from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands

    root = Path(__file__).resolve().parents[1]
    path = root / "regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt"
    hands = PokerStars(config=Configuration.Config(file=str(root / "HUD_config.xml.example")),
                       in_path=str(path), autostart=True).getProcessedHands()
    hand = next(h for h in hands if str(h.handid) == "35839001292")
    profile = resolve_fixed_limit_profile(hand)
    assert profile is not None
    profile = replace(profile, version="synthetic-profile-version", provenance="synthetic-profile-source")
    original = FixedLimitProfile.rules_for_street

    def collect():
        report = analyze_draw_advantage_hands({81: hand}, rule_profile_for_hand=lambda _: profile)
        return [r for r in report.decision_ledger if r["draw_number"] == 2 and r["action_no"] in (23, 24)]

    def substituted(self, street, **kwargs):
        rules = original(self, street, **kwargs)
        return replace(rules, rule_provenance="mutant-second-draw") if street == 2 and rules else rules

    baseline = collect()
    assert [r["action_no"] for r in baseline] == [23] * 7 + [24] * 7
    assert {r["rule_version"] for r in baseline} == {profile.version}
    source = f"{profile.version}; {profile.provenance}"
    assert {r["rule_provenance"] for r in baseline} == {source}
    with monkeypatch.context() as scoped:
        scoped.setattr(FixedLimitProfile, "rules_for_street", substituted)
        mutated = collect()
    assert [r["action_no"] for r in mutated] == [23] * 7 + [24] * 7
    assert {r["rule_version"] for r in mutated} == {profile.version}
    assert {r["rule_provenance"] for r in mutated} == {"mutant-second-draw"}
    assert all({**a, "rule_provenance": b["rule_provenance"]} == b for a, b in zip(baseline, mutated, strict=True))
    assert collect() == baseline
