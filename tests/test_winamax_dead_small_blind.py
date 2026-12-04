"""Winamax counts a small blind posted out of position in the next "raises to" (#963).

The blind is dead money: the other players do not match it. After
"posts small blind 0.01€ out of position", "raises 0.27€ to 0.37€" puts
0.36€ in the bets, and the callers call to 0.36€.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.WinamaxToFpdb import Winamax

DEAD_SMALL_BLIND_THEN_RAISE = """Winamax Poker - CashGame - HandId: #10000000-1-1700000000 - 5 Card Omaha pot limit (0.01€/0.02€) - 2024/05/21 19:40:57 UTC
Table: 'Ferrare 03' 6-max (real money) Seat #5 is the button
Seat 1: Player1 (3.25€)
Seat 2: Player2 (1.81€)
Seat 3: Player3 (2.56€)
Seat 4: Player4 (0.68€)
Seat 5: Player5 (4.80€)
Seat 6: Player6 (2.02€)
*** ANTE/BLINDS ***
Player6 posts small blind 0.01€
Player1 posts big blind 0.02€
Player4 posts small blind 0.01€ out of position
*** PRE-FLOP ***
Player2 calls 0.02€
Player3 raises 0.08€ to 0.10€
Player4 raises 0.27€ to 0.37€
Player5 folds
Player6 folds
Player1 calls 0.34€
Player2 folds
Player3 calls 0.26€
*** FLOP *** [Td Ks Jd]
Player1 checks
Player3 checks
Player4 bets 0.31€ and is all-in
Player1 raises 1.74€ to 2.05€
Player3 folds
*** TURN *** [Td Ks Jd][2s]
*** RIVER *** [Td Ks Jd 2s][9d]
*** SHOW DOWN ***
Player1 shows [7c 5c Ts 7d Tc] (Trips of Tens)
Player4 shows [5s Th Qd 5h Qc] (Straight King high)
Player4 collected 1.64€ from main pot
Player1 collected 1.74€ from side pot 1
*** SUMMARY ***
Total pot 3.38€ | Rake 0.10€
Board: [Td Ks Jd 2s 9d]
Seat 1: Player1 (big blind) showed [7c 5c Ts 7d Tc] and won 1.74€ with Trips of Tens
Seat 4: Player4 showed [5s Th Qd 5h Qc] and won 1.64€ with Straight King high



"""

WINAMAX_CASH = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash" / "Winamax"


@pytest.fixture(scope="module")
def config() -> Config:
    return Config(file="HUD_config.xml")


def _hands(config: Config, path: Path):
    return Winamax(config=config, in_path=str(path), autostart=True).getProcessedHands()


def test_raise_after_a_dead_small_blind_leaves_the_blind_out(config, tmp_path) -> None:
    path = tmp_path / "hand.txt"
    path.write_text(DEAD_SMALL_BLIND_THEN_RAISE, encoding="utf-8")
    [hand] = _hands(config, path)

    # 0.01€ dead, 0.36€ preflop and 0.31€ on the flop: his 0.68€ stack, not 0.69€.
    assert hand.pot.common["Player4"] == Decimal("0.01")
    assert hand.pot.committed["Player4"] + hand.pot.returned.get("Player4", 0) == Decimal("0.67")
    assert hand.stacks["Player4"] == 0
    # The pot the summary describes: 3.38€ collected and 0.10€ rake.
    assert hand.rake == Decimal("0.10")
    assert hand.totalpot - hand.totalcollected == Decimal("0.10")


def test_call_after_a_dead_small_blind_is_unchanged(config) -> None:
    # "posts small blind 2€ out of position", then "calls 4€": the call already
    # leaves the dead blind out.
    hands = _hands(config, WINAMAX_CASH / "Flop" / "5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt")
    [hand] = [hand for hand in hands if "Player2 posts small blind 2€ out of position" in hand.handText]

    assert hand.pot.common["Player2"] == Decimal("2")
    assert hand.pot.committed["Player2"] == Decimal("4")
