"""Exercise individual evidence guards independently of earlier parser checks."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Exceptions import FpdbHandPartial
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def _converter():
    return SimpleNamespace(
        _reject_side_pot_evidence=PokerStars._reject_side_pot_evidence,
        _validate_side_pot_awards=lambda *args: None,
        re_collect_pot=PokerStars.re_collect_pot,
        re_collect_pot2=PokerStars.re_collect_pot2,
    )


def _hand():
    committed = {"Alice": Decimal(80), "Bob": Decimal(100), "Carol": Decimal(100)}
    return SimpleNamespace(
        handText="*** SUMMARY ***\nTotal pot $280 Main pot $240. Side pot $40. | Rake $0\n",
        pot=SimpleNamespace(committed=committed, common={}, contenders=set(committed)),
        collectees={"Carol": Decimal(280)},
        folded=set(),
    )


@pytest.mark.parametrize("defect", ["contributions", "payouts", "parts", "currency", "refund"])
def test_declared_evidence_guard(defect):
    hand = _hand()
    PokerStars._validate_declared_side_pots(_converter(), hand)
    if defect == "contributions":
        hand.pot.committed["Alice"] -= 1
    elif defect == "payouts":
        hand.collectees["Carol"] -= 1
    elif defect == "parts":
        hand.handText = hand.handText.replace("Side pot $40", "Side pot $39")
    elif defect == "currency":
        hand.handText = hand.handText.replace("Side pot $40", "Side pot €40")
    else:
        hand.handText = "Uncalled bet ($20) returned to Bob\n" * 2 + hand.handText
    with pytest.raises(FpdbHandPartial):
        PokerStars._validate_declared_side_pots(_converter(), hand)


@pytest.mark.parametrize("defect", ["folded", "unknown"])
def test_award_recipient_guard(defect):
    hand = _hand()
    if defect == "folded":
        hand.folded.add("Carol")
    else:
        hand.collectees = {"Unknown": Decimal(280)}
    with pytest.raises(FpdbHandPartial):
        PokerStars._validate_side_pot_awards(_converter(), hand, "", "$", Decimal(0), [Decimal(240), Decimal(40)])


@pytest.mark.parametrize("defect", ["amount", "eligibility", "declaration"])
def test_layer_guard(defect):
    hand = _hand()
    amounts = {"main": Decimal(240), "side1": Decimal(40)}
    winners = {"main": {"Carol"}, "side1": {"Carol"}}
    parts = [Decimal(240), Decimal(40)]
    PokerStars._validate_side_pot_layers(_converter(), hand, amounts, winners, Decimal(0), parts)
    if defect == "amount":
        amounts["main"] += 1
    elif defect == "eligibility":
        winners["side1"] = {"Alice"}
    else:
        parts.reverse()
    with pytest.raises(FpdbHandPartial):
        PokerStars._validate_side_pot_layers(_converter(), hand, amounts, winners, Decimal(0), parts)


@pytest.mark.parametrize("collected", ["279", "281"])
def test_collection_source_must_match_seat_summary(collected):
    hand = _hand()
    with pytest.raises(FpdbHandPartial):
        PokerStars._validate_side_pot_awards(
            _converter(), hand, f"Carol collected ${collected}\n", "$", Decimal(0), [Decimal(240), Decimal(40)]
        )


def test_matching_collection_source_is_accepted():
    PokerStars._validate_side_pot_awards(
        _converter(), _hand(), "Carol collected $280\n", "$", Decimal(0), [Decimal(240), Decimal(40)]
    )
