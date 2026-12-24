"""Exercise TourneyTypes persistence on explicitly requested disposable servers.

The standard live-test environment must point at disposable databases. Like
the other backend integration tests, this test replaces their schemas.
"""

import os
from contextlib import closing, nullcontext
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.database_tournaments import DatabaseTournamentsMixin
from fpdb_3_legacy.SQL import Sql
from tests.test_database_backend_integration import _connection, _create_schema, _enabled_backends
from tests.test_tourney_type_identity import tournament


def require_disposable_backend(backend):
    if backend not in _enabled_backends():
        pytest.skip(f"live {backend} service not requested")
    prefix = "FPDB_POSTGRES" if backend == "postgresql" else "FPDB_MYSQL"
    if os.environ.get(f"{prefix}_DB") != "fpdb_cert" or os.environ.get(f"{prefix}_HOST") != "127.0.0.1":
        pytest.skip("requires a loopback-only disposable fpdb_cert database")


class LiveTournamentStore(DatabaseTournamentsMixin):
    """Use the production persistence methods with a real driver connection."""

    insert_returning_id = Database.insert_returning_id
    get_last_insert_id = Database.get_last_insert_id
    get_cursor = Database.get_cursor
    MYSQL_INNODB, PGSQL, SQLITE = Database.MYSQL_INNODB, Database.PGSQL, Database.SQLITE

    def __init__(self, connection, backend):
        from fpdb_3_legacy.dialects import dialect_for_server

        self.connection = connection
        self.backend = dialect_for_server(backend).backend_id
        self.sql = Sql(db_server=backend)
        self.ttold, self.ttnew = set(), set()
        self.printdata = False


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
@pytest.mark.parametrize("cached", [False, True])
def test_tourney_type_identity_on_live_backend(backend, cached):
    require_disposable_backend(backend)

    with _connection(backend) as connection:
        _create_schema(connection, backend)
        with closing(connection.cursor()) as cursor:
            cursor.execute("INSERT INTO Sites(id, name, code) VALUES (%s, %s, %s)", (2, "Room", "RM"))
            cursor.execute("INSERT INTO Sites(id, name, code) VALUES (%s, %s, %s)", (3, "Other", "OT"))
        connection.commit()
        store = LiveTournamentStore(connection, backend)
        ids = {}
        with store.tourney_lookups_for_file() if cached else nullcontext():
            for number, amount in enumerate((None, 0, 4200, None, 0, 4200), 101):
                type_id = store.createOrUpdateTourneyType(tournament(number, amount))
                ids.setdefault(amount, type_id)
                assert type_id == ids[amount]
                with closing(connection.cursor()) as cursor:
                    cursor.execute(
                        "INSERT INTO Tourneys(siteTourneyNo, tourneyTypeId) VALUES (%s, %s)",
                        (number, type_id),
                    )
        assert len(set(ids.values())) == 3
        connection.commit()
        with closing(connection.cursor()) as cursor:
            cursor.execute("SELECT COUNT(*) FROM TourneyTypes")
            assert cursor.fetchone() == (3,)
            cursor.execute("SELECT COUNT(*) FROM Tourneys")
            assert cursor.fetchone() == (6,)
        # A late summary with a known zero must relink the original tourney.
        known = store.createOrUpdateTourneyType(tournament(101, 0))
        assert known == ids[0]
        with closing(connection.cursor()) as cursor:
            cursor.execute("SELECT tourneyTypeId FROM Tourneys WHERE siteTourneyNo = %s", (101,))
            assert cursor.fetchone() == (known,)
        connection.rollback()
        with closing(connection.cursor()) as cursor:
            cursor.execute("SELECT tourneyTypeId FROM Tourneys WHERE siteTourneyNo = %s", (101,))
            assert cursor.fetchone() == (ids[None],)
        # Independent connection proves committed IDs survive a reconnect.
        with _connection(backend) as reopened:
            other = LiveTournamentStore(reopened, backend)
            for amount, expected in ids.items():
                assert other.createOrUpdateTourneyType(tournament(999, amount)) == expected
            assert other.createOrUpdateTourneyType(tournament(998, 4200, siteId=3)) not in ids.values()
            reopened.rollback()


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_native_tournament_import_and_reimport_on_live_backend(backend, tmp_path, monkeypatch):
    require_disposable_backend(backend)

    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Importer import Importer
    from tests.test_database_backend_integration import _reset_schema
    from tools.make_demo_db import write_config

    # Never use the working tree's or user's configuration.
    example = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"
    config = Config(file=str(write_config(tmp_path, example)))
    params = config.get_db_parameters()
    prefix = "FPDB_POSTGRES" if backend == "postgresql" else "FPDB_MYSQL"
    database_name = os.environ[f"{prefix}_DB"]
    assert database_name == "fpdb_cert", "Only the dedicated certification database may be reset"
    params.update(
        {
            "db-server": backend,
            "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
            "db-host": os.environ[f"{prefix}_HOST"],
            "db-port": int(os.environ[f"{prefix}_PORT"]),
            "db-databaseName": database_name,
            "db-name": database_name,
            "db-user": os.environ[f"{prefix}_USER"],
            "db-password": os.environ[f"{prefix}_PASSWORD"],
            "db-path": "",
        }
    )
    if backend == "postgresql":
        # Database first attempts a libpq default connection for loopback.
        # Pin that attempt to this same isolated server and database.
        for key in ("HOST", "PORT", "USER", "PASSWORD", "DATABASE"):
            source = "DB" if key == "DATABASE" else key
            monkeypatch.setenv(f"PG{key}", os.environ[f"{prefix}_{source}"])
    config.get_db_parameters = lambda: params
    with _connection(backend) as connection:
        _reset_schema(connection, backend)
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.disconnect()

    history = Path(__file__).resolve().parent / "fixtures/hands/pokerstars/holdem/tournament_pko.txt"

    def run_import():
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.setCallHud(False)
        importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
        importer.addImportFile(str(history), "auto")
        try:
            return importer.runImport()
        finally:
            importer.close()

    stored, duplicates, *rest = run_import()
    assert stored > 0 and duplicates == 0
    assert rest[2] == 0  # errors
    stored_again, duplicates_again, *rest = run_import()
    assert (stored_again, duplicates_again, rest[2]) == (0, stored, 0)
    db = Database(config)
    try:
        with closing(db.get_cursor()) as cursor:
            cursor.execute("SELECT COUNT(*) FROM Hands")
            assert cursor.fetchone() == (stored,)
            cursor.execute("SELECT COUNT(*) FROM Tourneys t JOIN TourneyTypes tt ON t.tourneyTypeId = tt.id")
            assert cursor.fetchone()[0] > 0
    finally:
        db.disconnect()
