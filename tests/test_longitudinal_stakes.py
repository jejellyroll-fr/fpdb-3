"""Shared stakes require matching room, game, currency and format."""

from dataclasses import replace
from datetime import datetime

import pytest

from fpdb_3_legacy.longitudinal_stakes import stake_identity, stake_mix
from fpdb_3_legacy.research_longitudinal import HandRow, Window
from fpdb_3_legacy.research_longitudinal_paired import PairedConsent, compare_paired_with_series, export_paired
from tests.test_research_longitudinal_postgres import _seeded_live_database, _skip_unrequested, _sqlite_database


def row(number=1, **changes):
    base = HandRow(number, 1, datetime(2026, 3, 1), 200, 0, False, 0, 100, "USD", "holdem", False,
                   site_id=1, limit_type="nl", max_seats=6)
    return replace(base, **changes)


@pytest.mark.parametrize("changes", [
    {"site_id": 2}, {"game": "omahahi"}, {"currency": "EUR"}, {"tournament": True},
    {"limit_type": "pl"}, {"max_seats": 9}, {"big_blind_minor": 200},
])
def test_equal_numeric_blinds_do_not_make_different_identities_comparable(changes):
    mix = stake_mix([row()], [row(2, **changes)])
    assert len(mix) == 2 and not any(item.comparable for item in mix)
    assert all(item.before is None or item.after is None for item in mix)


def test_shares_and_unknowns_are_distinct_from_zero_results():
    mix = stake_mix([row(), row(2, profit_minor=0), row(3, site_id=None)],
                    [row(4, profit_minor=0), row(5, big_blind_minor=200)])
    shared = next(item for item in mix if item.comparable)
    assert shared.before.hands == 2 and shared.before.share == pytest.approx(2 / 3)
    assert shared.after.profit_bb == 0 and shared.after.bb_per_100 == 0
    unknown = next(item for item in mix if item.key is None)
    assert unknown.before.profit_bb is None and not unknown.comparable
    assert stake_identity(row(big_blind_minor=0)) is None


def _check_scope(db):
    windows = (Window(datetime(2026, 3, 1), datetime(2026, 3, 2)),
               Window(datetime(2026, 3, 2), datetime(2026, 3, 6)))
    filters = {"player": ["Hero"]}
    consent = PairedConsent(True, "Synthetic")
    all_report, all_curves = compare_paired_with_series(db, filters, *windows, consent=consent)
    shared, = [item.key for item in all_curves.stakes if item.comparable]
    scoped = {**filters, **shared.filters()}
    report, curves = compare_paired_with_series(db, scoped, *windows, consent=consent)
    assert (report.before.hands, report.after.hands) == (8, 2)
    assert report.after.uncertainty != all_report.after.uncertainty
    assert report.interval != all_report.interval
    assert sum(len(s.hand_ids) for s in curves.after) == 2
    exported = export_paired(db, scoped, *windows, consent=consent)
    assert exported.document["population"]["criteria"]["site_id"] == "[redacted]"
    assert exported.document["population"]["criteria"]["player"] == "[redacted]"
    return report.as_dict(), curves.stakes


@pytest.mark.integration
def test_shared_stake_matches_postgresql(tmp_path):
    _skip_unrequested("postgresql")
    sqlite = _sqlite_database(tmp_path)
    try:
        expected = _check_scope(sqlite)
        with _seeded_live_database("postgresql") as live:
            assert _check_scope(live) == expected
    finally:
        sqlite.disconnect()


def test_shared_stake_recomputes_all_outputs_on_sqlite(tmp_path):
    sqlite = _sqlite_database(tmp_path)
    try:
        _check_scope(sqlite)
    finally:
        sqlite.disconnect()


@pytest.mark.parametrize("currency", ["play", "mBTC"])
def test_shared_stake_filters_preserve_stored_currency_spelling(tmp_path, currency):
    db = _sqlite_database(tmp_path)
    try:
        cursor = db.get_cursor()
        cursor.execute("UPDATE Gametypes SET currency = ?", (currency,))
        db.commit()
        windows = (Window(datetime(2026, 3, 1), datetime(2026, 3, 2)),
                   Window(datetime(2026, 3, 2), datetime(2026, 3, 6)))
        filters = {"player": ["Hero"]}
        consent = PairedConsent(True, "Synthetic")
        comparison, curves = compare_paired_with_series(db, filters, *windows, consent=consent)
        shared_mix, = [item for item in curves.stakes if item.comparable]
        shared = shared_mix.key
        assert shared is not None and shared_mix.before is not None and shared_mix.after is not None
        assert shared.currency == currency
        scoped, _ = compare_paired_with_series(db, {**filters, **shared.filters()}, *windows, consent=consent)
        assert (scoped.before.hands, scoped.after.hands) == (shared_mix.before.hands, shared_mix.after.hands)
        assert scoped.after.hands < comparison.after.hands
        assert scoped.before.hands and scoped.after.hands
    finally:
        db.disconnect()
