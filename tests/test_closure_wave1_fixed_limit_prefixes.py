"""Verify the independent Draw cohort against actual fixed-limit action prefixes."""

from decimal import Decimal

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules
from tests.test_closure_wave1_draw_ledger import _context, _raise_rows


def _prefix(kind):
    # The policy is synthetic and fixed before the response is assigned.
    rules = FixedLimitRules(
        Decimal("1"),
        1 if kind == "cap" else None if kind == "missing" else 4,
        all_in_full_bet_fraction=Decimal("0.5"),
        partial_all_in_counts_toward_cap=False,
        cumulative_short_all_ins=False,
        rule_provenance="synthetic-prefix-v1",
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
        opponent = "Short" if kind == "no_reopening" else "V"
        context = _context(2000 + index, "Hero", 20, 0, {opponent: 1},
                           can_raise=right.can_raise, reason=right.reason)
        context.facing_action = "raises" if kind == "no_reopening" else "bets"
        context.to_call = right.to_call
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
