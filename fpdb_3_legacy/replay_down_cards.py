"""Which of a stud player's cards are dealt face down, so the replayer can tell them from the up cards (#1013).

A stud hand is dealt in the order the replayer lists a seat's cards: the down
cards first, then the up cards, then, in seven-card games, a last down card.
Drawing the down cards a little lower, and tinted, makes a board of seven cards
readable at a glance: the four in the middle are the ones every opponent saw.
"""

from __future__ import annotations

from typing import Final

SEVEN_CARD_DOWN_SLOTS: Final = frozenset({0, 1, 6})  # the two hole cards and the seventh street
FIVE_CARD_DOWN_SLOTS: Final = frozenset({0})  # the hole card

DOWN_CARD_DROP: Final = 0.13  # of the card's height
DOWN_CARD_TINT: Final = (10, 14, 20, 48)  # red, green, blue, alpha


def down_card_slots(base: str | None, category: str | None) -> frozenset[int]:
    """The positions of the face-down cards in a stud player's cards; empty for any other game."""
    if base != "stud":
        return frozenset()
    return FIVE_CARD_DOWN_SLOTS if category == "5_studhi" else SEVEN_CARD_DOWN_SLOTS
