"""Check call amounts and the running pot through the native betting rounds."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests.test_winamax_blind_accounting_1591 import CASES, ROOT, Config, reorder_posts

# Source action sequence, amount to call before acting, and pot after acting.
# Amounts include the dead blind and are expressed in the history's EUR units.
EXPECTED = [
    [
        ("PREFLOP", "Incognito 1", "folds", "4", "8"),
        ("PREFLOP", "Incognito 2", "folds", "4", "8"),
        ("PREFLOP", "Incognito 3", "raises", "4", "20"),
        ("PREFLOP", "Incognito 4", "folds", "10", "20"),
        ("PREFLOP", "Hero", "raises", "8", "56"),
        ("PREFLOP", "Incognito 3", "folds", "28", "56"),
    ],
    [
        ("PREFLOP", "Player1", "folds", "4", "8"),
        ("PREFLOP", "Hero", "folds", "4", "8"),
        ("PREFLOP", "Player2", "calls", "4", "12"),
        ("PREFLOP", "Player3", "raises", "4", "32"),
        ("PREFLOP", "Player4", "folds", "18", "32"),
        ("PREFLOP", "Player0", "raises", "16", "96"),
        ("PREFLOP", "Player2", "folds", "64", "96"),
        ("PREFLOP", "Player3", "calls", "48", "144"),
        ("FLOP", "Player0", "bets", "0", "288"),
        ("FLOP", "Player3", "raises", "144", "453.24"),
        ("FLOP", "Player0", "calls", "21.24", "474.48"),
    ],
    [
        ("PREFLOP", "Player4", "checks", "0", "6"),
        ("PREFLOP", "Hero", "folds", "2", "6"),
        ("PREFLOP", "Player1", "calls", "2", "8"),
        ("PREFLOP", "Player2", "folds", "1", "8"),
        ("PREFLOP", "Player3", "checks", "0", "8"),
        ("FLOP", "Player3", "checks", "0", "8"),
        ("FLOP", "Player4", "bets", "0", "16"),
        ("FLOP", "Player1", "folds", "8", "16"),
        ("FLOP", "Player3", "folds", "8", "16"),
    ],
]


@pytest.mark.parametrize("reordered", [False, True], ids=["native", "synthetic"])
@pytest.mark.parametrize("index", range(len(CASES)))
def test_running_pot_and_call_amounts(tmp_path, monkeypatch, index, reordered):
    observed = []

    def instrument(method):
        original = getattr(Hand, method)

        def record(hand, street, player, *args, **kwargs):
            to_call = hand.lastBet.get(street, 0) - sum(hand.bets[street][player])
            result = original(hand, street, player, *args, **kwargs)
            pot = sum(hand.pot.committed.values()) + sum(hand.pot.common.values())
            observed.append((street, player, hand.actions[street][-1][1], to_call, pot))
            return result

        monkeypatch.setattr(Hand, method, record)

    for method in ("addCall", "addCallTo", "_addRaise", "addBet", "addFold", "addCheck"):
        instrument(method)
    text = (ROOT / CASES[index][0]).read_text(encoding="utf8").split("\n\n")[0] + "\n"
    path = tmp_path / "hand.txt"
    path.write_text(reorder_posts(text) if reordered else text, encoding="utf8")
    [hand] = list(Winamax(config=Config(), in_path=str(path), autostart=True).getProcessedHands())
    assert hand is not None
    assert observed == [(street, player, action, Decimal(call), Decimal(pot))
                        for street, player, action, call, pot in EXPECTED[index]]
