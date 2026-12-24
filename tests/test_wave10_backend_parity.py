"""Disposable-backend parity for the two historical A-5 decision ledgers.

Live backends require an explicitly named Wave 10 scratch database. This test
recreates its tables, so ordinary database names are rejected.
"""

import os
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import _matches_draw_number, run_draw_advantage_research
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    ("KingsClub", ROOT / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"),
    ("Merge", ROOT / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"),
)


def _config(tmp_path, backend):
    config = golden.build_config(tmp_path)
    if backend == "sqlite":
        return config
    prefix = "FPDB_POSTGRES" if backend == "postgresql" else "FPDB_MYSQL"
    if backend not in os.environ.get("FPDB_TEST_DATABASES", "").split(","):
        pytest.skip(f"live {backend} was not requested")
    name = os.environ.get(f"{prefix}_DB", "")
    if not name.startswith("fpdb_wave10_"):
        pytest.fail("live parity requires a dedicated fpdb_wave10_ scratch database")
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": backend,
            "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
            "db-host": os.environ.get(f"{prefix}_HOST", "127.0.0.1"),
            "db-port": int(os.environ[f"{prefix}_PORT"]),
            "db-user": os.environ[f"{prefix}_USER"],
            "db-password": os.environ[f"{prefix}_PASSWORD"],
            "db-databaseName": name,
            "db-path": "",
        }
    )
    return config


def _normalized(report):
    rates = sorted(
        (r.variant, r.draw_number, r.metric, r.numerator, r.denominator, r.unknown, r.unsupported) for r in report.rates
    )
    ledger = sorted(
        (
            str(r["site_hand_id"]),
            r["player_id"],
            r["draw_number"],
            r["action_no"],
            r["metric"],
            r["state"],
            r["numerator"],
            r["reason"],
        )
        for r in report.decision_ledger
    )
    return rates, ledger


def _exercise(config):
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    try:
        for site, path in SOURCES:
            importer.addImportFile(str(path), site)
            assert importer.runImport()[0] == 1
        initial = run_draw_advantage_research(database, {})
        assert initial.coverage["loaded_hands"] == 2
        assert len(initial.rates) == 21
        observed = [
            (r.numerator, r.denominator) for r in initial.rates if r.metric == "fold_vs_pat" and r.draw_number == 3
        ]
        assert observed == [(1, 1)]
        expected = _normalized(initial)
        for draw_number in (1, 2, 3, 4):
            filtered = run_draw_advantage_research(database, {"draw_number": [draw_number, draw_number]})
            rates, ledger = _normalized(filtered)
            assert rates == [row for row in expected[0] if row[1] == draw_number]
            assert ledger == [row for row in expected[1] if row[2] == draw_number]
        _check_draw_evidence_filters(database, initial)
        for site, path in SOURCES:
            importer.addImportFile(str(path), site)
        assert importer.runImport()[0] == 0
        database.rebuild_cache(None, None, "HudCache")
        database._run_feature_migrations()
        database._run_feature_migrations()
        rebuilt = run_draw_advantage_research(database, {})
        assert _normalized(rebuilt) == expected
        return expected
    finally:
        importer.close()
        database.disconnect()


def _check_draw_evidence_filters(database, initial):
    counts = sorted({row["cards_drawn"] for row in initial.decision_ledger if row["cards_drawn"] is not None})
    assert counts
    cases = (
        ({"draw_count_known": True}, lambda row: row["cards_drawn"] is not None),
        ({"draw_count_known": False}, lambda row: row["cards_drawn"] is None),
        ({"cards_drawn": [counts[0], counts[0]]}, lambda row: row["cards_drawn"] == counts[0]),
        ({"cards_drawn": {"is_null": True}}, lambda row: row["cards_drawn"] is None),
    )
    for filters, matches in cases:
        filtered = run_draw_advantage_research(database, filters)
        assert list(filtered.decision_ledger) == [row for row in initial.decision_ledger if matches(row)]


@pytest.fixture(scope="module")
def sqlite_reference(tmp_path_factory):
    return _exercise(_config(tmp_path_factory.mktemp("wave10-reference"), "sqlite"))


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql"])
def test_native_a5_parity_after_reimport_and_rebuild(tmp_path, backend, sqlite_reference):
    assert _exercise(_config(tmp_path, backend)) == sqlite_reference


@pytest.mark.parametrize(
    ("number", "value", "expected"),
    [
        (1, [None, 2], True),
        (3, [1, 2], False),
        (2, {"min": 2}, True),
        (2, {"is_null": True}, False),
        (2, {"is_null": False}, True),
    ],
)
def test_draw_number_filter_matches_betting_round(number, value, expected):
    assert _matches_draw_number(number, value) is expected


def test_draw_number_filter_rejects_malformed_range():
    with pytest.raises(ValueError, match="draw number filter"):
        _matches_draw_number(1, "2")
