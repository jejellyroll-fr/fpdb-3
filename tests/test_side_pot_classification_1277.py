"""Compare classifications without changing native or stored money (#1277)."""

from pathlib import Path

import pytest

from fpdb_3_legacy.native_everest_push import capture_everest_push
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from fpdb_3_legacy.side_pot_classification import UnmatchedEvidence, compare_side_pot_self_money
from tests.helpers.analytics_golden import build_config
from tests.test_financial_self_money_1612 import SOURCE


def test_party_poker_labelled_self_money_has_equal_net_under_both_views(tmp_path, monkeypatch):
    source = SOURCE.read_text(encoding="utf-8")
    assert "Hero wins $0.03 USD from the side pot 1" in source
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    monkeypatch.setattr(PartyPoker, "_short_blind_return", lambda *_args: None)
    hand = PartyPoker(config=config, in_path=str(SOURCE), autostart=False).processHand(source)

    def cents(amounts):
        return {seat: int(value * 100) for seat, value in amounts.items()}

    committed, awards = cents(hand.pot.committed), cents(hand.collectees)
    evidence = UnmatchedEvidence("Hero", 3, "PartyPoker short-blind source actions")
    result = compare_side_pot_self_money(committed, awards, {"Hero": 3}, cents(hand.pot.returned), 0, evidence=evidence)
    assert (result.status, result.refund_seat, result.proposed_refund) == ("candidate", "Hero", 3)
    assert (result.recorded_awards, result.proposed_awards, result.recorded_pot, result.proposed_pot) == (5, 2, 5, 2)
    net = {seat: awards.get(seat, 0) - debit for seat, debit in committed.items()}
    assert {seat: value for seat, value in net.items() if value} == {"Hero": -1, "Player5": 1}
    assert result.proposed_refund == 3
    proposed_awards = dict(awards)
    proposed_debits = dict(committed)
    proposed_awards[result.refund_seat] -= result.proposed_refund
    proposed_debits[result.refund_seat] -= result.proposed_refund
    proposed_net = {seat: proposed_awards.get(seat, 0) - debit for seat, debit in proposed_debits.items()}
    assert {seat: value for seat, value in proposed_net.items() if value} == {"Hero": -1, "Player5": 1}
    assert result.verdict == "balanced"
    unproven = compare_side_pot_self_money(committed, awards, {"Hero": 3}, cents(hand.pot.returned), 0)
    assert unproven.status == "insufficient" and unproven.proposed_refund == 0
    assert unproven.residual == 0 and unproven.verdict == "insufficient"


def test_everest_push_remains_an_explicit_return():
    path = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Everest/Flop/NLHE-USD-0.50-1.00-201203.txt"
    evidence = capture_everest_push(path.read_text(encoding="utf-8"))
    assert evidence.status == "captured"

    def seats(amounts):
        return {str(seat): amount for seat, amount in amounts}

    result = compare_side_pot_self_money(seats(evidence.gross), seats(evidence.awards), {}, seats(evidence.push), 0)
    assert result.status == "unchanged"
    assert (result.recorded_awards, result.proposed_awards, result.recorded_pot, result.proposed_pot) == (
        650,
        650,
        650,
        650,
    )


@pytest.mark.parametrize(
    "committed,awards,side,returned,rake,status",
    [
        ({"a": 100, "b": 200, "c": 200}, {"a": 300, "b": 200}, {"b": 200}, {}, 0, "unchanged"),
        ({"a": 400, "b": 100}, {"b": 200}, {}, {"a": 300}, 0, "unchanged"),
        ({"a": 400, "b": 100}, {"a": 300, "b": 200}, {}, {}, 0, "unchanged"),
        ({"a": 400, "b": 100}, {"a": 299, "b": 200}, {"a": 299}, {}, 0, "unbalanced"),
        ({"a": 400, "b": 100}, {"a": 300, "b": 200}, {"a": 301}, {}, 0, "invalid_side_award"),
        ({"a": 400, "b": 100}, {"a": 300, "b": 200}, {"a": 300}, {"a": 300}, 0, "unbalanced"),
        ({"a": 100}, {"unknown": 100}, {}, {}, 0, "unknown_seat"),
        ({"a": True}, {"a": 1}, {}, {}, 0, "invalid_amount"),
    ],
)
def test_controls_do_not_reclassify_without_balanced_independent_evidence(
    committed, awards, side, returned, rake, status
):
    assert compare_side_pot_self_money(committed, awards, side, returned, rake).status == status


def test_verdicts_preserve_conflict_residual():
    conflict = compare_side_pot_self_money({"a": 100}, {"a": 90}, {}, {}, 0)
    unsupported = compare_side_pot_self_money({"a": -1}, {}, {}, {}, 0)
    assert (conflict.verdict, conflict.residual) == ("conflicting", 10)
    assert unsupported.verdict == "unsupported"
