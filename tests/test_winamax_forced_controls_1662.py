"""Synthetic missing-blind and short-post controls for the Winamax audit."""

from decimal import Decimal as D

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests.test_winamax_blind_accounting_1591 import Config
from tools.audit_winamax_blinds_1662 import ROOT, compare, expected_posts, reconcile_cache, replay_matches, run_worker


def _history(short):
    posts = ("Small posts small blind 1€\nBig posts big blind 1€\n" if short
             else "Big posts big blind 2€\n")
    actions = ("Button folds\nSmall calls 1€\n*** FLOP *** [Kc 2d 3d]\n"
               "*** TURN *** [Kc 2d 3d][Qs]\n*** RIVER *** [Kc 2d 3d Qs][7s]\n"
               "Small collected 2€ from pot\n" if short else
               "Button raises 4€ to 6€\nSmall folds\nBig folds\n"
               "Uncalled bet (4€) returned to Button\nButton collected 4€ from pot\n")
    return (
        'Winamax Poker - CashGame - HandId: #9900000-1662-990000001662 - Holdem no limit (1€/2€) - 2026/01/01 12:00:00 UTC\n'
        "Table: 'Synthetic' 3-max (real money) Seat #1 is the button\n"
        "Seat 1: Button (100€)\nSeat 2: Small (100€)\n"
        f"Seat 3: Big ({'1' if short else '100'}€)\n"
        f"*** ANTE/BLINDS ***\n{posts}Dealt to Button [As Kh]\n*** PRE-FLOP ***\n{actions}"
        f"*** SUMMARY ***\nTotal pot {'2' if short else '4'}€ | Rake 0€\n"
    )


@pytest.mark.parametrize("short", [False, True], ids=["missing-small", "short-big"])
def test_synthetic_posts_and_decisions_survive_import(tmp_path, short):
    raw = _history(short)
    parser = Winamax(config=Config())
    parser.obs = raw
    parser.index = 0
    parser.readFile = lambda: True
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    hand = parser.processHand(hands[0])
    stats = DerivedStats()
    stats.getStats(hand)
    timeline = hand_decision_timeline(hand)
    posts = expected_posts(raw)
    result = run_worker(ROOT, tmp_path / "worker", raw, options={"repeat": True, "rebuild": True})
    assert result["first"]["outcome"] == "imported", result
    assert replay_matches(posts, result["first"]) is True
    assert result["repeat_counts"] == [0, 1, 0, 0, 0]
    assert compare(result["first"], result["reconnected"])["outcome"] == "unchanged"
    assert all(row["outcome"] == "unchanged" for row in reconcile_cache(result["first"]).values())
    assert result["first"]["hud_cache"] == result["rebuilt"]["hud_cache"]
    if short:
        assert timeline.decisions is not None
        small = timeline.decisions[("PREFLOP", 1)]
        assert (small.live_price, small.to_call, small.can_call) == (D("2"), D("1"), True)
        assert stats.handsplayers["Small"]["street0OpenLimp"] is True
        assert not stats.handsplayers["Big"]["street0VPIChance"]
        assert hand.pot.returned["Small"] == D("1")
        assert hand.pot.committed["Small"] == hand.pot.committed["Big"] == D("1")
    else:
        assert stats.handsplayers["Button"]["raisedFirstIn"] is True
        assert not stats.handsplayers["Big"]["street0VPI"]
