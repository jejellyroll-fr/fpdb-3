"""The WPN dead-blind regression must fail the independent financial oracle."""

from decimal import Decimal
from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import Winning, parse

from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from tools.corpus.financial_invariants import financial_checks


def test_nominal_combined_blind_is_detected_by_financial_oracle(monkeypatch):
    fixture = Path(__file__).resolve().parents[1] / "tests/fixtures/hands/winning/plo8_cap_2026.txt"
    source = fixture.read_text(encoding="utf-8").replace(
        "*** HOLE CARDS ***", "bob posts dead $0.50\n*** HOLE CARDS ***"
    )
    source = source.replace("61.95", "62.45").replace("30.98", "31.23").replace("30.97", "31.22")
    source = source.replace(" and did not bet", "")
    fixed = parse(Winning, source)
    assert (fixed.totalpot, fixed.rake) == (64, Decimal("1.55"))
    assert financial_checks(fixed, source)["status"] == "pass"

    add_blind = Hand.addBlind

    def legacy_dead_post(hand, player, blindtype, amount, **kwargs):
        if player == "bob" and blindtype == "secondsb":
            return add_blind(hand, player, "both", amount)
        return add_blind(hand, player, blindtype, amount, **kwargs)

    monkeypatch.setattr(Hand, "addBlind", legacy_dead_post)
    with pytest.raises(FpdbHandPartial, match="WPN cash awards conflict with declared pot and rake"):
        parse(Winning, source)

    # Complete the rejected hand only for the independent oracle diagnostic.
    # The normal parser must reject it above.
    with monkeypatch.context() as diagnostic:
        diagnostic.setattr(Winning, "readCollectPot", Winning._readCollectPot2)
        broken = parse(Winning, source)
    assert (broken.totalpot, broken.rake) == (65, Decimal("2.55"))
    result = financial_checks(broken, source)
    assert result["status"] == "fail"
    assert {(issue["seat"], issue["reason"]) for issue in result["issues"]} == {
        (2, "actor_commitment"),
        (0, "commitments_minus_returns"),
        (0, "profit_conservation"),
    }
