"""Disposable-backend parity for the two historical A-5 decision ledgers.

Live backends require an explicitly named, empty Wave 10 scratch database.
Existing schemas are never dropped by this test.
"""

import json
import os
import shutil
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import _matches_draw_number, run_draw_advantage_research
from fpdb_3_legacy.research_draw_batch import BatchHandLoader
from fpdb_3_legacy.research_draw_stream import open_draw_research
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    ("KingsClub", ROOT / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"),
    ("Merge", ROOT / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"),
)


def _config(tmp_path, backend):
    config = golden.build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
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


def _fixed_limit_evidence(database):
    from fpdb_3_legacy.fixed_limit_profiles import FixedLimitProfile, FixedLimitProfileRules

    def profile(hand):
        small = Decimal(str(hand.gametype["bb"]))
        return FixedLimitProfile(
            "synthetic",
            hand.gametype["category"],
            "ring",
            "1634-sql-v1",
            tuple((street, small * multiplier) for street, multiplier in enumerate((1, 1, 2, 2))),
            FixedLimitProfileRules(4, False, Decimal(".75"), heads_up_timing="never", cumulative_short_all_ins=True),
            "synthetic SQL certification",
        )

    report = run_draw_advantage_research(database, {}, rule_profile_for_hand=profile)
    rows = sorted(
        (
            str(row["site_hand_id"]),
            row["player_id"],
            row["action_no"],
            row["metric"],
            row["rule_version"],
            json.dumps(row["fixed_limit_facts"], sort_keys=True),
        )
        for row in report.decision_ledger
    )
    assert rows and all(row[4] == "1634-sql-v1" for row in rows)
    assert all(json.loads(row[5])["all_in_full_bet_fraction"] == "0.75" for row in rows)
    return rows


def _require_empty_live_database(database, backend):
    cursor = database.get_cursor()
    query = (
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = current_schema()"
        if backend == "postgresql"
        else "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()"
    )
    cursor.execute(query)
    if cursor.fetchone()[0]:
        raise RuntimeError("Refusing a nonempty Wave 10 scratch database")


def _open_scratch_database(config):
    params = config.get_db_parameters()
    backend = params["db-server"]
    if backend == "sqlite":
        if Path(params["db-databaseName"]).exists():
            raise RuntimeError("Refusing an existing SQLite database")
        return Database(config)

    # Connect without the application startup migrations. Never call
    # recreate_tables on a server database, even after the emptiness check.
    database = Database(config, autoconnect=False)
    try:
        database.connect(
            backend=params["db-backend"],
            host=params["db-host"],
            port=params["db-port"],
            database=params["db-databaseName"],
            user=params["db-user"],
            password=params["db-password"],
            create=False,
        )
        # A missing Settings table can leave a PostgreSQL transaction failed.
        database.rollback()
        _require_empty_live_database(database, backend)
        database.create_tables()
        database.createAllIndexes()
        database.commit()
        from fpdb_3_legacy import analytics_lifecycle

        analytics_lifecycle.bootstrap_meta(database)
    finally:
        database.disconnect()
    return Database(config)


def _reimport_sources(config, tmp_path, database):
    # A new importer and new filenames force a full second parse. Reusing
    # the importer would retain file offsets and could skip the hands.
    duplicate_importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    duplicate_importer.database.disconnect()
    duplicate_importer.database = database
    try:
        for index, (site, path) in enumerate(SOURCES):
            copy = tmp_path / f"reimport-{index}.txt"
            shutil.copyfile(path, copy)
            assert duplicate_importer.addImportFile(str(copy), site)
            result = duplicate_importer.runImport()
            assert result[:5] == (0, 1, 0, 0, 0)
    finally:
        # The test owns the shared database until the rebuild finishes.
        duplicate_importer.database = None
        duplicate_importer.close()


def _exercise(config, tmp_path):
    database = _open_scratch_database(config)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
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
        with open_draw_research(database, {}, batch_size=1) as snapshot:
            assert snapshot.materialize() == initial
        policy_evidence = _fixed_limit_evidence(database)
        for draw_number in (1, 2, 3, 4):
            filtered = run_draw_advantage_research(database, {"draw_number": [draw_number, draw_number]})
            rates, ledger = _normalized(filtered)
            assert rates == [row for row in expected[0] if row[1] == draw_number]
            assert ledger == [row for row in expected[1] if row[2] == draw_number]
        _check_draw_evidence_filters(database, initial)
        _reimport_sources(config, tmp_path, database)
        database.rebuild_cache(None, None, "HudCache")
        database._run_feature_migrations()
        database._run_feature_migrations()
        rebuilt = run_draw_advantage_research(database, {})
        assert _normalized(rebuilt) == expected
        with open_draw_research(database, {}, batch_size=2) as snapshot:
            assert snapshot.materialize() == rebuilt
        assert _fixed_limit_evidence(database) == policy_evidence
        # These two A-5 hands normally select the individual path. Force the
        # same data through a single batch on each disposable CI backend.
        ids = sorted({row["database_hand_id"] for row in rebuilt.decision_ledger})
        assert len(ids) == 2
        loader = BatchHandLoader(database, ids)
        assert run_draw_advantage_research(database, {}, load_hand=loader) == rebuilt
        assert loader.batch is not None and not loader.batch.disabled
        assert len(loader.batch._buffers) == 8
        return expected, policy_evidence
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
    tmp_path = tmp_path_factory.mktemp("wave10-reference")
    return _exercise(_config(tmp_path, "sqlite"), tmp_path)


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql"])
def test_native_a5_parity_after_reimport_and_rebuild(tmp_path, backend, sqlite_reference):
    assert _exercise(_config(tmp_path, backend), tmp_path) == sqlite_reference


def test_existing_sqlite_database_is_preserved(tmp_path):
    config = _config(tmp_path, "sqlite")
    path = Path(config.get_db_parameters()["db-databaseName"])
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE sentinel (value TEXT)")
        connection.execute("INSERT INTO sentinel VALUES ('keep')")
    with pytest.raises(RuntimeError, match="Refusing an existing SQLite database"):
        _open_scratch_database(config)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT value FROM sentinel").fetchall() == [("keep",)]


def test_wave10_uses_shipped_configuration(tmp_path):
    assert Path(_config(tmp_path, "sqlite").file).resolve() == ROOT / "HUD_config.xml.example"
    with pytest.raises(FileNotFoundError):
        golden.build_config(tmp_path, config_file=tmp_path / "missing.xml")


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_nonempty_server_database_is_rejected(backend):
    from unittest.mock import Mock

    database = Mock()
    database.get_cursor.return_value.fetchone.return_value = (1,)
    with pytest.raises(RuntimeError, match="nonempty"):
        _require_empty_live_database(database, backend)
    database.create_tables.assert_not_called()
    database.recreate_tables.assert_not_called()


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
