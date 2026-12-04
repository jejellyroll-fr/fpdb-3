"""Winamax hands the unmatched part of the biggest bet back inside a "collected" line (#961).

It prints no "Uncalled bet returned" line. Depending on the hand, the money
comes back alone as the last side pot, added to the side pot or the pot its
owner wins, or added to the pot everyone folded to. Each shape is read as an
uncalled bet: the pot and the winnings leave it out, and the rake fpdb finds
is the one the summary prints.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.WinamaxToFpdb import Winamax

WINAMAX_CASH = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash" / "Winamax"


@pytest.fixture(scope="module")
def config() -> Config:
    return Config(file="HUD_config.xml")


def _hand(config: Config, name: str):
    hands = Winamax(config=config, in_path=str(WINAMAX_CASH / name), autostart=True).getProcessedHands()
    assert len(hands) == 1
    return hands[0]


@pytest.mark.parametrize(
    ("name", "returned", "collectees"),
    [
        pytest.param(
            # Hero's 1.42€ that nobody matched is added to the side pot he wins: 4.34€ = 2.92€ + 1.42€.
            "Flop/NLHE-FR-EUR-0.02-0.05-201010.Side.pot.Biggest.stack.loses.main.txt",
            {"Hero": Decimal("1.42")},
            {"Hero": Decimal("2.92"), "Player8": Decimal("8.56")},
            id="added-to-a-won-side-pot",
        ),
        pytest.param(
            # Player4 wins at showdown: his unmatched 1.64€ is added to the pot, 8.20€ = 6.56€ + 1.64€.
            "Flop/NLHE-FR-EUR-0.02-0.05-201010.Real.side.pot.with.bad.collected.Biggest.stack.wins.txt",
            {"Player4": Decimal("1.64")},
            {"Player4": Decimal("6.56")},
            id="added-to-the-pot-won-at-showdown",
        ),
        pytest.param(
            # Everyone folds to Hero's 9.50€ bet: 24.46€ = 14.96€ + 9.50€.
            "Flop/NLHE-2max-EUR-2-4-201704.go.fast.txt",
            {"Hero": Decimal("9.50")},
            {"Hero": Decimal("14.96")},
            id="added-to-the-pot-folded-to",
        ),
        pytest.param(
            # The 50€ bet nobody called is spread over the high and the low halves.
            "Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt",
            {"Player0": Decimal("50")},
            {"Player0": Decimal("178")},
            id="split-over-high-and-low",
        ),
        pytest.param(
            # Player10's 0.22€ comes back alone as the last side pot.
            "Flop/PLO-FR-EUR-0.02-0.05-201009.Real.side.pot.with.bad.collected.txt",
            {"Player10": Decimal("0.22")},
            {"Player25": Decimal("0.88"), "Player7": Decimal("3.38")},
            id="alone-as-the-last-side-pot",
        ),
    ],
)
def test_unmatched_bet_is_returned_not_won(config, name, returned, collectees) -> None:
    hand = _hand(config, name)

    assert hand.pot.returned == returned
    assert hand.collectees == collectees
    # A pot only one player put money in is a bet nobody called, never a pot.
    assert all(len(players) > 1 for _, players in hand.pot.pots)
    summary = re.search(r"Total pot [^|]*\| (?:No rake|Rake (?P<RAKE>[\d.]+))", hand.handText)
    assert summary is not None
    assert hand.rake == Decimal(summary.group("RAKE") or 0)
    assert hand.totalpot == hand.totalcollected + hand.rake


def test_profit_is_unchanged_by_the_return(config) -> None:
    hand = _hand(config, "Flop/NLHE-2max-EUR-2-4-201704.go.fast.txt")

    # Hero put 17.50€ in and gets 9.50€ back plus 14.96€: +6.96€, as before.
    assert hand.collectees["Hero"] - hand.pot.committed["Hero"] == Decimal("6.96")
