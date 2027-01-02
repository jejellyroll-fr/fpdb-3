"""Known-card lowball values for unrestricted A-5 and deuce-to-seven.

Keys compare smaller first. The selected cards and rule are kept alongside the
key so a qualified eight-or-better result cannot be mistaken for this result.
"""

from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from typing import Literal

_RANKS = "23456789TJQKA"
_SHAPES = {(1, 1, 1, 1, 1): 0, (2, 1, 1, 1): 1, (2, 2, 1): 2, (3, 1, 1): 3,
           (3, 2): 6, (4, 1): 7}
_A5_CATEGORIES = ("NoPair", "OnePair", "TwoPair", "Trips", "FlHouse", "Quads")
_D27_CATEGORIES = ("NoPair", "OnePair", "TwoPair", "Trips", "Straight", "Flush", "FlHouse", "Quads", "StFlush")


@dataclass(frozen=True)
class LowballValue:
    rule: str
    key: tuple[int, ...]
    cards: tuple[str, ...]
    category: str
    revision: str = "fpdb-lowball-1"

    @property
    def value(self):
        """Pack five rank nibbles, with the category above them. Smaller is better.

        A-5 distinct lows use the same rank packing as the pinned evaluator.
        """
        value = self.key[0]
        offset = 1 if self.rule == "a5" else 2
        for rank in self.key[1:]:
            value = value * 16 + rank - offset
        return value


@dataclass(frozen=True)
class LowballEvidence:  # pylint: disable=too-many-instance-attributes  # evidence record fields
    """A low component evaluated at a specific known-card cutoff.

    `source` identifies the evidence kind (for example, room or known cards),
    not a translated display label. An absent value is never a loss or a
    non-qualifying eight-or-better result. These rules are unrestricted.
    """

    variant: str
    rule: str
    cutoff: int
    component_id: str
    source: str
    status: Literal["known", "missing", "unsupported", "invalid"]
    reason: str | None
    result: LowballValue | None
    revision: str = "fpdb-lowball-1"
    engine: str = "fpdb"
    qualifier: str = "not_required"


def evaluate_lowball_evidence(
    cards, rule, *, variant: str, cutoff: int, component_id: str, source: str
) -> LowballEvidence:
    """Describe the evidence used for an unrestricted low, including failures."""
    status: Literal["known", "missing", "unsupported", "invalid"]
    reason: str | None
    if rule not in {"a5", "27"}:
        status, reason, result = "unsupported", "unsupported_rule", None
    elif cards is None or len(cards) < 5 or "0x" in cards:
        status, reason, result = "missing", "incomplete_cards", None
    else:
        result = evaluate_lowball(cards, rule)
        status, reason = ("known", None) if result is not None else ("invalid", "invalid_cards")
    return LowballEvidence(
        variant, rule, cutoff, component_id, source, status, reason, result,
        qualifier="unknown" if status == "unsupported" else "not_required",
    )


def _five(cards, rule):
    ranks = [1 if rule == "a5" and card[0] == "A" else _RANKS.index(card[0]) + 2 for card in cards]
    counts = Counter(ranks)
    shape = tuple(sorted(counts.values(), reverse=True))
    category = _SHAPES[shape]
    if rule == "a5":
        if shape == (3, 2):
            category = 4
        elif shape == (4, 1):
            category = 5
        label = _A5_CATEGORIES[category]
    else:
        straight = len(counts) == 5 and max(ranks) - min(ranks) == 4
        flush = len({card[1] for card in cards}) == 1
        if straight or flush:
            category = max(category, 8 if straight and flush else 4 if straight else 5)
        label = _D27_CATEGORIES[category]
    ordered = tuple(sorted(cards, key=lambda card: (counts[1 if rule == "a5" and card[0] == "A"
                                                     else _RANKS.index(card[0]) + 2],
                                                    1 if rule == "a5" and card[0] == "A"
                                                    else _RANKS.index(card[0]) + 2), reverse=True))
    ordered_ranks = tuple(sorted(ranks, key=lambda rank: (counts[rank], rank), reverse=True))
    return LowballValue(rule, (category, *ordered_ranks), ordered, label)


def evaluate_lowball(cards, rule):
    """Return the best five known cards, or None for incomplete/invalid evidence."""
    if rule not in {"a5", "27"} or not 5 <= len(cards) <= 7:
        return None
    if any(not isinstance(card, str) or len(card) != 2 or card[0] not in _RANKS or card[1] not in "cdhs"
           for card in cards) or len(set(cards)) != len(cards):
        return None
    return min((_five(subset, rule) for subset in combinations(cards, 5)), key=lambda result: result.key)


def stud_lowball_showdown(cards, variant):
    """Return a displayable value only for a complete seven-card lowball reveal."""
    rule = {"27_razz": "27", "razz": "a5"}.get(variant)
    if rule is None or cards is None or len(cards) != 7:
        return None
    evidence = evaluate_lowball_evidence(
        cards, rule, variant=variant, cutoff=7, component_id="low", source="known_cards",
    )
    return evidence if evidence.status == "known" else None
