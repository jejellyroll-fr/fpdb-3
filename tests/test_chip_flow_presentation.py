"""Presentation aggregates signed slices before classifying a hand."""

from fpdb_3_legacy.chip_flow_presentation import balance_edges, selection_key
from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows


def test_balance_classifies_per_hand_and_retains_slice_sources():
    unit = FlowUnit("cash", "EUR")
    main = HandLedger(5, unit, (SeatLedger(1, 1, 50, 0), SeatLedger(2, 2, 50, 75),
                               SeatLedger(3, 3, 50, 75)), 150, 0, pot_id=0, board_id=1)
    side = HandLedger(5, unit, (SeatLedger(2, 2, 30, 60), SeatLedger(3, 3, 30, 0)),
                      60, 0, pot_id=1, board_id=2)
    group = aggregate_flows([main, side]).groups[0]
    edges = balance_edges(group)
    loss = next(e for e in edges if e.edge.source == 3)
    gain = next(e for e in edges if e.edge.target == 2)
    assert loss.edge.amount == 5 and loss.hand_ids == (5,)
    assert gain.edge.amount == 55 and gain.hand_ids == (5,)
    assert len(loss.sources) == len(gain.sources) == 2
    assert selection_key(unit, "change", loss) != selection_key(unit, "change", gain)


def test_balance_zero_hand_keeps_sources():
    unit = FlowUnit("cash", "EUR")
    a = HandLedger(7, unit, (SeatLedger(1, 1, 10, 0), SeatLedger(2, 2, 10, 20)), 20, 0, pot_id=1)
    b = HandLedger(7, unit, (SeatLedger(1, 1, 10, 20), SeatLedger(2, 2, 10, 0)), 20, 0, pot_id=2)
    edges = balance_edges(aggregate_flows([a, b]).groups[0])
    assert len(edges) == 2 and all(e.edge.amount == 0 and e.hand_ids == (7,) for e in edges)
