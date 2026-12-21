"""Executable, privacy-safe statistical invariants for corpus samples.

Each rule applies only to event counters whose numerator is a subset of its
opportunity counter. Multi-action totals, estimates and ranges are deliberately
excluded from this registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class Invariant:
    name: str
    done: str
    eligible: str


# Keep the stored source of each opportunity explicit. In particular open
# limp uses street0OpenLimpChance in HudCache; the HandsPlayers equivalent is
# raiseFirstInChance.
INVARIANTS = (
    Invariant("vpip", "street0VPI", "street0VPIChance"),
    Invariant("pfr", "street0Aggr", "street0AggrChance"),
    Invariant("rfi", "raisedFirstIn", "raiseFirstInChance"),
    Invariant("steal", "stealDone", "stealChance"),
    Invariant("open_limp", "street0OpenLimp", "street0OpenLimpChance"),
    Invariant("gp_limp", "cnt_gp_limp", "cnt_gp_open_opp"),
    Invariant("three_bet", "street0_3BDone", "street0_3BChance"),
    Invariant("four_bet", "street0_4BDone", "street0_4BChance"),
    Invariant("squeeze", "street0_SqueezeDone", "street0_SqueezeChance"),
)

HANDSPLAYER_INVARIANTS = (
    ("vpip", "street0VPI", "street0VPIChance"),
    ("pfr", "street0Aggr", "street0AggrChance"),
    ("rfi", "raisedFirstIn", "raiseFirstInChance"),
    ("steal", "stealDone", "stealChance"),
    ("open_limp", "street0OpenLimp", "raiseFirstInChance"),
    ("gp_limp", "cnt_gp_limp", "cnt_gp_open_opp"),
    ("three_bet", "street0_3BDone", "street0_3BChance"),
    ("four_bet", "street0_4BDone", "street0_4BChance"),
    ("squeeze", "street0_SqueezeDone", "street0_SqueezeChance"),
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
            if done is None or eligible is None:
                continue
            try:
                done, eligible = int(done), int(eligible)
            except (TypeError, ValueError):
                findings.append(Finding(row_id, rule.name, "non_integer_counter"))
                continue
            if done < 0 or eligible < 0:
                findings.append(Finding(row_id, rule.name, "negative_counter"))
            elif done > eligible:
                findings.append(Finding(row_id, rule.name, "done_exceeds_eligible"))
    return findings


def compare_attribution(detail_rows, cache_rows, mappings=HANDSPLAYER_INVARIANTS):
    """Detect missing or duplicate aggregate counter attribution by player.

    `detail_rows` and `cache_rows` use anonymous ``id`` fields and a private
    ``group`` key supplied by the caller (normally playerId). Output never
    includes that group key. A delta greater than zero means an event was
    omitted; a negative delta means it was attributed more than once.
    """
    findings = []
    for metric, done, _eligible in mappings:
        detail_totals, cache_totals = {}, {}
        for rows, totals in ((detail_rows, detail_totals), (cache_rows, cache_totals)):
            for row in rows:
                group = row.get("group")
                value = row.get(done)
                if group is not None and value is not None:
                    totals[group] = totals.get(group, 0) + int(value)
        for ordinal, group in enumerate(sorted(set(detail_totals) | set(cache_totals), key=str), 1):
            delta = detail_totals.get(group, 0) - cache_totals.get(group, 0)
            if delta:
                reason = "missing_attribution" if delta > 0 else "duplicate_attribution"
                findings.append(Finding(str(ordinal), metric, reason))
    return findings

