"""What a point-in-time population can say, and what it cannot (#985).

The inventory has two fact families, and the difference is a fact about the
stored data, not a preference:

* **Manual** stats (:data:`MANUAL_STATS`) are rates and totals computed from
  ``HandsPlayers`` alone. They are the same numerator/denominator column pairs
  ``HudCache`` is a daily rollup of, and the aggregated HUD query sums
  (``sum(hc.street0VPI) / sum(hc.street0VPIChance)``, ...) -- the formula is
  reused, not re-derived, so a HUD value and a point-in-time value of the same
  stat differ only in the population they were counted over. They answer for a
  player whose hands were imported without an action stream, which is the normal
  case for a database that predates the analytics tables.
* **Contextual** stats are the declarative definitions of the installed registry
  (#306, including the user's packs, #403) that resolve to a single number. They
  run through the query engine (#297), so a HUD value and the same definition in
  a report are the same number by construction. They need ``HandsActions`` /
  ``HandsSituations`` rows to exist *and* to be current: a subsystem the
  lifecycle (#305) reports stale is not shown as a number.

A stat this module cannot compute is reported :data:`UNSUPPORTED` -- never as a
zero, which would read as "this player never did it". :data:`MISSING` is "the
population holds no such opportunity" and :data:`STALE` is "the stored rows were
derived by other rules". All three are returned with a reason a caller can show.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from .analytics_definitions import DefinitionRegistry, StatDefinition, get_registry

# -- availability (#305) ----------------------------------------------------

#: A real value, over the population it was taken on.
AVAILABLE: Final = "available"
#: The population holds no such opportunity: no value, not a zero.
MISSING: Final = "missing"
#: The rows behind the stat were derived by other rules and must be rebuilt.
STALE: Final = "stale"
#: Nothing computes this stat over this population: it is not shown as a zero.
UNSUPPORTED: Final = "unsupported"

# -- fact families ----------------------------------------------------------

#: ``HandsPlayers``: available even when the action stream was never saved.
FACTS_MANUAL: Final = "HandsPlayers"
#: ``HandsActions``/``HandsSituations``: needs the analytics rows to be current.
FACTS_CONTEXT: Final = "HandsActions"

# -- units ------------------------------------------------------------------

UNIT_BP: Final = "bp"
UNIT_COUNT: Final = "count"
UNIT_CENTS: Final = "cents"

#: Basis points in a whole, for the rates this module keeps in ``bp``.
_BP_PER_UNIT: Final = 10_000


# ---------------------------------------------------------------------------
# The manual family.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ManualStatSpec:
    """One stat computed from ``HandsPlayers`` alone.

    ``numerator``/``sample`` are SQL aggregates over the ``hp`` alias, and they
    are the column pairs ``HudCache`` rolls up per day and the aggregated HUD
    query sums -- the vocabulary is the cache's own, so the same rate is
    computed the same way on both paths. ``sample`` is not optional: a rate
    without the number of chances behind it is the one thing this module refuses
    to print.
    """

    name: str
    label: str
    numerator: str
    sample: str
    unit: str = UNIT_BP


#: The HUD stats a point-in-time population can state from ``HandsPlayers``.
MANUAL_STATS: Final[dict[str, ManualStatSpec]] = {
    spec.name: spec
    for spec in (
        ManualStatSpec("hands", "Hands", "COUNT(DISTINCT hp.handId)", "COUNT(DISTINCT hp.handId)", UNIT_COUNT),
        ManualStatSpec("vpip", "VPIP", "SUM(hp.street0VPI)", "SUM(hp.street0VPIChance)"),
        ManualStatSpec("pfr", "PFR", "SUM(hp.street0Aggr)", "SUM(hp.street0AggrChance)"),
        ManualStatSpec("three_bet", "3-bet", "SUM(hp.street0_3BDone)", "SUM(hp.street0_3BChance)"),
        ManualStatSpec(
            "fold_to_three_bet",
            "Fold to 3-bet",
            "SUM(hp.street0_FoldTo3BDone)",
            "SUM(hp.street0_FoldTo3BChance)",
        ),
        ManualStatSpec("cbet_flop", "Flop c-bet", "SUM(hp.street1CBDone)", "SUM(hp.street1CBChance)"),
        ManualStatSpec(
            "fold_to_cbet_flop",
            "Fold to flop c-bet",
            "SUM(hp.foldToStreet1CBDone)",
            "SUM(hp.foldToStreet1CBChance)",
        ),
        ManualStatSpec("saw_flop", "Saw flop", "SUM(hp.street1Seen)", "COUNT(DISTINCT hp.handId)"),
        ManualStatSpec("wtsd", "Went to showdown", "SUM(hp.sawShowdown)", "SUM(hp.street1Seen)"),
        ManualStatSpec("won_at_showdown", "Won at showdown", "SUM(hp.wonAtSD)", "SUM(hp.sawShowdown)"),
        ManualStatSpec(
            "profit",
            "Profit",
            "SUM(hp.totalProfit)",
            "COUNT(DISTINCT hp.handId)",
            UNIT_CENTS,
        ),
        ManualStatSpec(
            "all_in_ev",
            "All-in EV",
            "SUM(hp.allInEV)",
            "COUNT(DISTINCT hp.handId)",
            UNIT_CENTS,
        ),
    )
}


# ---------------------------------------------------------------------------
# The inventory.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StatEntry:
    """One line of the inventory: what it is, where it reads, how to show it."""

    name: str
    label: str
    family: str
    unit: str
    definition: StatDefinition | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "family": self.family,
            "unit": self.unit,
        }


def context_entry(definition: StatDefinition) -> StatEntry:
    """The inventory line of one declarative definition.

    The unit follows the definition's own display format, because a count
    definition and a frequency definition are not the same kind of number and a
    reader that prints one as the other is off by a factor of 10 000.
    """
    unit = UNIT_BP if definition.display.fmt == "percentage" else UNIT_COUNT
    return StatEntry(definition.name, definition.name, FACTS_CONTEXT, unit, definition)


#: The inventory line of every manual stat, so a value and its name never drift.
MANUAL_ENTRIES: Final[dict[str, StatEntry]] = {
    spec.name: StatEntry(spec.name, spec.label, FACTS_MANUAL, spec.unit) for spec in MANUAL_STATS.values()
}


def inventory(registry: DefinitionRegistry | None = None) -> tuple[StatEntry, ...]:
    """Every stat this module knows how to compute, from both fact families.

    The manual half is fixed; the contextual half is whatever the installed
    definition registry holds (#306), including the user's stat packs (#403), so
    a definition added later becomes a point-in-time stat without touching this
    module. A grouped definition is listed as well -- a HUD cell asks for one
    number, and saying so is better than hiding it from the inventory.
    """
    entries = list(MANUAL_ENTRIES.values())
    definitions = registry if registry is not None else get_registry()
    # A definition that computes a stat the manual family already answers --
    # ``fold_to_cbet_flop`` is one -- is not listed twice: a HUD cell shows one
    # number, and the manual family is the one that still answers when the action
    # rows were never written. The definition stays reachable through the engine
    # (``resolve_query``), which is what the cross-check in the tests reads.
    entries.extend(
        context_entry(definition)
        for definition in definitions.all()
        if definition.name not in MANUAL_STATS
    )
    return tuple(entries)


def unsupported_reason(definition: StatDefinition) -> str:
    """Why a definition cannot be a single point-in-time value, if it cannot."""
    if definition.group_by:
        return f"the definition groups by {', '.join(definition.group_by)}; a HUD cell needs one number"
    return ""


# ---------------------------------------------------------------------------
# One value.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StatReading:
    """One stat of one seat: its value, its sample, and why it may be absent.

    ``value`` is in the entry's unit -- basis points for a rate, cents for money,
    a count for a count -- and is ``None`` whenever ``availability`` is not
    :data:`AVAILABLE`. A caller that prints ``value or 0`` reintroduces exactly
    the bug this field exists to prevent.
    """

    entry: StatEntry
    value: float | None
    sample: float | None
    availability: str = AVAILABLE
    reason: str = ""

    @property
    def name(self) -> str:
        """The stat's name, as a HUD cell asks for it."""
        return self.entry.name

    @property
    def label(self) -> str:
        """The stat's label, as a HUD panel prints it."""
        return self.entry.label

    @property
    def family(self) -> str:
        """Which stored facts the value was counted from."""
        return self.entry.family

    @property
    def unit(self) -> str:
        """What ``value`` is expressed in."""
        return self.entry.unit

    @property
    def available(self) -> bool:
        """Whether ``value`` is a real number over a non-empty sample."""
        return self.availability == AVAILABLE and self.value is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "value": self.value,
            "sample": self.sample,
            "unit": self.unit,
            "availability": self.availability,
            "reason": self.reason,
            "family": self.family,
        }


# ---------------------------------------------------------------------------
# Reading one value out of one row.
# ---------------------------------------------------------------------------


def rate_in_bp(value: float | None, sample: float | None) -> float | None:
    """A rate in basis points, or ``None`` when there is nothing to divide.

    Floored, not rounded: ``analytics_query.run_query`` computes a frequency as
    ``actions * 10000 // opportunities``, so the manual family has to use the
    same convention or the two would differ by a basis point for the same stat
    -- one number to the reader, two formulas underneath.
    """
    if not sample or value is None:
        return None
    return float(int(float(value) * _BP_PER_UNIT) // int(float(sample)))


def manual_value(spec: ManualStatSpec, row: dict[str, Any]) -> StatReading:
    """One manual stat of one population row: the value, or why there is none."""
    entry = MANUAL_ENTRIES[spec.name]
    numerator = row.get(f"numerator_{spec.name}")
    sample = row.get(f"sample_{spec.name}")
    population_hands = row.get("population_hands") or 0
    if not population_hands:
        return StatReading(
            entry,
            None,
            None,
            availability=MISSING,
            reason="no hand of this population started before the cutoff",
        )
    if spec.unit == UNIT_BP:
        value = rate_in_bp(numerator, sample)
        if value is None:
            return StatReading(
                entry,
                None,
                float(sample or 0),
                availability=MISSING,
                reason="no opportunity for this stat in the population",
            )
        return StatReading(entry, value, float(sample or 0))
    return StatReading(entry, float(numerator or 0), float(sample or 0))


def context_value(
    definition: StatDefinition,
    row: Any,
    *,
    stale: tuple[str, ...],
    decisions: int,
) -> StatReading:
    """One definition's value for one seat, or the reason it has none."""
    entry = context_entry(definition)
    if stale:
        return StatReading(
            entry,
            None,
            None,
            availability=STALE,
            reason=f"stale derived rows: {', '.join(stale)}; rebuild before reading them",
        )
    if not decisions:
        return StatReading(
            entry,
            None,
            None,
            availability=MISSING,
            reason="no decision row of this population before the cutoff",
        )
    if row is None or not row.opportunities:
        return StatReading(
            entry,
            None,
            None,
            availability=MISSING,
            reason="no opportunity for this definition in the population",
        )
    value = row.frequency_bp if row.frequency_bp is not None else row.value
    return StatReading(entry, None if value is None else float(value), float(row.opportunities))


def unsupported_reading(entry: StatEntry, reason: str) -> StatReading:
    """A stat the inventory lists but cannot answer, with the reason why."""
    return StatReading(entry, None, None, availability=UNSUPPORTED, reason=reason)


__all__ = [
    "AVAILABLE",
    "FACTS_CONTEXT",
    "FACTS_MANUAL",
    "MANUAL_ENTRIES",
    "MANUAL_STATS",
    "MISSING",
    "STALE",
    "UNIT_BP",
    "UNIT_CENTS",
    "UNIT_COUNT",
    "UNSUPPORTED",
    "ManualStatSpec",
    "StatEntry",
    "StatReading",
    "context_entry",
    "context_value",
    "inventory",
    "manual_value",
    "rate_in_bp",
    "unsupported_reason",
]
