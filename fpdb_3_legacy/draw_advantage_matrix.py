"""Pure exact-card-count comparison for Triple Draw opponent matrices.

Pairwise matrix cells and whole-player-decision categories are deliberately
separate: one hero decision may produce several pair cells, but contributes
exactly one observation to a decision-level rate.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

MAX_EXCHANGE_COUNT = 5  # Legacy 5-card default; callers should pass the variant.
MAX_EXCHANGE_BY_VARIANT = {
    "27_td": 5,
    "a5_td": 5,
    "27_1draw": 5,
    "27_3draw": 5,
    "a5_1draw": 5,
    "a5_3draw": 5,
    "fivedraw": 5,
    "badugi": 4,
    "badacey": 5,
    "badeucey": 5,
}


class PairOutcome(StrEnum):
    HERO_FEWER = "hero_fewer"
    EQUAL = "equal"
    HERO_MORE = "hero_more"
    UNKNOWN = "unknown"


class MultiwayOutcome(StrEnum):
    STRICTLY_FEWER = "strictly_fewer_than_all"
    STRICTLY_MORE = "strictly_more_than_all"
    ALL_EQUAL = "equal_to_all"
    PARTIAL_TIE_BETTER = "partial_tie_and_fewer_than_rest"
    PARTIAL_TIE_WORSE = "partial_tie_and_more_than_rest"
    MIXED = "mixed_better_and_worse"
    UNKNOWN = "unknown"
    NO_OPPONENTS = "no_opponents"


@dataclass(frozen=True)
class PairCell:
    """One hero-vs-opponent matrix cell, never a global decision count."""

    opponent_id: str
    hero_count: int | None
    opponent_count: int | None
    outcome: PairOutcome


@dataclass(frozen=True)
class DecisionComparison:
    """A single canonical hero decision and its exact opponent observations."""

    decision_id: Hashable
    hero_count: int | None
    opponent_counts: Mapping[str, int | None]
    variant: str


PAIR_LABELS: dict[PairOutcome, dict[str, str]] = {
    PairOutcome.HERO_FEWER: {"en": "Hero drew fewer", "fr": "Héros a échangé moins"},
    PairOutcome.EQUAL: {"en": "Equal exchange count", "fr": "Nombre échangé égal"},
    PairOutcome.HERO_MORE: {"en": "Hero drew more", "fr": "Héros a échangé plus"},
    PairOutcome.UNKNOWN: {"en": "Unknown", "fr": "Inconnu"},
}

MULTIWAY_LABELS: dict[MultiwayOutcome, dict[str, str]] = {
    MultiwayOutcome.STRICTLY_FEWER: {"en": "Fewer than every opponent", "fr": "Moins que tous les adversaires"},
    MultiwayOutcome.STRICTLY_MORE: {"en": "More than every opponent", "fr": "Plus que tous les adversaires"},
    MultiwayOutcome.ALL_EQUAL: {"en": "Equal to every opponent", "fr": "Égal à tous les adversaires"},
    MultiwayOutcome.PARTIAL_TIE_BETTER: {
        "en": "Tied with some, fewer than the rest",
        "fr": "Égal à certains, moins que les autres",
    },
    MultiwayOutcome.PARTIAL_TIE_WORSE: {
        "en": "Tied with some, more than the rest",
        "fr": "Égal à certains, plus que les autres",
    },
    MultiwayOutcome.MIXED: {
        "en": "Fewer than some and more than others",
        "fr": "Moins que certains et plus que d'autres",
    },
    MultiwayOutcome.UNKNOWN: {"en": "Unknown", "fr": "Inconnu"},
    MultiwayOutcome.NO_OPPONENTS: {"en": "No opponents", "fr": "Aucun adversaire"},
}


def _known_count(value: object, variant: str) -> bool:
    max_count = MAX_EXCHANGE_BY_VARIANT.get(variant)
    return (
        max_count is not None
        and isinstance(value, int)
        and not isinstance(value, bool)
        and 0 <= value <= max_count
    )


def display_exchange_group(count: int | None, variant: str) -> str | None:
    """Return PAT/D1/D2/D3+ for display; exact comparisons never use this bucket."""
    if not _known_count(count, variant):
        return None
    if count == 0:
        return "PAT"
    if count == 1:
        return "D1"
    if count == 2:
        return "D2"
    return "D3+"


def compare_pair(hero_count: int | None, opponent_count: int | None, variant: str) -> PairOutcome:
    """Compare exact, same-round exchange counts; missing/invalid is UNKNOWN."""
    if hero_count is None or opponent_count is None:
        return PairOutcome.UNKNOWN
    if not _known_count(hero_count, variant) or not _known_count(opponent_count, variant):
        return PairOutcome.UNKNOWN
    if hero_count < opponent_count:
        return PairOutcome.HERO_FEWER
    if hero_count > opponent_count:
        return PairOutcome.HERO_MORE
    return PairOutcome.EQUAL


def pairwise_matrix_cells(
    hero_count: int | None, opponent_counts: Mapping[str, int | None], variant: str
) -> tuple[PairCell, ...]:
    """Return one stable matrix cell per opponent, including UNKNOWN cells."""
    return tuple(
        PairCell(
            opponent_id,
            hero_count,
            opponent_counts[opponent_id],
            compare_pair(hero_count, opponent_counts[opponent_id], variant),
        )
        for opponent_id in sorted(opponent_counts)
    )


def classify_multiway(
    hero_count: int | None, opponent_counts: Mapping[str, int | None], variant: str
) -> MultiwayOutcome:
    """Classify one hero decision against all opponents using exact counts.

    Any unknown or malformed opponent count makes the whole comparison
    UNKNOWN. Unknown opponents never imply advantage or disappear from the
    population.
    """
    if not opponent_counts:
        return MultiwayOutcome.NO_OPPONENTS
    if not _known_count(hero_count, variant) or any(
        not _known_count(count, variant) for count in opponent_counts.values()
    ):
        return MultiwayOutcome.UNKNOWN

    outcomes = tuple(compare_pair(hero_count, count, variant) for count in opponent_counts.values())
    fewer = PairOutcome.HERO_FEWER in outcomes
    more = PairOutcome.HERO_MORE in outcomes
    equal = PairOutcome.EQUAL in outcomes

    outcomes_by_condition = (
        (fewer and more, MultiwayOutcome.MIXED),
        (fewer and equal, MultiwayOutcome.PARTIAL_TIE_BETTER),
        (more and equal, MultiwayOutcome.PARTIAL_TIE_WORSE),
        (fewer, MultiwayOutcome.STRICTLY_FEWER),
        (more, MultiwayOutcome.STRICTLY_MORE),
        (True, MultiwayOutcome.ALL_EQUAL),
    )
    return next(outcome for matched, outcome in outcomes_by_condition if matched)


def summarize_decisions(decisions: Iterable[DecisionComparison]) -> dict[MultiwayOutcome, int]:
    """Count one category per unique canonical hero decision, not per pair.

    `decision_id` must already encode the project's canonical identity
    `(hand_id, player_id, street, street_action_index, action_no)` plus any
    variant/round scope required by the caller. Duplicate IDs are rejected so
    join fanout cannot inflate the global denominator.
    """
    counts: Counter[MultiwayOutcome] = Counter()
    seen: set[Hashable] = set()
    for decision in decisions:
        if decision.decision_id in seen:
            raise ValueError(f"duplicate decision_id: {decision.decision_id!r}")
        seen.add(decision.decision_id)
        counts[classify_multiway(decision.hero_count, decision.opponent_counts, decision.variant)] += 1
    return {outcome: counts[outcome] for outcome in MultiwayOutcome if counts[outcome]}
