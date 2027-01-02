"""PokerStars hands at chosen stakes, cut from the Hold'em fixtures (#971)."""

from __future__ import annotations

from pathlib import Path

from tests.helpers.declared_history import add_declared_fixture

HOLDEM = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars" / "holdem"
LIMIT_NAMES = {"nl": "No Limit", "pl": "Pot Limit"}


def cash_hand(number: int, limit_type: str, small_blind: str, big_blind: str) -> str:
    """The six-max cash hand, dealt at the given blinds."""
    text = (HOLDEM / "cash_nl_6max.txt").read_text(encoding="utf-8")
    for old, new in (
        ("#1234567890", f"#{number}"),
        ("No Limit", LIMIT_NAMES[limit_type]),
        ("($0.50/$1.00 USD)", f"(${small_blind}/${big_blind} USD)"),
        ("posts small blind $0.50", f"posts small blind ${small_blind}"),
        ("posts big blind $1.00", f"posts big blind ${big_blind}"),
    ):
        text = text.replace(old, new)
    return text


def omaha_hand() -> str:
    """The Omaha Hi/Lo pot-limit hand at $0.50/$1.00."""
    return (HOLDEM / "omaha_hilo.txt").read_text(encoding="utf-8")


def tournament_hand() -> str:
    """A tournament hand at level 10/20."""
    return (HOLDEM / "tournament_ko.txt").read_text(encoding="utf-8")


def import_hands(importer, folder: Path, *hands: str) -> None:
    """Import the hands from one file in ``folder``."""
    path = folder / "stakes.txt"
    path.write_text("\n\n\n".join(hand.strip() for hand in hands) + "\n", encoding="utf-8")
    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    importer.runImport()
