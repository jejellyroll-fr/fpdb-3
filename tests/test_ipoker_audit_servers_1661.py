"""Read-only iPoker audits on opt-in disposable SQL servers."""

import os
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import pytest

from tests.test_ipoker_results_audit_1661 import evidence
from tools.audit_ipoker_results_1661 import audit, open_server_snapshot

ENGINES = list(filter(None, os.environ.get("FPDB_1661_TEST_ENGINES", "").split(",")))


def _dsn(backend, config):
    host, port = config["db-host"], config["db-port"]
    user, password, database = (config[key] for key in ("db-user", "db-password", "db-name"))
    if backend == "postgresql":
        return f"host={host} port={port} user={user} password={password} dbname={database}"
    return f"mysql://{quote(user)}:{quote(password)}@{host}:{port}/{quote(database)}"


def _seed(connection):
    with closing(connection.cursor()) as cursor:
        for statement in (
            "CREATE TABLE Sites(id INTEGER, name VARCHAR(100))",
            "CREATE TABLE Players(id INTEGER, siteId INTEGER, name VARCHAR(100))",
            "CREATE TABLE TourneyTypes(id INTEGER, siteId INTEGER, buyin INTEGER, fee INTEGER, currency VARCHAR(8))",
            "CREATE TABLE Tourneys(id INTEGER, tourneyTypeId INTEGER, siteTourneyNo BIGINT)",
            "CREATE TABLE TourneysPlayers(id INTEGER, tourneyId INTEGER, playerId INTEGER, entryId INTEGER, "
            "rank INTEGER, winnings INTEGER, winningsCurrency VARCHAR(8))",
            "INSERT INTO Sites VALUES (1,'iPoker'),(2,'Other')",
            "INSERT INTO Players VALUES (1,1,'Hero'),(2,2,'Hero')",
            "INSERT INTO TourneyTypes VALUES (1,1,550,0,'USD'),(2,2,500,50,'USD')",
            "INSERT INTO Tourneys VALUES (1,1,123),(2,1,124),(3,2,123)",
            "INSERT INTO TourneysPlayers VALUES (1,1,1,NULL,8,11392,'USD'),"
            "(2,2,1,NULL,1,0,'USD'),(3,3,2,NULL,8,0,'USD')",
        ):
            cursor.execute(statement)
    connection.commit()


@pytest.mark.parametrize("backend", ENGINES)
def test_server_audit_is_read_only_and_consistent(backend):
    from tools.wave9_database_parity import _server

    with tempfile.TemporaryDirectory(prefix="fpdb-1661-", dir="/tmp" if os.name == "posix" else None) as directory:
        with _server(backend, Path(directory)) as config:
            dsn = _dsn(backend, config)
            if backend == "postgresql":
                import psycopg as driver

                writer = driver.connect(dsn)
                audit_backend = backend
            else:
                import pymysql as driver

                writer = driver.connect(host=config["db-host"], port=config["db-port"], user=config["db-user"],
                                        password=config["db-password"], database=config["db-name"])
                audit_backend = "mysql"
            with closing(writer):
                _seed(writer)
                with open_server_snapshot(audit_backend, dsn) as reader:
                    before = audit(reader, [evidence(), evidence()], "%s")
                    with closing(writer.cursor()) as cursor:
                        cursor.execute("UPDATE TourneyTypes SET buyin=500, fee=50 WHERE id=1")
                    writer.commit()
                    assert audit(reader, [evidence(), evidence()], "%s") == before
                assert before["counts"]["different"] == 1
                with open_server_snapshot(audit_backend, dsn) as reader:
                    assert audit(reader, [evidence()], "%s")["counts"]["unchanged"] == 1
                    with closing(reader.cursor()) as cursor, pytest.raises(driver.Error):
                        cursor.execute("DELETE FROM Tourneys")
                with closing(writer.cursor()) as cursor:
                    cursor.execute("SELECT COUNT(*) FROM Tourneys")
                    assert cursor.fetchone()[0] == 3
