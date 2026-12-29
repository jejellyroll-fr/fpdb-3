"""Executable, privacy-safe statistical invariants for corpus samples.

Each rule applies only to event counters whose numerator is a subset of its
opportunity counter. Multi-action totals, estimates and ranges are deliberately
excluded from this registry.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from numbers import Integral, Real
from typing import Any


@dataclass(frozen=True)
class Invariant:
    name: str
    done: str
    eligible: str


# Open Limp and GP Limp both use the persisted positive-call opportunity count.
# RFI remains a separate raise-eligibility metric; an all-in call can be a
# valid Open Limp without a raise opportunity.
INVARIANTS = (
    Invariant("vpip", "street0VPI", "street0VPIChance"),
    Invariant("pfr", "street0Aggr", "street0AggrChance"),
    Invariant("rfi", "raisedFirstIn", "raiseFirstInChance"),
    Invariant("steal", "stealDone", "stealChance"),
    Invariant("open_limp", "street0OpenLimp", "street0OpenLimpChance"),
    Invariant("gp_limp", "cnt_gp_limp", "street0OpenLimpChance"),
    Invariant("three_bet", "street0_3BDone", "street0_3BChance"),
    Invariant("four_bet", "street0_4BDone", "street0_4BChance"),
    Invariant("squeeze", "street0_SqueezeDone", "street0_SqueezeChance"),
)

HANDSPLAYER_INVARIANTS = (
    ("vpip", "street0VPI", "street0VPIChance"),
    ("pfr", "street0Aggr", "street0AggrChance"),
    ("rfi", "raisedFirstIn", "raiseFirstInChance"),
    ("steal", "stealDone", "stealChance"),
    ("open_limp", "street0OpenLimp", "street0OpenLimpChance"),
    ("gp_limp", "cnt_gp_limp", "street0OpenLimpChance"),
    ("three_bet", "street0_3BDone", "street0_3BChance"),
    ("four_bet", "street0_4BDone", "street0_4BChance"),
    ("squeeze", "street0_SqueezeDone", "street0_SqueezeChance"),
)

ATTRIBUTION_INVARIANTS = (
    ("vpip", "street0VPI", "street0VPIChance", "street0VPI", "street0VPIChance"),
    ("pfr", "street0Aggr", "street0AggrChance", "street0Aggr", "street0AggrChance"),
    ("rfi", "raisedFirstIn", "raiseFirstInChance", "raisedFirstIn", "raiseFirstInChance"),
    ("steal", "stealDone", "stealChance", "stealDone", "stealChance"),
    ("open_limp", "street0OpenLimp", "street0OpenLimpChance", "street0OpenLimp", "street0OpenLimpChance"),
    ("gp_limp", "cnt_gp_limp", "street0OpenLimpChance", "cnt_gp_limp", "street0OpenLimpChance"),
    ("three_bet", "street0_3BDone", "street0_3BChance", "street0_3BDone", "street0_3BChance"),
    ("four_bet", "street0_4BDone", "street0_4BChance", "street0_4BDone", "street0_4BChance"),
    ("squeeze", "street0_SqueezeDone", "street0_SqueezeChance", "street0_SqueezeDone", "street0_SqueezeChance"),
)


@dataclass(frozen=True)
class Finding:
    row_id: str
    invariant: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"id": self.row_id, "invariant": self.invariant, "reason": self.reason}


def validate_rows(rows: Iterable[Mapping[str, Any]], invariants=INVARIANTS) -> list[Finding]:
    """Return row-level contradictions without exposing player or hand IDs.

    Callers provide a stable, anonymized row id. Null/unknown values are not
    treated as zero; zero opportunities with zero events are valid no-data.
    """
    findings: list[Finding] = []
    for index, row in enumerate(rows):
        row_id = str(row.get("id", index))
        for rule in invariants:
            done, eligible = row.get(rule.done), row.get(rule.eligible)
            done_reason, eligible_reason = _counter_reason(done), _counter_reason(eligible)
            if done_reason:
                findings.append(Finding(row_id, rule.name, done_reason))
            if eligible_reason:
                findings.append(Finding(row_id, rule.name, eligible_reason))
            done_value, eligible_value = _integer_counter(done), _integer_counter(eligible)
            if done_reason or eligible_reason or done_value is None:
                continue
            if eligible_value is None:
                if done_value > 0:
                    findings.append(Finding(row_id, rule.name, "missing_eligible"))
            elif done_value > eligible_value:
                findings.append(Finding(row_id, rule.name, "done_exceeds_eligible"))
    return findings


def _counter_reason(value: Any) -> str | None:
    if value is None:
        return None
    parsed = _integer_counter(value)
    if parsed is None:
        return "non_integer_counter"
    return "negative_counter" if parsed < 0 else None


def _integer_counter(value: Any) -> int | None:
    """Accept only genuine integral numeric values; never coerce strings."""
    if isinstance(value, bool):
        return None
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real) and math.isfinite(value) and value % 1 == 0:
        return int(math.trunc(value))
    return None


def compare_attribution(detail_rows, cache_rows, mappings=ATTRIBUTION_INVARIANTS):
    """Detect missing or duplicate aggregate counter attribution by player.

    `detail_rows` and `cache_rows` use anonymous ``id`` fields and a private
    ``group`` key supplied by the caller (normally playerId). Output never
    includes that group key. A delta greater than zero means an event was
    omitted; a negative delta means it was attributed more than once.
    """
    # Each metric reads the same rows. Accept one-shot iterators as well as
    # sequences without silently consuming the input after the first metric.
    detail_rows, cache_rows = tuple(detail_rows), tuple(cache_rows)
    findings: list[Finding] = []
    for mapping in mappings:
        metric, detail_done, detail_eligible, cache_done, cache_eligible = _attribution_mapping(mapping)
        for suffix, detail_column, cache_column in (
            ("", detail_done, cache_done),
            ("_opportunity", detail_eligible, cache_eligible),
        ):
            name = metric + suffix
            detail_totals, detail_unknown, detail_invalid = _attribution_totals(detail_rows, detail_column, name, findings)
            cache_totals, cache_unknown, cache_invalid = _attribution_totals(cache_rows, cache_column, name, findings)
            unresolved = detail_unknown | cache_unknown | detail_invalid | cache_invalid
            groups = set(detail_totals) | set(cache_totals) | unresolved
            for ordinal, group in enumerate(sorted(groups, key=str), 1):
                if group in detail_unknown:
                    findings.append(Finding(str(ordinal), name, "unavailable_detail_counter"))
                if group in cache_unknown:
                    findings.append(Finding(str(ordinal), name, "unavailable_cache_counter"))
                # Partial sums cannot establish a missing or duplicate event.
                if group in unresolved:
                    continue
                delta = detail_totals.get(group, 0) - cache_totals.get(group, 0)
                if delta:
                    reason = "missing_attribution" if delta > 0 else "duplicate_attribution"
                    findings.append(Finding(str(ordinal), name, reason))
    return findings


def _attribution_mapping(mapping):
    if len(mapping) == 3:
        metric, done, eligible = mapping
        return metric, done, eligible, done, eligible
    return mapping


def _attribution_totals(rows, column, metric, findings):
    totals: dict[Any, int] = {}
    unknown, invalid = set(), set()
    for row in rows:
        group, value = row.get("group"), row.get(column)
        if group is None:
            continue
        if value is None:
            unknown.add(group)
            continue
        parsed = _integer_counter(value)
        if parsed is None or parsed < 0:
            reason = "non_integer_counter" if parsed is None else "negative_counter"
            findings.append(Finding(str(row.get("id", "unknown")), metric, reason))
            invalid.add(group)
            continue
        totals[group] = totals.get(group, 0) + parsed
    return totals, unknown, invalid
