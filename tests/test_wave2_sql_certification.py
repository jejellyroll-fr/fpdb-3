"""Paired synthetic decisions through import, persistence and cache rebuild.

Server databases must be explicitly supplied as empty, disposable fpdb_w2_ databases.
"""

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from string import Template

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture

ROOT = Path(__file__).resolve().parents[1]
FIELDS = (
    "street0AggrChance",
    "street0Aggr",
    "street0_FoldTo3BChance",
    "street0_FoldTo3BDone",
    "street0_4BChance",
    "street0_4BDone",
)


def _history(number, stack):
    all_in = " and is all-in" if stack == 1 else ""
    return f"""PokerStars Game #{number}: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Synthetic Wave 2' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: folds
Big: raises $0.70 to $1{all_in}
Btn: folds
Uncalled bet ($0.70) returned to Big
Big collected $0.65 from pot
*** SUMMARY ***
Total pot $0.65 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($0.65)
"""


def _config(tmp_path, backend):
    config = golden.build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    params = config.get_db_parameters()
    if backend != "sqlite":
        filename = os.environ.get("FPDB_W2_SQL_CONFIG")
        if not filename:
            pytest.skip("dedicated server configuration not supplied")
        servers = json.loads(Path(filename).read_text(encoding="utf-8"))
        if backend not in servers:
            pytest.skip(f"dedicated {backend} server not supplied")
        server = servers[backend]
        if not server["database"].startswith("fpdb_w2_") or server["host"] != "127.0.0.1":
            pytest.fail("refusing a non-campaign database")
        pg = backend == "postgresql"
        params.update(
            {
                "db-server": "postgresql" if pg else "mysql",
                "db-backend": Database.PGSQL if pg else Database.MYSQL_INNODB,
                "db-host": server["host"],
                "db-port": server["port"],
                "db-user": server["user"],
                "db-password": server["password"],
                "db-databaseName": server["database"],
                "db-path": "",
            }
        )
    settings = config.get_import_parameters()
    settings["cacheSessions"] = True
    config.get_import_parameters = lambda: settings
    return config


def _server_connection(config):
    p = config.get_db_parameters()
    db = Database(config, autoconnect=False)
    try:
        db.connect(
            backend=p["db-backend"],
            host=p["db-host"],
            port=p["db-port"],
            database=p["db-databaseName"],
            user=p["db-user"],
            password=p["db-password"],
            create=False,
        )
        # The missing Settings table may have aborted a PostgreSQL transaction.
        db.rollback()
        return db
    except BaseException:
        db.disconnect()
        raise


class _RecordingCursor:
    """Record successful CREATE TABLE statements during this test's setup."""

    def __init__(self, cursor, created, backend):
        self.cursor = cursor
        self.created = created
        self.backend = backend

    def __getattr__(self, name):
        return getattr(self.cursor, name)

    def execute(self, statement, *args, **kwargs):
        match = re.match(
            r'^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<quote>[`"]?)(?P<name>[A-Za-z_][A-Za-z_0-9]*)(?P=quote)\s*\(',
            statement,
            re.I,
        )
        if match:
            # An existing table must never be recorded as ours.
            statement = re.sub(r"(CREATE\s+TABLE\s+)IF\s+NOT\s+EXISTS\s+", r"\1", statement, count=1, flags=re.I)
        result = self.cursor.execute(statement, *args, **kwargs)
        if match:
            name = match["name"]
            if self.backend == "postgresql" and not match["quote"]:
                name = name.lower()
            self.created.append(name)
        return result


@contextmanager
def _record_created_tables(db, created, backend):
    get_cursor = db.get_cursor
    db.get_cursor = lambda *args, **kwargs: _RecordingCursor(get_cursor(*args, **kwargs), created, backend)
    try:
        yield
    finally:
        del db.get_cursor


def _require_empty_server(db, backend):
    cursor = db.get_cursor()
    if backend == "postgresql":
        queries = (
            "SELECT COUNT(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND c.relkind IN ('r','p','v','m','S','f')",
            "SELECT COUNT(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = current_schema()",
            "SELECT COUNT(*) FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
            "WHERE n.nspname = current_schema() AND t.typtype IN ('e','d','r','m')",
        )
    else:
        queries = (
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()",
            "SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema = DATABASE()",
            "SELECT COUNT(*) FROM information_schema.events WHERE event_schema = DATABASE()",
        )
    for query in queries:
        cursor.execute(query)
        if cursor.fetchone()[0]:
            pytest.fail("refusing a nonempty server database")


def _open(config, backend, created):
    if backend == "sqlite":
        if Path(config.get_db_parameters()["db-databaseName"]).exists():
            pytest.fail("refusing an existing SQLite database")
        db = Database(config)
        db.recreate_tables()
        return db
    db = _server_connection(config)
    try:
        _require_empty_server(db, backend)
        with _record_created_tables(db, created, backend):
            db.create_tables()
            db.createAllIndexes()
            db.commit()
            from fpdb_3_legacy import analytics_lifecycle

            analytics_lifecycle.bootstrap_meta(db)
    finally:
        db.disconnect()
    return Database(config)


def _remove_created_tables(config, backend, created):
    """Drop only tables whose CREATE succeeded, including after a setup failure."""
    if not created:
        return
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) for name in created):
        raise ValueError("invalid recorded table identifier")
    from fpdb_3_legacy.dialects import dialect_for_backend

    db = _server_connection(config)
    try:
        cursor = db.get_cursor()
        quote = dialect_for_backend(db.backend).quote_identifier
        tables = [quote(name) for name in reversed(created)]
        # SQL identifiers cannot be bound as values. Only validated, dialect-
        # quoted names recorded from successful CREATE statements reach here.
        drop = Template("DROP TABLE IF EXISTS $tables")
        if backend == "postgresql":
            # Drop together to satisfy internal foreign keys. Without CASCADE,
            # dependencies outside the test's tables cause a safe failure.
            cursor.execute(drop.substitute(tables=", ".join(tables)))
        else:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            try:
                for table in tables:
                    cursor.execute(drop.substitute(tables=table))
            finally:
                cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        db.commit()
    finally:
        db.disconnect()


def _import(db, config, path):
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = db
    try:
        assert add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


def _verify(db):
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT h.siteHandNo, hp.street0AggrChance, hp.street0Aggr, hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone, hp.street0_4BChance, hp.street0_4BDone FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId JOIN Players p ON p.id = hp.playerId WHERE p.name = 'Btn' ORDER BY h.siteHandNo"
    )
    rows = cursor.fetchall()
    assert [tuple(int(v) for v in row[1:]) for row in rows] == [(1, 1, 1, 1, 0, 0), (1, 1, 1, 1, 1, 0)]
    for query in (
        "SELECT SUM(c.street0AggrChance), SUM(c.street0Aggr), SUM(c.street0_FoldTo3BChance), SUM(c.street0_FoldTo3BDone), SUM(c.street0_4BChance), SUM(c.street0_4BDone) FROM HudCache c JOIN Players p ON p.id = c.playerId WHERE p.name = 'Btn'",
        "SELECT SUM(c.street0AggrChance), SUM(c.street0Aggr), SUM(c.street0_FoldTo3BChance), SUM(c.street0_FoldTo3BDone), SUM(c.street0_4BChance), SUM(c.street0_4BDone) FROM PositionsCache c JOIN Players p ON p.id = c.playerId WHERE p.name = 'Btn'",
    ):
        cursor.execute(query)
        row = cursor.fetchone()
        assert tuple(int(v) for v in row) == (2, 2, 2, 2, 1, 0)


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql84", "mariadb"])
def test_paired_decisions_survive_import_duplicate_rebuild_and_reconnect(tmp_path, backend):
    config = _config(tmp_path, backend)
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_text(_history("99000000005", 1), encoding="utf-8")
    second.write_text(_history("99000000015", 10), encoding="utf-8")
    created = []
    try:
        db = _open(config, backend, created)
        try:
            assert _import(db, config, first)[0] == 1
            assert _import(db, config, second)[0] == 1
            _verify(db)
            duplicate = tmp_path / "duplicate.txt"
            duplicate.write_bytes(first.read_bytes())
            assert _import(db, config, duplicate)[1] == 1
            _verify(db)
            for table in ("HudCache", "PositionsCache"):
                db.rebuild_cache(None, None, table)
            _verify(db)
        finally:
            db.disconnect()
        db = Database(config)
        try:
            _verify(db)
        finally:
            db.disconnect()
    finally:
        if backend != "sqlite":
            _remove_created_tables(config, backend, created)


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_cleanup_after_partial_setup(tmp_path, backend, monkeypatch):
    config = _config(tmp_path, backend)
    created = []

    def fail_after_create(db):
        if backend == "postgresql":
            db.get_cursor().execute('CREATE TABLE "Wave2CleanupProbe" (id INTEGER)')
        else:
            db.get_cursor().execute("CREATE TABLE `Wave2CleanupProbe` (id INTEGER)")
        raise RuntimeError("injected setup failure")

    monkeypatch.setattr(Database, "create_tables", fail_after_create)
    try:
        with pytest.raises(RuntimeError, match="injected setup failure"):
            _open(config, backend, created)
        assert created == ["Wave2CleanupProbe"]
    finally:
        _remove_created_tables(config, backend, created)


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_cleanup_preserves_nonempty_database(tmp_path, backend):
    config = _config(tmp_path, backend)
    db = _server_connection(config)
    created = []
    sentinel_created = False
    try:
        _require_empty_server(db, backend)
        cursor = db.get_cursor()
        # CREATE without IF NOT EXISTS guarantees ownership of the sentinel.
        cursor.execute("CREATE TABLE Wave2CleanupSentinel (id INTEGER)")
        db.commit()
        sentinel_created = True
        with pytest.raises(pytest.fail.Exception, match="refusing a nonempty"):
            _open(config, backend, created)
        assert not created
        _remove_created_tables(config, backend, created)
        cursor.execute("SELECT COUNT(*) FROM Wave2CleanupSentinel")
        assert cursor.fetchone()[0] == 0
    finally:
        if sentinel_created:
            db.rollback()
            db.get_cursor().execute("DROP TABLE Wave2CleanupSentinel")
            db.commit()
        db.disconnect()
