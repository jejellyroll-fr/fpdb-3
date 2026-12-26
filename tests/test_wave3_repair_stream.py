"""Safety checks for bounded historical previews on disposable SQLite."""

import json
import os
import sqlite3
from contextlib import nullcontext
from pathlib import Path

import pytest

from fpdb_3_legacy import statistical_repair as repair
from tests.test_wave2_statistical_repair import ScratchDatabase, run_repair, snapshot


@pytest.fixture
def db():
    database = ScratchDatabase()
    yield database
    database.connection.close()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE HandsPlayers SET street0_SqueezeChance = 0",
        "DELETE FROM HandsPlayers",
        "SELECT 1; DELETE FROM HandsPlayers",
        "SELECT * FROM HandsPlayers FOR UPDATE",
    ],
)
def test_preview_assessors_cannot_write(db, statement):
    before = snapshot(db)

    def unsafe(view, _hand, _rule):
        view.get_cursor().execute(statement)
        return "unchanged"

    with pytest.raises(ValueError, match="read-only"):
        repair.preview(db, ["squeeze"], assess=unsafe)
    assert snapshot(db) == before


def test_preview_blocks_sql_function_writes_and_restores_sqlite(db):
    before = snapshot(db)

    def mutate():
        db.connection.execute("UPDATE HandsPlayers SET street0_SqueezeChance = 0")
        return 1

    db.connection.create_function("mutate", 0, mutate)

    def unsafe(view, _hand, _rule):
        view.get_cursor().execute("SELECT mutate()").fetchone()
        return "unchanged"

    with pytest.raises(sqlite3.OperationalError, match="user-defined function"):
        repair.preview(db, ["squeeze"], assess=unsafe)
    assert snapshot(db) == before
    assert db.connection.execute("PRAGMA query_only").fetchone() == (0,)
    db.connection.execute("UPDATE HandsPlayers SET street0_SqueezeChance = 0")
    db.rollback()


@pytest.mark.parametrize("statement", [
    "SELECT * FROM Hands FOR NO KEY UPDATE",
    "SELECT * FROM Hands FOR KEY SHARE",
    "SELECT nextval('sequence')",
    "SELECT GET_LOCK('preview', 10)",
])
def test_preview_rejects_locking_and_mutating_selects(db, statement):
    with repair._read_only_view(db) as view:
        with pytest.raises(ValueError, match="read-only"):
            view.get_cursor().execute(statement)


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_assessment_transaction_is_read_only(tmp_path, backend):
    from fpdb_3_legacy.Database import Database
    from tests.helpers import analytics_golden as golden

    filename = os.environ.get("FPDB_W2_SQL_CONFIG")
    if not filename:
        pytest.skip("dedicated server configuration not supplied")
    servers = json.loads(Path(filename).read_text(encoding="utf-8"))
    if backend not in servers:
        pytest.skip("dedicated server not supplied")
    server = servers[backend]
    if not server["database"].startswith("fpdb_w2_") or server["host"] != "127.0.0.1":
        pytest.fail("refusing a non-campaign database")
    root = Path(__file__).resolve().parents[1]
    config = golden.build_config(tmp_path, config_file=root / "HUD_config.xml.example")
    params = config.get_db_parameters()
    pg = backend == "postgresql"
    params.update({
        "db-server": "postgresql" if pg else "mysql",
        "db-backend": Database.PGSQL if pg else Database.MYSQL_INNODB,
        "db-host": server["host"], "db-port": server["port"], "db-user": server["user"],
        "db-password": server["password"], "db-databaseName": server["database"], "db-path": "",
    })
    database = Database(config, autoconnect=False)
    database.connect(backend=params["db-backend"], host=params["db-host"], port=params["db-port"],
                     database=params["db-databaseName"], user=params["db-user"],
                     password=params["db-password"], create=False)
    database.rollback()
    created = False
    try:
        cursor = database.get_cursor()
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = current_schema()"
            if pg else "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()"
        )
        if cursor.fetchone()[0]:
            pytest.fail("refusing a nonempty server database")
        cursor.execute("CREATE TABLE Wave2ReadOnlyProbe (value INTEGER)")
        created = True
        database.commit()
        cursor.execute("INSERT INTO Wave2ReadOnlyProbe VALUES (1)")
        database.commit()
        with pytest.raises(Exception, match="read.only|READ ONLY|read-only"):
            with repair._read_only_view(database) as view:
                guarded = view.get_cursor()
                assert guarded.execute("SELECT value FROM Wave2ReadOnlyProbe").fetchone()[0] == 1
                # Exercise engine enforcement even if a SQL function were to
                # bypass the SELECT syntax filter.
                guarded._cursor.execute("INSERT INTO Wave2ReadOnlyProbe VALUES (2)")
        database.rollback()
        cursor = database.get_cursor()
        cursor.execute("INSERT INTO Wave2ReadOnlyProbe VALUES (3)")
        database.commit()
        cursor.execute("SELECT value FROM Wave2ReadOnlyProbe ORDER BY value")
        assert tuple(cursor.fetchall()) == ((1,), (3,))
    finally:
        database.rollback()
        if created:
            database.get_cursor().execute("DROP TABLE Wave2ReadOnlyProbe")
            database.commit()
        database.close_worker_pool()
        database.disconnect()


def test_streaming_assessor_gets_all_rules_once_per_page(db):
    db.connection.executemany("INSERT INTO Hands VALUES (?)", ((i,) for i in range(3, 601)))
    db.connection.executemany("INSERT INTO HandsPlayers VALUES (?, ?, 0, 0)", ((i, i * 10) for i in range(3, 601)))
    db.connection.executemany(
        "INSERT INTO HandsActions VALUES (?, 1, 1, 0, ?, 1, 0, 0)",
        ((i, i * 10) for i in range(3, 601)),
    )
    calls = []
    queries = []

    def assess_batch(view, hands, rules):
        calls.append((len(hands), tuple(r.name for r in rules)))
        view.get_cursor().execute("SELECT COUNT(*) FROM Hands").fetchone()
        return {(rule.name, hand): "unchanged" for rule in rules for hand in hands}

    db.connection.set_trace_callback(lambda sql: queries.append(sql.split()[0]) if sql.startswith("SELECT") else None)
    try:
        pages = list(repair.preview_batches(db, ["squeeze", "opener_four_bet"], assess_batch=assess_batch))
    finally:
        db.connection.set_trace_callback(None)
    assert [n for n, _ in calls] == [512, 88]
    assert all(rules == ("opener_four_bet", "squeeze") for _, rules in calls)
    assert len(queries) == 10  # versions, three page reads, four source reads, two assessments
    assert len(pages) == 2 and sum(len(page.findings) for page in pages) == 1200
    assert all(f.status == "unchanged" for page in pages for f in page.findings)


def test_stream_rejects_unordered_or_incomplete_assessments(db):
    with pytest.raises(ValueError, match="unique and increasing"):
        list(repair.preview_batches(db, ["squeeze"], [2, 1]))
    with pytest.raises(ValueError, match="incomplete"):
        list(repair.preview_batches(db, ["squeeze"], assess_batch=lambda *_: {}))


@pytest.mark.parametrize("status", ["replay_required", "reimport_required", "unsupported", "insufficient_evidence"])
def test_unresolved_batch_status_cannot_advance_version(db, status):
    def batch(_db, hands, rules):
        return {(rule.name, hand): status for rule in rules for hand in hands}

    plan = repair.preview(db, ["squeeze"], assess_batch=batch)
    with pytest.raises(ValueError, match="Unresolved"):
        run_repair(db, plan, assess=None, assess_batch=batch)
    assert repair.stale_rules(db, ["squeeze"]) == ("squeeze",)


def test_maintenance_lock_excludes_other_writers_and_releases(tmp_path):
    database = ScratchDatabase()
    database.connection.close()
    path = tmp_path / "maintenance.sqlite"
    database.connection = sqlite3.connect(path, timeout=0)
    other = sqlite3.connect(path, timeout=0)
    try:
        database.connection.execute("CREATE TABLE changes (value INTEGER)")
        lock = repair.SQLiteMaintenanceLock(database)
        with lock:
            lock.assert_held(database)
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("INSERT INTO changes VALUES (1)")
        with pytest.raises(RuntimeError, match="not held"):
            lock.assert_held(database)
        other.execute("INSERT INTO changes VALUES (1)")
        other.commit()
    finally:
        other.close()
        database.connection.close()


def test_repair_rejects_unverified_lock(db):
    plan = repair.preview(db, ["squeeze"], assess=lambda *_: "unchanged")
    before = snapshot(db)
    with pytest.raises(ValueError, match="verified database maintenance lock"):
        run_repair(db, plan, maintenance_lock=nullcontext())
    assert snapshot(db) == before


@pytest.mark.parametrize("amount", [-1, "NaN", "Infinity", "invalid"])
def test_invalid_wager_evidence_requires_reimport(db, amount):
    db.get_cursor().execute("UPDATE HandsActions SET amount = ? WHERE handId = 1", (amount,))
    db.commit()
    finding = repair.preview(db, ["squeeze"], assess=lambda *_: "unchanged").findings[0]
    assert (finding.status, finding.reason) == ("reimport_required", "invalid_wager_amount")


@pytest.mark.parametrize(
    "mutation, reason",
    [
        ("UPDATE HandsActions SET actionNo = 2 WHERE handId = 1", "missing_or_duplicate_action_numbers"),
        ("UPDATE HandsActions SET playerId = 99 WHERE handId = 1", "legacy_or_ambiguous_action_identity"),
        ("UPDATE HandsActions SET streetActionNo = 2 WHERE handId = 1", "ambiguous_street_action_sequence"),
        ("INSERT INTO HandsActions SELECT * FROM HandsActions WHERE handId = 1", "missing_or_duplicate_action_numbers"),
    ],
)
def test_invalid_action_evidence_never_reaches_assessor(db, mutation, reason):
    db.get_cursor().execute(mutation)
    db.commit()
    assessed = []

    def assess(_db, hand_id, _rule):
        assessed.append(hand_id)
        return "unchanged"

    finding = repair.preview(db, ["squeeze"], assess=assess).findings[0]
    assert (finding.status, finding.reason) == ("reimport_required", reason)
    assert assessed == [2]
