"""Reconcile stored chip flows without attributing rake to a player."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.chip_flows import (
    FlowFilter,
    FlowUnit,
    HandLedger,
    SeatLedger,
    aggregate_flows,
    load_flows,
    reconcile_flow,
)
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden

USD = FlowUnit("cash", "USD")


def ledger(hand=1):
    return HandLedger(hand, USD, (SeatLedger(11, 1, 100, 0), SeatLedger(22, 2, 100, 195)), 200, 5)


def test_heads_up_net_does_not_assign_the_fee():
    result = reconcile_flow(ledger())
    assert result.reason is None
    assert (result.heads_up_net.source, result.heads_up_net.target, result.heads_up_net.amount) == (11, 22, 95)
    assert [s.net for s in result.ledger.seats] == [-100, 95]
    assert sum(s.net for s in result.ledger.seats) + result.ledger.charges == 0
    assert reconcile_flow(replace(ledger(), seats=tuple(reversed(ledger().seats)))).heads_up_net == result.heads_up_net
    assert sum(e.amount for e in result.edges if e.kind == "contribution") == 200


def test_refunds_ties_walks_and_odd_chips():
    refund = HandLedger(2, USD, (SeatLedger(11, 1, 100, 195, 160, 60), SeatLedger(22, 2, 100, 0)), 200, 5)
    assert reconcile_flow(refund).heads_up_net.amount == 95
    tie = HandLedger(3, USD, (SeatLedger(11, 1, 50, 50), SeatLedger(22, 2, 51, 51)), 101, 0)
    assert reconcile_flow(tie).heads_up_net is None
    walk = HandLedger(4, USD, (SeatLedger(11, 1, 50, 0), SeatLedger(22, 2, 50, 100)), 100, 0)
    assert reconcile_flow(walk).heads_up_net.amount == 50
    broken = replace(refund, seats=(replace(refund.seats[0], returned=59), refund.seats[1]))
    assert reconcile_flow(broken).reason == "return_mismatch"


def test_multiway_split_and_side_pots_keep_pot_nodes_and_exact_sources():
    main = HandLedger(5, USD, (SeatLedger(11, 1, 50, 0), SeatLedger(22, 2, 50, 75),
                               SeatLedger(33, 3, 50, 75)), 150, 0, pot_id=0, board_id=1)
    side = HandLedger(5, USD, (SeatLedger(22, 2, 30, 60), SeatLedger(33, 3, 30, 0)),
                      60, 0, pot_id=1, board_id=2)
    assert reconcile_flow(main).heads_up_net is None
    report = aggregate_flows([main, side])
    assert report.examined == 1 and report.groups[0].resolved == 1
    change = next(e for e in report.groups[0].edges if e.edge.kind == "change" and e.edge.target == 22)
    assert change.hand_ids == (5,)
    assert {(s.pot_id, s.board_id) for s in change.sources} == {(0, 1), (1, 2)}
    with pytest.raises(ValueError, match="Duplicate"):
        aggregate_flows([main, main])
    with pytest.raises(ValueError, match="overlapping"):
        aggregate_flows([replace(main, pot_id=None), replace(side, board_id=None)])
    excluded = aggregate_flows([main, replace(side, charges=1)])
    assert excluded.exclusions == (("not_conserved", 1),) and not excluded.groups


def test_units_and_events_never_mix_and_invalid_data_is_excluded():
    items = [ledger(), replace(ledger(2), unit=FlowUnit("cash", "EUR")),
             replace(ledger(3), unit=FlowUnit("tournament", "chips", 7)),
             replace(ledger(4), unit=FlowUnit("tournament", "chips", 8)),
             replace(ledger(5), charges=None), replace(ledger(6), unsupported="cashout")]
    report = aggregate_flows(items)
    assert len(report.groups) == 4
    assert dict(report.exclusions) == {"cashout": 1, "missing_totals": 1}
    assert reconcile_flow(replace(ledger(), seats=(SeatLedger(11, 1, -1, 0),))).reason == "invalid_amount"
    assert reconcile_flow(replace(ledger(), seats=(SeatLedger(11, 1, 100, 0), SeatLedger(22, 1, 100, 195)))).reason == "ambiguous_seats"
    with pytest.raises(ValueError):
        FlowFilter(date_from="2025-02-01", date_to="2025-01-01")


def test_stored_golden_hands_filter_and_reimport_idempotence(tmp_path):
    config = golden.build_config(tmp_path)
    db = Database(config)
    db.recreate_tables()

    def import_corpus():
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        for path in golden.golden_files():
            importer.addImportFile(str(path), "PokerStars",
                                   source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        importer.runImport()

    import_corpus()
    before, names = load_flows(db, FlowFilter(kind="cash"))
    assert before.examined == 31  # Several golden files contain multiple hands.
    assert before.groups and before.groups[0].resolved > 0 and names
    assert load_flows(db, FlowFilter(kind="tournament"))[0].examined == 0
    assert load_flows(db, FlowFilter(limit=2))[0].examined == 2

    # Exercise the parameter style used by PostgreSQL and MySQL against the
    # same fixture. Live server parity still requires database servers.
    class PercentCursor:
        def __init__(self):
            self.cursor = db.get_cursor()

        def execute(self, query, params):
            self.cursor.execute(query.replace("%s", "?"), params)

        def fetchall(self):
            return self.cursor.fetchall()

    percent_db = SimpleNamespace(sql=SimpleNamespace(query={"placeholder": "%s"}), get_cursor=PercentCursor)
    filters = FlowFilter(date_from="2020-01-01", date_to="2030-12-31", kind="cash", limit=10)
    assert load_flows(percent_db, filters) == load_flows(db, filters)
    import_corpus()
    after, _ = load_flows(db, FlowFilter(kind="cash"))
    assert after == before


def test_local_calendar_boundaries_follow_dst():
    from zoneinfo import ZoneInfo

    from fpdb_3_legacy.chip_flows import _date_boundary

    zone = ZoneInfo("America/New_York")
    assert _date_boundary("2026-03-08", local=True, zone=zone) == "2026-03-08 05:00:00"
    assert _date_boundary("2026-03-08", next_day=True, local=True, zone=zone) == "2026-03-09 04:00:00"
    assert _date_boundary("2026-11-01", local=True, zone=zone) == "2026-11-01 04:00:00"
    assert _date_boundary("2026-11-01", next_day=True, local=True, zone=zone) == "2026-11-02 05:00:00"
