"""Independent source-boundary regression checks."""
from tests.test_wave3_preflop_decisions import parse, source


def test_unopened_exact_call_stack_has_no_rfi_opportunity():
    # Co owes 0.10 and owns exactly 0.10. A call is possible and a raise is not.
    text = source("99000000002")
    text = text.replace("Co ($10 in chips)", "Co ($0.10 in chips)")
    text = text.replace("Co: folds", "Co: calls $0.10 and is all-in")
    _, players = parse(text)
    assert players["Co"]["raiseFirstInChance"] is False
    assert players["Co"]["street0OpenLimpChance"] is True


def test_fold_after_five_bet_is_not_fold_to_four_bet():
    history = """PokerStars Game #99000000802: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Redteam' 6-max Seat #2 is the button
Seat 1: Open ($20 in chips)
Seat 2: Caller ($20 in chips)
Seat 3: Small ($20 in chips)
Seat 4: Big ($20 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Caller [4c 8h]
Open: raises $0.20 to $0.30
Caller: raises $0.70 to $1
Small: raises $1 to $2
Big: raises $2 to $4
Open: folds
Caller: folds
Small: folds
Uncalled bet ($2) returned to Big
Big collected $6 from pot
*** SUMMARY ***
Total pot $6 | Rake $0
Seat 1: Open folded before Flop
Seat 2: Caller folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($6)
"""
    _, players = parse(history)
    assert players["Caller"].get("street0_FoldTo4BChance", False) is False
    assert players["Caller"].get("street0_FoldTo4BDone", False) is False
