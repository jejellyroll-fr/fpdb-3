"""Independent short-stack regression tests for fpdb-3 PR #1704.

Run from the root of a checkout containing #1704 with its test dependencies:
    python -m pytest -q /path/to/test_wave21_1704_short_stack.py

Synthetic PokerStars text is parsed before the timeline and rows are built.
No external database is used. Prices in rows are cents. BettingDecision.to_call
is the full outstanding price in dollars, before applying the player's stack.
"""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.statistical_decisions import fold_to_3bet_after_open_for_hand as project
from fpdb_3_legacy.statistical_decisions import _fold_prefix
from tests.test_wave21_1704_counter_audit import sample, source


def test_short_big_blind_keeps_nominal_price_and_net_ante():
    rows = [
        {"street": -1, "actionType": "ante", "player": "Btn", "amount": 10},
        {"street": -1, "actionType": "small blind", "player": "Small", "amount": 5},
        {"street": -1, "actionType": "big blind", "player": "Big", "amount": 6},
        {"street": 0, "actionType": "raises", "player": "Btn", "raiseTo": 30, "toCall": 10, "actionNo": 4},
        {"street": 0, "actionType": "raises", "player": "Co", "raiseTo": 80, "toCall": 30, "actionNo": 5},
    ]
    players = {name: {"startCash": 100} for name in ("Btn", "Small", "Big", "Co")}
    prefix = _fold_prefix(rows, len(rows), players, 10, {"Btn": 4})
    assert prefix.live_price == 80
    assert prefix.remaining["Btn"] == 66


def _fold(opener=1000, small=1000):
    text = source("99000000005")
    text = text.replace("Btn ($10 in chips)", f"Btn (${opener // 100}.{opener % 100:02d} in chips)")
    text = text.replace("Small ($10 in chips)", f"Small (${small // 100}.{small % 100:02d} in chips)")
    return sample(text)


def _assert_projection(data, *, event=True, can_raise=False, known=True):
    hand, players, rows, rights = data
    key = (int(hand.handid), "Btn", 0, 4, 7)
    assert rights[key].can_fold is True
    assert rights[key].can_raise is can_raise
    if not event:
        assert rights[key].can_call is True
    ((actual, decision),) = project(hand, players, rows, rights if known else {})
    assert actual == key
    assert decision.situation.to_call == rows[6]["toCall"]
    assert decision.event is (event if known else None)
    assert decision.opportunity is (True if known else None)
    assert decision.can_raise is (can_raise if known else None)
    assert decision.exclusion_reason == (None if known else "LEGALITY_UNKNOWN")


@pytest.mark.parametrize("opener", [31, 50, 99, 100, 101, 1000])
def test_fold_when_opener_cannot_cover_full_price(opener):
    data = _fold(opener=opener)
    _, players, rows, rights = data
    legal = rights[99000000005, "Btn", 0, 4, 7]
    assert players["Btn"]["startCash"] == opener
    assert rows[3]["raiseTo"] == 30
    assert rows[5]["raiseTo"] == 100
    assert legal.to_call == Decimal("0.70")
    assert legal.remaining_stack == Decimal(opener - 30) / 100
    assert rows[6]["toCall"] == min(70, opener - 30)
    _assert_projection(data)


def test_live_third_player_and_short_opener():
    # SB already called 30 cents and can cover the 40-cent shove.
    text = source("99000000007").replace("Btn ($10 in chips)", "Btn ($0.35 in chips)")
    data = sample(text)
    _, _, rows, rights = data
    assert rows[4]["actionType"] == "calls"
    assert rows[6]["toCall"] == 5
    assert rights[99000000007, "Btn", 0, 4, 7].to_call == Decimal("0.10")
    _assert_projection(data)


def test_short_small_blind_folds_before_big_blind_three_bet():
    data = _fold(small=10)
    _, _, rows, _ = data
    assert rows[4]["player"] == "Small"
    assert rows[4]["actionType"] == "folds"
    assert rows[4]["toCall"] == 5  # 10 starting chips less 5 already posted, not 25
    assert rows[6]["toCall"] == 70
    _assert_projection(data)


def test_short_opener_calls_all_in():
    prefix = source("99000000005").replace("Btn ($10 in chips)", "Btn ($0.50 in chips)")
    text = (
        prefix.split("Btn: folds", 1)[0]
        + """Btn: calls $0.20 and is all-in
Uncalled bet ($0.50) returned to Big
*** FLOP *** [2s 3d 7h]
*** TURN *** [2s 3d 7h] [9c]
*** RIVER *** [2s 3d 7h 9c] [Ks]
*** SHOW DOWN ***
Big: shows [4c 8h] (high card King)
Btn: shows [As Ah] (a pair of Aces)
Btn collected $1.05 from pot
*** SUMMARY ***
Total pot $1.05 | Rake $0
Board [2s 3d 7h 9c Ks]
Seat 1: Co folded before Flop
Seat 2: Btn (button) showed [As Ah] and won ($1.05) with a pair of Aces
Seat 3: Small (small blind) folded before Flop
Seat 4: Big (big blind) showed [4c 8h] and lost with high card King
"""
    )
    data = sample(text)
    _, _, rows, _ = data
    assert rows[6]["actionType"] == "calls" and rows[6]["allIn"] is True
    assert rows[6]["amount"] == rows[6]["toCall"] == 20
    _assert_projection(data, event=False)


def test_missing_rights_do_not_hide_a_short_decision():
    _assert_projection(_fold(opener=50), known=False)


@pytest.mark.parametrize("corrupted", [19, 21, 70])
def test_reject_inconsistent_amount_even_if_it_equals_full_price(corrupted):
    hand, players, rows, rights = _fold(opener=50)
    assert rows[6]["toCall"] == 20
    rows[6]["toCall"] = corrupted
    with pytest.raises(ValueError):
        project(hand, players, rows, rights)


def test_short_posted_small_blind_is_valid():
    text = (
        source("99000000005")
        .replace("Small ($10 in chips)", "Small ($0.03 in chips)")
        .replace("Small: posts small blind $0.05", "Small: posts small blind $0.03 and is all-in")
        .replace("Small: folds\n", "")
    )
    data = sample(text)
    assert data[2][0]["amount"] == 3 and data[2][0]["allIn"] is True
    hand, players, rows, rights = data
    ((_, decision),) = project(hand, players, rows, rights)
    assert (decision.event, decision.opportunity, decision.can_raise) == (True, True, False)


@pytest.mark.parametrize("field", ["remaining_stack", "live_price", "street_commitment", "to_call"])
def test_corrupt_legal_monetary_facts_rejected(field):
    hand, players, rows, rights = _fold(opener=50)
    key = (99000000005, "Btn", 0, 4, 7)
    legal = rights[key]
    if field == "to_call":
        rights[key] = replace(legal, prices=replace(legal.prices, to_call=Decimal("0.20")))
    else:
        rights[key] = replace(legal, **{field: Decimal("0.01")})
    with pytest.raises(ValueError, match=f"legal {field} differs"):
        project(hand, players, rows, rights)


def test_opener_already_all_in_cannot_respond():
    hand, players, rows, rights = _fold(opener=50)
    rows[3]["allIn"] = True
    with pytest.raises(ValueError, match="opener folded or all-in"):
        project(hand, players, rows, rights)
