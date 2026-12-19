"""Cake cash hands mark the dealer on the seat line, and readButton must read it.

The seat-line DEALER marker was captured by ``re_player_info`` but never read, so
every Cake cash hand was stored with buttonpos 0 -- no button. That misplaces the
blinds in every positional statistic and made the PHH export skip its button
rotation, which put the blinds at the wrong positions and got the hands refused
at re-import. Tournament hands carry a ``Dealer: Seat N`` line instead and keep
their priority.
"""

from __future__ import annotations

import re
from pathlib import Path

from fpdb_3_legacy.CakeToFpdb import Cake
from fpdb_3_legacy.Configuration import Config

CASH_FILE = Path("tests/fixtures/hands/cake/cash_nlhe.txt")
TOUR_FILE = Path("regression-test-files/tour/Cake/Flop/NLHE-10max-15-USD-201204.new.format.txt")


def _hands(path: Path):
    return list(Cake(config=Config(), in_path=str(path), autostart=True).getProcessedHands())


def test_the_seat_line_dealer_marker_sets_the_button() -> None:
    hands = _hands(CASH_FILE)
    assert hands

    # The seat each hand's DEALER marker sits on, in file order.
    markers = re.findall(r"^Seat (\d+): .*DEALER", CASH_FILE.read_text(encoding="utf-8"), re.MULTILINE)
    assert len(markers) == len(hands), "every cash hand of the fixture carries one DEALER marker"
    for hand, seat in zip(hands, markers, strict=True):
        assert hand.buttonpos == int(seat), f"hand {hand.handid}: the button is seat {seat}"


def test_the_dealer_line_keeps_priority_over_the_seat_marker() -> None:
    hands = _hands(TOUR_FILE)
    assert hands

    # "Dealer: Seat 8" heads the first hand; no seat line of it carries a DEALER marker.
    assert hands[0].buttonpos == 8
