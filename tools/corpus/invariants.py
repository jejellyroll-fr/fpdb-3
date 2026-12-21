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
    Invariant("vpip", "vpip", "vpipChance"),
    Invariant("pfr", "pfr", "pfrChance"),
    Invariant("rfi", "raisedFirstIn", "raiseFirstInChance"),
    Invariant("steal", "steal", "stealChance"),
    Invariant("open_limp", "street0OpenLimp", "street0OpenLimpChance"),
    Invariant("gp_limp", "cnt_gp_limp", "cnt_gp_open_opp"),
    Invariant("three_bet", "threeBet", "threeBetChance"),
    Invariant("four_bet", "fourBet", "fourBetChance"),
    Invariant("squeeze", "squeeze", "squeezeChance"),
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

