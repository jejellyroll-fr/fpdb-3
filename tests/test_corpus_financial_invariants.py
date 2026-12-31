from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from tools.corpus.financial_invariants import financial_checks


def hand():
    return SimpleNamespace(
        gametype={"type": "ring", "currency": "USD"},
        players=[(1, "A", D("10")), (2, "B", D("10")), (3, "C", D("10"))],
        actions={
            "BLINDSANTES": [("A", "small blind", D(".05")), ("B", "big blind", D(".10"))],
            "PREFLOP": [("C", "calls", D(".10")), ("A", "folds"), ("B", "checks")],
            "RIVER": [("B", "bets", D(".20")), ("C", "calls", D(".20"))],
        },
        pot=SimpleNamespace(returned={}, stp=0),
        collectees={"B": D(".64")},
        totalpot=D(".65"),
        rake=D(".01"),
        folded={"A"},
        rakes={},
        cashOutAmounts={},
        cashOutFees={},
    )


SOURCE = """PokerStars Hand #1
*** RIVER *** [2c 3c 4c 5c] [6c]
B: bets $0.20
C: calls $0.20
*** SHOW DOWN ***
B collected $0.64 from pot
"""


def reasons(result):
    return {item["reason"] for item in result.get("issues", ())}


def test_exact_cash_conservation_and_per_seat_profit():
    result = financial_checks(hand(), SOURCE, {"A": -5, "B": 34, "C": -30})
    assert result["status"] == "pass"
    assert result["profits_by_seat"] == {"1": "-0.05", "2": "0.34", "3": "-0.30"}


@pytest.mark.parametrize(
    "mutation,reason",
    [
        ("river_removed", "river_source_order"),
        ("actor_swapped", "river_source_order"),
        ("wrong_winner", "source_award"),
        ("rake_all", "missing_beneficiary"),
        ("one_cent", "awards_plus_rake"),
        ("duplicate_action", "commitments_minus_returns"),
        ("folded_winner", "folded_winner"),
    ],
)
def test_mutations_are_detected_by_reason(mutation, reason):
    h = hand()
    if mutation == "river_removed":
        h.actions["RIVER"] = []
    elif mutation == "actor_swapped":
        h.actions["RIVER"] = [("C", "bets", D(".20")), ("B", "calls", D(".20"))]
    elif mutation == "wrong_winner":
        h.collectees = {"C": D(".64")}
    elif mutation == "rake_all":
        h.collectees, h.rake = {}, D(".65")
    elif mutation == "one_cent":
        h.rake = D(".02")
    elif mutation == "duplicate_action":
        h.actions["RIVER"].append(h.actions["RIVER"][1])
    elif mutation == "folded_winner":
        h.collectees = {"A": D(".64")}
    result = financial_checks(h, SOURCE)
    assert result["status"] == "fail"
    assert reason in reasons(result)


def test_return_is_not_counted_twice():
    h = hand()
    h.actions["RIVER"].append(("B", "raises", D(".10"), D(".30"), D(0)))
    h.pot.returned = {"B": D(".10")}
    assert financial_checks(h)["status"] == "pass"


def test_doubled_return_is_detected_as_commitment_mismatch():
    h = hand()
    h.actions["RIVER"].append(("B", "raises", D(".10"), D(".30"), D(0)))
    h.pot.returned = {"B": D(".10")}
    h.pot.committed = {"A": D(".05"), "B": D(".30"), "C": D(".30")}
    h.pot.common = {}
    assert financial_checks(h)["status"] == "pass"

    h.pot.returned["B"] += D(".10")
    result = financial_checks(h)
    assert result["status"] == "fail"
    assert "commitments_minus_returns" in reasons(result)
    [issue] = [item for item in result["issues"] if item["reason"] == "actor_commitment"]
    assert (issue["seat"], issue["expected"], issue["observed"]) == (2, "0.20", "0.30")


@pytest.mark.parametrize("amount", [D("-0.01"), "invalid", None])
def test_invalid_return_is_unknown(amount):
    h = hand()
    h.pot.returned = {"B": amount}
    assert financial_checks(h) == {"status": "unknown", "reason": "invalid_return_or_award"}


def test_single_missing_action_is_detected_at_source_street():
    h = hand()
    assert financial_checks(h, SOURCE)["status"] == "pass"
    h.actions["RIVER"].pop()
    result = financial_checks(h, SOURCE)
    assert result["status"] == "fail"
    [issue] = [item for item in result["issues"] if item["reason"] == "river_source_order"]
    assert (issue["street"], issue["action"]) == ("RIVER", "sequence")
    assert issue["expected"] == str([(2, "bets", D(".20")), (3, "calls", D(".20"))])
    assert issue["observed"] == str([(2, "bets", D(".20"))])


def test_unavailable_and_external_money_are_explicit():
    h = hand()
    h.gametype["type"] = "tour"
    assert financial_checks(h)["status"] == "not_applicable"
    h.gametype["type"] = "ring"
    h.gametype["currency"] = "CHIPS"
    assert financial_checks(h)["status"] == "unknown"
    h.gametype["currency"] = "USD"
    h.cashOutAmounts = {"B": D(".10")}
    assert financial_checks(h)["status"] == "not_applicable"


def test_profit_mutation_is_seat_specific():
    result = financial_checks(hand(), SOURCE, {"A": -5, "B": 33, "C": -29})
    assert [(i["seat"], i["reason"]) for i in result["issues"]] == [(2, "actor_profit"), (3, "actor_profit")]


@pytest.mark.parametrize("symbol", ["$", "€", "£"])
def test_game_header_and_currency_use_source_checks(symbol):
    source = SOURCE.replace("PokerStars Hand #", "PokerStars Game #").replace("$", symbol)
    result = financial_checks(hand(), source)
    assert result["source_coverage"] == "pokerstars_standard_lines"
    assert result["status"] == "pass"


def test_invalid_source_award_is_reported_without_crashing():
    result = financial_checks(hand(), SOURCE.replace("$0.64 from pot", "$0..64 from pot"))
    assert "invalid_source_award" in reasons(result)


def test_game_header_detects_wrong_source_winner():
    result = financial_checks(
        hand(), SOURCE.replace("PokerStars Hand #", "PokerStars Game #").replace("B collected", "C collected")
    )
    assert "source_award" in reasons(result)


def test_summary_award_is_checked_without_double_counting():
    summary = "Seat 2: B (big blind) collected ($0.64)"
    only_summary = SOURCE.replace("B collected $0.64 from pot", summary)
    assert financial_checks(hand(), only_summary)["status"] == "pass"
    changed = only_summary.replace("B (big blind)", "C")
    assert "source_award" in reasons(financial_checks(hand(), changed))
    assert financial_checks(hand(), SOURCE + summary)["status"] == "pass"


def test_baseline_detects_new_contradiction_even_without_old_fields():
    from tools.corpus.run import READ, _difference, _failures

    old = {"status": READ, "reason": ""}
    new = {**old, "financial": {"status": "fail"}}
    assert _failures({"cases": [new]}) == ["financial: 1 contradictory hands"]
    assert _difference("synthetic", {**old, "financial": {"status": "pass"}}, new)[0] == "CHANGED"
