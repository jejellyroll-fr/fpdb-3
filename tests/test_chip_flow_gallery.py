"""Synthetic gallery example and its largest loss."""

from fpdb_3_legacy.chip_flow_inspector import inspect_hands
from fpdb_3_legacy.chip_flow_presentation import balance_edges
from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows


def test_gallery_hero_balance_and_largest_loss():
    unit = FlowUnit("cash", "EUR")
    profits = [199] * 51 + [196] + [-476] + [-106] * 30 + [0] * 64
    hands = []
    for i, profit in enumerate(profits):
        hand_id = 85126 if profit == -476 else 86000 + i
        hands.append(HandLedger(hand_id, unit, (SeatLedger(1, 1, 10000, 10000 + profit),
                                                SeatLedger(2, 2, 10000, 10000 - profit)), 20000, 0))
    hands.extend(HandLedger(90000 + i, unit, (), 0, 0) for i in range(9))
    report = aggregate_flows(hands)
    group = report.groups[0]
    hero = [b for b in group.balances if b.player_id == 1]
    assert (report.examined, group.resolved) == (156, 147)
    assert (sum(b.amount for b in hero if b.amount > 0), sum(b.amount > 0 for b in hero)) == (10345, 52)
    assert (sum(b.amount for b in hero if b.amount < 0), sum(b.amount < 0 for b in hero)) == (-3656, 31)
    assert sum(b.amount for b in hero) == 6689
    loss = next(e for e in balance_edges(group) if e.edge.source == 1)
    rows = inspect_hands(loss, balance=True, dates={}, cards={}, order="amount")
    assert (rows[0].hand_id, rows[0].amount) == (85126, -476)
