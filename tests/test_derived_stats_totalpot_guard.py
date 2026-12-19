"""The totalPot()-before-getStats() invariant gets a clear error (#1322).

DerivedStats._assemblePlayerWinnings divides hand.totalpot by the number of
collecting players. A hand that skipped Hand.totalPot() carries totalpot=None
(Hand.py:337) and used to crash with a bare TypeError deep in winnings
assembly. Every production path derives first -- native parsers call
Hand.totalPot() during parsing, and import_fpdb_hand calls hand.totalPot()
(http_capture_hand_builder.py:674) before hand.assembleHand() (:675) -- so the
guard changes no current behavior: it turns the next forgotten derivation step
into an error that names the missed call.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy import phh_import
from fpdb_3_legacy.Exceptions import FpdbHandNotDerivedError

# An all-in run-out with declared winnings: build_hand accepts it and the hand
# carries collectees, so winnings assembly is reached. (AsAd beats KsKd on this
# board, so p1 collects the 200-chip pot.)
SHOWDOWN_HAND = """
variant = "NT"
antes = [0, 0]
blinds_or_straddles = [1, 2]
min_bet = 2
starting_stacks = [100, 100]
winnings = [200, 0]
actions = [
  "d dh p1 AsAd",
  "d dh p2 KsKd",
  "p2 cbr 100",
  "p1 cc",
  "d db 2c3c4c",
  "d db 5c",
  "d db 6c",
  "p1 sm -",
  "p2 sm -",
]
"""


def _build_hand(tmp_path: Path) -> Any:
    path = tmp_path / "hand.phh"
    path.write_text(SHOWDOWN_HAND, encoding="utf-8")
    document = next(item for item in phh_import.iter_documents(path) if isinstance(item, phh_import.PHHDocument))
    return phh_import.build_hand(document)


def test_getstats_without_totalpot_raises_the_clear_error(tmp_path: Path) -> None:
    hand = _build_hand(tmp_path)
    assert hand.totalpot is None  # the skipped derivation step

    with pytest.raises(FpdbHandNotDerivedError, match="totalPot"):
        hand.stats.getStats(hand)


def test_getstats_after_totalpot_still_derives_winnings(tmp_path: Path) -> None:
    """The correct order is untouched: derive, then assemble."""
    hand = _build_hand(tmp_path)
    hand.totalPot()
    hand.stats.getStats(hand)

    rows = hand.stats.getHandsPlayers()
    assert rows["p1"]["winnings"] == 20000  # 200 chips collected, in cents
    assert rows["p2"]["winnings"] == 0
