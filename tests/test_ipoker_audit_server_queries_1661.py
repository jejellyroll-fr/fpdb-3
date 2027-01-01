"""Run the audit lookup against disposable read-only server transactions."""

import os
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

from tests.test_ipoker_results_audit_1661 import evidence
from tools.audit_ipoker_results_1661 import audit
from tools.wave9_database_parity import _server


class AuditRows:
    def __init__(self, cursor):
        self.cursor = cursor

    def fetchall(self):
        try:
            names = [column[0] for column in self.cursor.description]
            return [dict(zip(names, row, strict=True)) for row in self.cursor.fetchall()]
        finally:
            self.cursor.close()


class AuditConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, params):
        cursor = self.connection.cursor()
        cursor.execute(query.replace("?", "%s"), params)
        return AuditRows(cursor)


ENGINES = list(filter(None, os.environ.get("FPDB_1661_TEST_ENGINES", "").split(",")))


@pytest.mark.parametrize("engine", ENGINES or [pytest.param(None, marks=pytest.mark.skip(reason="opt-in servers"))])
@pytest.mark.parametrize("cache", [False, True])
def test_read_only_audit_ignores_cache_on_server(engine, cache):
    if engine not in {"postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable server")
    with tempfile.TemporaryDirectory(prefix="fpdb-1661-", dir="/tmp" if os.name == "posix" else None) as temp:
        with _server(engine, Path(temp)) as params:
            if engine == "postgresql":
                import psycopg

                connection = psycopg.connect(host=params["db-host"], port=params["db-port"],
                                             user=params["db-user"], password=params["db-password"],
                                             dbname=params["db-databaseName"], autocommit=True)
                readonly_error = psycopg.errors.ReadOnlySqlTransaction
            else:
                import pymysql

                connection = pymysql.connect(host=params["db-host"], port=params["db-port"],
                                            user=params["db-user"], password=params["db-password"],
                                            database=params["db-databaseName"], autocommit=True)
                readonly_error = pymysql.err.OperationalError
            with closing(connection), closing(connection.cursor()) as cursor:
                rank = '"rank"' if engine == "postgresql" else "`rank`"
                statements = [
                    "CREATE TABLE Sites(id INTEGER, name VARCHAR(50))",
                    "CREATE TABLE Players(id INTEGER, siteId INTEGER, name VARCHAR(50))",
                    "CREATE TABLE TourneyTypes(id INTEGER, siteId INTEGER, buyin INTEGER, fee INTEGER, currency VARCHAR(8))",
                    "CREATE TABLE Tourneys(id INTEGER, tourneyTypeId INTEGER, siteTourneyNo INTEGER)",
                    f"CREATE TABLE TourneysPlayers(id INTEGER, tourneyId INTEGER, playerId INTEGER, entryId INTEGER, "
                    f"{rank} INTEGER, winnings INTEGER, winningsCurrency VARCHAR(8))",
                    "INSERT INTO Sites VALUES (1,'iPoker'),(2,'Other')",
                    "INSERT INTO Players VALUES (1,1,'Hero'),(2,2,'Hero')",
                    "INSERT INTO TourneyTypes VALUES (1,1,550,0,'USD'),(2,2,500,50,'USD')",
                    "INSERT INTO Tourneys VALUES (1,1,123),(2,1,124),(3,2,123)",
                    "INSERT INTO TourneysPlayers VALUES (1,1,1,NULL,8,11392,'USD'),"
                    "(2,2,1,NULL,1,0,'USD'),(3,3,2,NULL,8,0,'USD')",
                ]
                if cache:
                    statements.extend(["CREATE TABLE HudCache(playerId INTEGER, winnings INTEGER)",
                                       "INSERT INTO HudCache VALUES (1,999999)"])
                for statement in statements:
                    cursor.execute(statement)
                cursor.execute("BEGIN READ ONLY" if engine == "postgresql" else "START TRANSACTION READ ONLY")
                report = audit(AuditConnection(connection), [evidence(), evidence()])
                assert report["counts"] == {"different": 1, "unchanged": 0, "unresolved": 0}
                assert report["findings"][0]["differences"]["fee"]["delta_minor"] == 50
                assert report["findings"][0]["shared_tournaments"] == 2
                missing = audit(AuditConnection(connection), [{**evidence(), "entry_id": 2}])
                assert missing["findings"][0]["reason"] == "missing_match"
                with pytest.raises(readonly_error) as error:
                    cursor.execute("DELETE FROM Tourneys")
                if engine != "postgresql":
                    assert error.value.args[0] == 1792
                connection.rollback()
                cursor.execute("SELECT COUNT(*) FROM Tourneys")
                assert cursor.fetchone()[0] == 3
