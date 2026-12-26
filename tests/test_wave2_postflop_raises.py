"""Independent postflop aggression and direct-response examples for Wave 2."""

import pytest

from tests.test_raise_eligibility import _parsed_stats


def _hand(*, small_stack="10", street="FLOP", line=None, total="1.70", winner="Small"):
    """Three players reach the selected street in a single-raised pot."""
    prior = ""
    if street in ("TURN", "RIVER"):
        prior += "*** FLOP *** [2s 7d 9c]\nSmall: checks\nBig: checks\nBtn: checks\n"
    if street == "RIVER":
        prior += "*** TURN *** [2s 7d 9c] [Jh]\nSmall: checks\nBig: checks\nBtn: checks\n"
    board = {
        "FLOP": "*** FLOP *** [2s 7d 9c]",
        "TURN": "*** TURN *** [2s 7d 9c] [Jh]",
        "RIVER": "*** RIVER *** [2s 7d 9c Jh] [Qs]",
    }[street]
    if line is None:
        line = (
            "Small: checks\nBig: checks\nBtn: bets $0.40\n"
            "Small: raises $0.80 to $1.20"
            + (" and is all-in" if small_stack == "1.50" else "")
            + "\nBig: folds\nBtn: folds\n"
            "Uncalled bet ($0.80) returned to Small\nSmall collected $1.70 from pot"
        )
    summary = "\n".join(
        f"Seat {seat}: {name} " + (f"collected (${total})" if name == winner else "folded")
        for seat, name in enumerate(("Btn", "Small", "Big"), 1)
    )
    return f"""PokerStars Game #99000000009: Hold\u0027em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table \u0027Test IX\u0027 3-max Seat #1 is the button
Seat 1: Btn ($10 in chips)
Seat 2: Small (${small_stack} in chips)
Seat 3: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Btn: raises $0.20 to $0.30
Small: calls $0.25
Big: calls $0.20
{prior}{board}
{line}
*** SUMMARY ***
Total pot ${total} | Rake $0
{summary}
"""


@pytest.mark.parametrize("street,index", [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
@pytest.mark.parametrize("small_stack,expected", [("1.50", False), ("10", True)])
def test_three_bet_requires_live_responder(street, index, small_stack, expected):
    _, stats = _parsed_stats(_hand(small_stack=small_stack, street=street))
    btn = stats.handsplayers["Btn"]
    small = stats.handsplayers["Small"]
    assert bool(btn[f"street{index}_3BChance"]) is expected
    assert not btn[f"street{index}_3BDone"]
    # The earlier check-raise is still a genuine response to the bet.
    assert small[f"street{index}CheckRaiseDoneV2"]


@pytest.mark.parametrize("street,index", [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
@pytest.mark.parametrize("btn_stack,expected", [("2.30", False), ("10", True)])
def test_four_bet_requires_live_responder(street, index, btn_stack, expected):
    line = (
        """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: folds
Btn: raises $1.60 to $2.00"""
        + (" and is all-in" if not expected else "")
        + """
Small: folds
Uncalled bet ($0.80) returned to Btn
Btn collected $3.30 from pot"""
    )
    hand = _hand(street=street, line=line, total="3.30", winner="Btn").replace(
        "Seat 1: Btn ($10", f"Seat 1: Btn (${btn_stack}"
    )
    _, stats = _parsed_stats(hand)
    small = stats.handsplayers["Small"]
    assert bool(small[f"street{index}_4BChance"]) is expected
    assert not small[f"street{index}_4BDone"]
    assert small[f"street{index}_FoldTo3BDone"]


@pytest.mark.parametrize("street,index", [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
def test_direct_folds_remain_attributed(street, index):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: raises $0.80 to $2.00
Small: raises $0.80 to $2.80
Big: folds
Btn: folds
Uncalled bet ($0.80) returned to Small
Small collected $6.10 from pot"""
    _, stats = _parsed_stats(_hand(street=street, line=line, total="6.10"))
    small = stats.handsplayers["Small"]
    btn = stats.handsplayers["Btn"]
    assert small[f"street{index}_FoldTo3BChance"]
    assert not small[f"street{index}_FoldTo3BDone"]
    assert btn[f"street{index}_FoldTo4BChance"]
    assert btn[f"street{index}_FoldTo4BDone"]


@pytest.mark.parametrize("street,index", [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
@pytest.mark.parametrize("response", ["three", "four"])
def test_later_fold_is_not_attributed_to_an_earlier_raise(street, index, response):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: raises $0.80 to $2.00
Small: calls $0.80
Big: raises $0.80 to $2.80
Btn: raises $0.80 to $3.60
Small: calls $1.60
Big: raises $0.80 to $4.40
Btn: folds
Small: folds
Uncalled bet ($0.80) returned to Big
Big collected $11.70 from pot"""
    _, stats = _parsed_stats(_hand(street=street, line=line, total="11.70", winner="Big"))
    small = stats.handsplayers["Small"]
    btn = stats.handsplayers["Btn"]
    # Small called the 3-bet, and later folded facing a 6-bet.
    if response == "three":
        assert small[f"street{index}_FoldTo3BChance"]
        assert not small[f"street{index}_FoldTo3BDone"]
    else:
        # Btn raised over the 4-bet, and later folded facing a 6-bet.
        assert btn[f"street{index}_FoldTo4BChance"]
        assert not btn[f"street{index}_FoldTo4BDone"]
