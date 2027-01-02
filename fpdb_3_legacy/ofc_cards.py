"""Card notation shared by OFC capture and corpus tools."""

CARD_DOMAIN = frozenset(rank + suit for rank in "23456789TJQKA" for suit in "cdhs")


def canonical_card(card: str) -> str:
    """Translate the native ten spelling to the shared card notation."""
    return "T" + card[2:] if card.startswith("10") else card
