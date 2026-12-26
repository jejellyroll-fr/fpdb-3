"""Synthetic controls for business mutation regression tests."""

from tests.test_issue_1450_five_bet_level import history, parse


def test_opener_four_bet_is_not_cold():
    text = history(
        "Co: raises $1 to $2\nBtn: folds\nUncalled bet ($1) returned to Co\nCo collected $2.15 from pot",
        "Seat 1: Co collected ($2.15)\nSeat 2: Btn folded before Flop\n"
        "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop",
        "2.15",
    ).replace("Small: raises $1 to $2", "Small: folds")
    players = parse(text)
    assert players["Co"]["street0_4BChance"] is True
    assert players["Co"]["street0_4BDone"] is True
    assert players["Co"].get("street0_C4BDone", False) is False
