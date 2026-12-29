"""Opt-in SQL backend checks using connection-local synthetic tables."""

import os
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import analytics_definitions as analytics


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_stud_final_calls_on_sql_backends(backend):
    if backend == "postgresql":
        dsn = os.environ.get("FPDB_TEST_STUD_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Set FPDB_TEST_STUD_POSTGRES_DSN to a test database")
        driver = pytest.importorskip("psycopg")
        connection = driver.connect(dsn, autocommit=True)
        backend_id = 3
    else:
        socket = os.environ.get("FPDB_TEST_STUD_MYSQL_SOCKET")
        database = os.environ.get("FPDB_TEST_STUD_MYSQL_DATABASE")
        if not socket or not database:
            pytest.skip("Set FPDB_TEST_STUD_MYSQL_SOCKET and FPDB_TEST_STUD_MYSQL_DATABASE")
        driver = pytest.importorskip("pymysql")
        connection = driver.connect(
            unix_socket=socket,
            database=database,
            user=os.environ.get("FPDB_TEST_STUD_MYSQL_USER", "root"),
            password=os.environ.get("FPDB_TEST_STUD_MYSQL_PASSWORD", ""),
            autocommit=True,
        )
        backend_id = 2
    try:
        cursor = connection.cursor()
        # Temporary tables shadow any same-named tables only for this connection.
        for sql in (
            "CREATE TEMPORARY TABLE Sites (id INTEGER, name VARCHAR(100))",
            "CREATE TEMPORARY TABLE Gametypes (id INTEGER, siteId INTEGER, base VARCHAR(30), category VARCHAR(30))",
            "CREATE TEMPORARY TABLE Hands (id INTEGER, gametypeId INTEGER)",
            "CREATE TEMPORARY TABLE Players (id INTEGER, name VARCHAR(100))",
            "CREATE TEMPORARY TABLE HandsActions (handId INTEGER, playerId INTEGER, street INTEGER, actionType VARCHAR(30))",
            "CREATE TEMPORARY TABLE HandsPlayers (handId INTEGER, playerId INTEGER, sawShowdown BOOLEAN, wonAtSD BOOLEAN)",
            "INSERT INTO Sites VALUES (1, 'test')",
            "INSERT INTO Gametypes VALUES (1,1,'stud','studhi'),(2,1,'stud','5_studhi'),(3,1,'hold','holdem')",
            "INSERT INTO Hands VALUES (1,1),(2,1),(3,1),(4,1),(5,2),(6,2),(7,2),(8,3)",
            "INSERT INTO Players VALUES (1,'A'),(2,'B')",
            "INSERT INTO HandsActions VALUES "
            "(1,1,4,'calls'),(1,1,4,'calls'),(2,1,4,'calls'),(3,1,3,'calls'),"
            "(4,1,4,'calls'),(5,1,3,'calls'),(6,1,3,'calls'),(7,1,2,'calls'),(8,1,3,'calls'),(1,2,4,'calls')",
            "INSERT INTO HandsPlayers VALUES "
            "(1,1,TRUE,TRUE),(2,1,TRUE,FALSE),(3,1,TRUE,TRUE),(4,1,FALSE,FALSE),"
            "(5,1,TRUE,TRUE),(6,1,FALSE,FALSE),(7,1,TRUE,TRUE),(8,1,TRUE,TRUE),(1,2,TRUE,FALSE)",
        ):
            cursor.execute(sql)
        db = SimpleNamespace(backend=backend_id, get_cursor=connection.cursor)
        registry = analytics.load_default_registry()
        expected = {
            "stud7_final_street_call_win_frequency_v1": {("studhi", "A"): (2, 1), ("studhi", "B"): (1, 0)},
            "stud7_final_street_call_showdown_coverage_v1": {("studhi", "A"): (3, 2), ("studhi", "B"): (1, 1)},
            "stud5_final_street_call_win_frequency_v1": {("5_studhi", "A"): (1, 1)},
            "stud5_final_street_call_showdown_coverage_v1": {("5_studhi", "A"): (2, 1)},
        }
        for name, counts in expected.items():
            result = analytics.run_definition(db, registry.resolve(name))
            observed = {
                (row.group["game"], row.group["player"]): (row.opportunities, row.actions) for row in result.rows
            }
            assert observed == counts
    finally:
        connection.close()
