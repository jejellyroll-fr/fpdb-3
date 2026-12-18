"""Bovada uncalled returns and marker-less street splitting (#1213).

Three parser bugs, found by the corpus runner's round-trip stage:

- "Return uncalled portion of bet $X" lines were ignored, so the raiser's
  committed stayed gross, his final stack was short by the return, and every
  net statistic overcharged him for a bet nobody called;
- histories without *** FLOP/TURN/RIVER *** markers dealt the board as
  "Card dealt to table [..]" lines, so every action landed in PREFLOP and the
  street-aware raise math mis-computed its increments;
- the positional section mapping filed a hand's post-SUMMARY text under the
  next un-dealt street whenever the hand ended before the river.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.BovadaToFpdb import Bovada
from fpdb_3_legacy.Configuration import Config

ZONE_FILE = Path("tests/fixtures/hands/bovada/zone_poker.txt")
OLD_FILE = Path("regression-test-files/cash/Bovada/Flop/LHE-USD-8-16-201204.old.format.txt")


def _hand(path: Path, handid: str):
    parser = Bovada(config=Config(), in_path=str(path), autostart=True)
    for hand in parser.getProcessedHands():
        if hand.handid == handid:
            return hand
    raise AssertionError(f"hand {handid} not found in {path}")


def test_the_explicit_uncalled_return_is_booked() -> None:
    """Zone Poker prints "Return uncalled portion of bet $0.50"; book it."""
    hand = _hand(ZONE_FILE, "4101247693")

    # Hero raised to 0.75 over a 0.25 big blind; 0.50 comes back, 0.25 stays.
    assert hand.pot.returned == {"Hero": Decimal("0.50")}
    assert hand.pot.committed["Hero"] == Decimal("0.25")
    assert hand.totalpot == Decimal("0.60")
    hand.calculate_net_collected()
    assert hand.net_collected["Hero"] == Decimal("0.35")


def test_markerless_history_splits_its_streets_on_the_deal_lines() -> None:
    """The old format deals the board as "Card dealt to table [..]" lines."""
    hand = _hand(OLD_FILE, "2596779004")

    # Preflop: Dealer raises to 16, Big Blind calls. Flop: both check.
    # Turn: Big Blind bets 16, Dealer raises to 32, Big Blind folds and
    # Dealer's uncalled 16 comes back.
    assert [a[1] for a in hand.actions["PREFLOP"]] == ["folds", "folds", "raises", "folds", "calls"]
    assert [a[1] for a in hand.actions["FLOP"]] == ["checks", "checks"]
    assert [a[1] for a in hand.actions["TURN"]] == ["bets", "raises", "folds"]

    # Dealer committed 48 gross, 16 returned, 32 net; the books balance.
    assert hand.pot.returned == {"Seat 5": Decimal("16")}
    assert hand.pot.committed["Seat 5"] == Decimal("32")
    assert sum(hand.pot.committed.values()) == hand.totalpot == Decimal("68")


def test_the_summary_text_belongs_to_no_street() -> None:
    """A hand ending on the flop must not file its summary under TURN."""
    hand = _hand(ZONE_FILE, "4101241323")

    assert hand.streets["TURN"].strip() == ""
    assert hand.streets["RIVER"].strip() == ""
    assert "Total Pot" not in hand.streets["FLOP"]
