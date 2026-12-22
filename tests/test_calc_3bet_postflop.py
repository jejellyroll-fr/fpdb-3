#!/usr/bin/env python3
"""Tests for DerivedStats.calc3BetPostflop — postflop per-street 3-bet.

A postflop 3-bet is the third level of aggression on a street
(bet -> raise -> re-raise), mirroring PT4's flg_f/t/r_3bet. These tests lock in
the chance/done and fold-to-3bet bookkeeping for flop (street1), turn (street2)
and river (street3).
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import Mock

from fpdb_3_legacy.DerivedStats import DerivedStats

STREETS = ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"]


def _hand(actions):
    hand = Mock()
    hand.actionStreets = STREETS
    hand.actions = {s: actions.get(s, []) for s in STREETS}
    return hand


def _ds(players):
    ds = DerivedStats()
    ds.handsplayers = {p: {} for p in players}
    return ds


def test_flop_3bet_made_and_fold_to_3bet():
    # p1 bets, p2 raises, p1 re-raises (3-bet), p2 folds.
    ds = _ds(["p1", "p2"])
    ds.calc3BetPostflop(
        _hand(
            {
                "FLOP": [
                    ("p1", "bets", 10, None, False),
                    ("p2", "raises", 30, None, False),
                    ("p1", "raises", 90, None, False),
                    ("p2", "folds", 0, None, False),
                ],
            },
        ),
    )
    # p1 faced p2's raise and re-raised => 3-bet done.
    assert ds.handsplayers["p1"]["street1_3BChance"] is True
    assert ds.handsplayers["p1"]["street1_3BDone"] is True
    # p2 (the level-2 raiser) faced the re-raise and folded.
    assert ds.handsplayers["p2"]["street1_FoldTo3BChance"] is True
    assert ds.handsplayers["p2"]["street1_FoldTo3BDone"] is True
    # p2 never had a 3-bet chance itself (it made the raise, not a re-raise).
    assert "street1_3BChance" not in ds.handsplayers["p2"]


def test_flop_3bet_chance_not_taken():
    # p1 bets, p2 raises, p1 just calls => chance but not done.
    ds = _ds(["p1", "p2"])
    ds.calc3BetPostflop(
        _hand(
            {
                "FLOP": [
                    ("p1", "bets", 10, None, False),
                    ("p2", "raises", 30, None, False),
                    ("p1", "calls", 20, None, False),
                ],
            },
        ),
    )
    assert ds.handsplayers["p1"]["street1_3BChance"] is True
    assert ds.handsplayers["p1"].get("street1_3BDone", False) is False
    # No re-raise landed, so p2 never faced fold-to-3bet.
    assert "street1_FoldTo3BChance" not in ds.handsplayers["p2"]


def test_no_3bet_when_only_bet_and_call():
    ds = _ds(["p1", "p2"])
    ds.calc3BetPostflop(
        _hand(
            {
                "FLOP": [
                    ("p1", "bets", 10, None, False),
                    ("p2", "calls", 10, None, False),
                ],
            },
        ),
    )
    assert "street1_3BChance" not in ds.handsplayers["p1"]
    assert "street1_3BChance" not in ds.handsplayers["p2"]


def test_all_in_bet_and_raise_leave_no_responsive_opponent():
    ds = _ds(["p1", "p2", "p3"])
    ds.calc3BetPostflop(
        _hand(
            {
                "FLOP": [
                    ("p1", "bets", 10, True),
                    ("p2", "raises", 30, 40, 10, True),
                    ("p3", "calls", 30, False),
                ]
            }
        )
    )
    assert ds.handsplayers["p3"]["street1_3BChance"] is False


def test_turn_and_river_independent():
    # 3-bet on the turn (street2) and river (street3), nothing on the flop.
    ds = _ds(["p1", "p2"])
    war = [
        ("p1", "bets", 10, None, False),
        ("p2", "raises", 30, None, False),
        ("p1", "raises", 90, None, False),
        ("p2", "calls", 60, None, False),
    ]
    ds.calc3BetPostflop(_hand({"TURN": war, "RIVER": war}))
    assert ds.handsplayers["p1"]["street2_3BDone"] is True
    assert ds.handsplayers["p1"]["street3_3BDone"] is True
    # Flop saw no action.
    assert "street1_3BDone" not in ds.handsplayers["p1"]


def test_no_handsplayers_is_noop():
    ds = DerivedStats()  # no handsplayers attribute
    ds.calc3BetPostflop(_hand({"FLOP": [("p1", "bets", 10, None, False)]}))  # must not raise


def test_real_hand_stacks_feed_incremental_short_raise_reopening():
    ds = _ds(["p1", "p2", "p3"])
    hand = _hand(
        {
            "FLOP": [
                ("p1", "bets", Decimal("1.00"), False),
                ("p2", "raises", Decimal("0.50"), Decimal("1.50"), Decimal("1.00"), True),
                ("p3", "calls", Decimal("1.50"), False),
                ("p1", "calls", Decimal("0.50"), False),
            ],
        },
    )
    hand.gametype = {"base": "hold", "limitType": "nl", "bb": Decimal("1.00")}
    hand.players = [
        [1, "p1", "10.00", "BTN", None],
        [2, "p2", "1.50", "SB", None],
        [3, "p3", "10.00", "BB", None],
    ]

    ds.calc3BetPostflop(hand)

    # p2's short all-in raise does not reopen p1's raise option, while p3
    # remains a deep responsive opponent. This exercises the real Hand tuple
    # adapter and the same incremental state used by preflop stats.
    assert ds.handsplayers["p1"]["street1_3BChance"] is False


def test_checker_can_raise_over_two_short_all_in_bets_in_derived_stats():
    ds = _ds(["A", "B", "C", "D"])
    hand = _hand(
        {
            "FLOP": [
                ("A", "checks", Decimal("0"), None, False),
                ("B", "bets", Decimal("0.20"), Decimal("0.20"), True),
                ("C", "raises", Decimal("0.20"), Decimal("0.40"), Decimal("0.20"), True),
                ("D", "calls", Decimal("0.40"), None, False),
                ("A", "raises", Decimal("0.60"), Decimal("1.00"), Decimal("1.00"), False),
            ],
        },
    )
    hand.gametype = {"base": "hold", "limitType": "nl", "bb": Decimal("1.00")}
    hand.players = [
        [1, "A", "10.00", "BTN", None],
        [2, "B", "0.20", "SB", None],
        [3, "C", "0.40", "BB", None],
        [4, "D", "10.00", "CO", None],
    ]

    ds.calc3BetPostflop(hand)

    assert ds.handsplayers["A"]["street1_3BChance"] is True
    assert ds.handsplayers["A"]["street1_3BDone"] is True


def test_checker_can_raise_over_two_short_all_in_bets_in_pot_limit_fallback():
    ds = _ds(["A", "B", "C", "D"])
    hand = _hand(
        {
            "FLOP": [
                ("A", "checks", Decimal("0"), None, False),
                ("B", "bets", Decimal("0.20"), Decimal("0.20"), True),
                ("C", "raises", Decimal("0.20"), Decimal("0.40"), Decimal("0.20"), True),
                ("D", "calls", Decimal("0.40"), None, False),
                ("A", "raises", Decimal("1.00"), Decimal("1.40"), Decimal("0.40"), False),
            ],
        },
    )
    hand.gametype = {"base": "hold", "limitType": "pl", "bb": Decimal("1.00")}

    ds.calc3BetPostflop(hand)

    assert ds.handsplayers["A"]["street1_3BChance"] is True
    assert ds.handsplayers["A"]["street1_3BDone"] is True
