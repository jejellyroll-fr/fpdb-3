from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.native_money_evidence import capture_ipoker_money, capture_wpn_money, compare_native_money

WPN = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


def ledger(rows, rake=0, boards=None):
    def money(cents):
        return Decimal(cents) / 100

    return SimpleNamespace(
        players=[(seat, name) for seat, name, _, _ in rows],
        pot=SimpleNamespace(committed={name: money(bet) for _, name, bet, _ in rows}, common={}, returned={}),
        collectees={name: money(award) for _, name, _, award in rows},
        rake=money(rake),
        ipokerBoardAwards=boards,
    )


def test_wpn_native_rows_and_offsetting_mutation():
    source = WPN.read_text(encoding="utf-8")
    evidence = capture_wpn_money(source)
    assert (evidence.status, len(evidence.seats), evidence.declared_awards, evidence.charges) == (
        "captured",
        6,
        47700,
        300,
    )
    assert evidence.fees is not None
    assert (evidence.fees.rake, evidence.fees.jackpot) == (276, 24)
    hand = ledger(
        [
            (1, "Hero", 0, 0),
            (2, "Player0", 8000, 19850),
            (3, "Player1", 12000, 23850),
            (4, "Player2", 8000, 0),
            (5, "Player3", 8000, 0),
            (6, "Player4", 12000, 4000),
        ],
        rake=300,
    )
    result = compare_native_money(hand, evidence)
    assert result.status == "balanced", result
    hand.pot.committed["Player0"] += Decimal("0.01")
    hand.pot.committed["Player1"] -= Decimal("0.01")
    result = compare_native_money(hand, evidence)
    assert result.status == "conflicting"
    assert [(s, f) for s, f, _, _ in result.differences] == [(2, "bet"), (3, "bet")]


def test_ipoker_native_board_rows_and_missing_charge():
    evidence = capture_ipoker_money(RIT_FILE)
    assert (evidence.status, len(evidence.seats), evidence.declared_awards, evidence.charges) == (
        "captured",
        4,
        91374,
        None,
    )
    hand = ledger(
        [
            (1, "opp_seat1", 700, 0),
            (3, "opp_seat3", 45362, 45687),
            (5, "opp_seat5", 61650, 45687),
            (6, "hero_seat6", 200, 0),
        ],
        boards={"opp_seat3": [Decimal("456.87"), Decimal(0)], "opp_seat5": [Decimal(0), Decimal("456.87")]},
    )
    result = compare_native_money(hand, evidence)
    assert result.status == "totals_balanced", result
    hand.ipokerBoardAwards["opp_seat3"] = [Decimal("0"), Decimal("456.87")]
    result = compare_native_money(hand, evidence)
    assert result.status == "conflicting"
    assert [f for _, f, _, _ in result.differences] == ["board1", "board2"]


def test_missing_or_conflicting_native_evidence_is_not_balanced():
    assert capture_wpn_money("").status == "unsupported"
    assert capture_ipoker_money("<session>").status == "insufficient"
    assert (
        capture_ipoker_money('<!DOCTYPE session [<!ENTITY x "value">]><session>&x;</session>').status == "insufficient"
    )
    wrong = RIT_FILE.replace('board1win="€456,87"', 'board1win="€456,86"', 1)
    assert capture_ipoker_money(wrong).reason == "native_board_award_mismatch"


def test_wpn_net_refund_and_unresolved_ledger_actor():
    evidence = capture_wpn_money(WPN.read_text(encoding="utf-8"))
    hand = ledger([(s.seat, s.name, s.bet, s.award) for s in evidence.seats], rake=300)
    hand.pot.returned["Player0"] = Decimal("20")
    assert compare_native_money(hand, evidence).status == "balanced"
    hand.pot.committed["unknown"] = Decimal("10")
    hand.collectees["unknown"] = Decimal("10")
    assert compare_native_money(hand, evidence).reason == "unresolved_ledger_actor"


def test_ipoker_uses_gross_bets_with_returns():
    evidence = capture_ipoker_money(RIT_FILE)
    hand = ledger(
        [(s.seat, s.name, s.bet, s.award) for s in evidence.seats],
        boards={s.name: [Decimal(v) / 100 for v in s.boards] for s in evidence.seats},
    )
    hand.pot.committed["opp_seat5"] -= Decimal("20")
    hand.pot.returned["opp_seat5"] = Decimal("20")
    assert compare_native_money(hand, evidence).status == "totals_balanced"
