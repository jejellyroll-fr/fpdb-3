"""Fixed-limit ledger facts must be portable across SQL decimal scales."""
from decimal import Decimal as D

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitDecision, FixedLimitRules


def test_ledger_decimal_facts_are_independent_of_database_scale():
    def decision(scale):
        return FixedLimitDecision(
            player="A", to_call=D("0"), call_amount=D("0"),
            can_check=True, can_bet=True, can_call=False, can_fold=False,
            can_raise=False, full_bets_used=0, responders=("B",), reason="test",
            live_price=D("0.2" + scale), street_commitment=D("0.1" + scale),
            remaining_stack=D("98.0" + scale), forced_live=D("0" + scale),
            forced_dead=D("-0.0" + scale), live_big_blind=D("1.0" + scale),
            dead_blind=D("0.5" + scale),
            rules=FixedLimitRules(D("1"), 4, all_in_full_bet_fraction=D("0.5" + scale)),
        )

    facts = decision("").ledger_facts()
    assert facts == decision("0").ledger_facts()
    assert facts["live_price"] == "0.2"
    assert facts["remaining_stack"] == "98"
    assert facts["forced_dead"] == "0"
    assert facts["all_in_full_bet_fraction"] == "0.5"
