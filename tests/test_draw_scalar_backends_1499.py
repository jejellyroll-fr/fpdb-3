"""Opt-in SQL checks of Draw scalar counts using connection-local fixtures."""

import os
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import analytics_definitions as analytics


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_draw_scalars_on_sql_backends(backend):
    if backend == "postgresql":
        dsn = os.environ.get("FPDB_TEST_DRAW_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Set FPDB_TEST_DRAW_POSTGRES_DSN to a test database")
        driver = pytest.importorskip("psycopg")
        connection = driver.connect(dsn, autocommit=True)
        backend_id = 3
    else:
        socket = os.environ.get("FPDB_TEST_DRAW_MYSQL_SOCKET")
        database = os.environ.get("FPDB_TEST_DRAW_MYSQL_DATABASE")
        if not socket or not database:
            pytest.skip("Set FPDB_TEST_DRAW_MYSQL_SOCKET and FPDB_TEST_DRAW_MYSQL_DATABASE")
        driver = pytest.importorskip("pymysql")
        connection = driver.connect(
            unix_socket=socket,
            database=database,
            user=os.environ.get("FPDB_TEST_DRAW_MYSQL_USER", "root"),
            password=os.environ.get("FPDB_TEST_DRAW_MYSQL_PASSWORD", ""),
            autocommit=True,
        )
        backend_id = 2
    try:
        cursor = connection.cursor()
        for sql in (
            "CREATE TEMPORARY TABLE Gametypes (id INTEGER, base VARCHAR(30), category VARCHAR(30))",
            "CREATE TEMPORARY TABLE Hands (id INTEGER, gametypeId INTEGER)",
            "CREATE TEMPORARY TABLE HandsActions (handId INTEGER, street INTEGER, actionType VARCHAR(30), numDiscarded INTEGER)",
            "INSERT INTO Gametypes VALUES "
            "(1,'draw','27_3draw'),(2,'draw','badugi'),(3,'draw','fivedraw'),"
            "(4,'hold','holdem'),(5,'draw','drawmaha')",
            "INSERT INTO Hands VALUES (1,1),(2,2),(3,3),(4,4),(5,5)",
            "INSERT INTO HandsActions VALUES "
            "(1,1,'stands pat',NULL),(1,1,'discards',1),(1,1,'discards',2),(1,1,'discards',4),"
            "(1,1,'discards',NULL),(1,1,'discards',0),(1,1,'discards',6),"
            "(1,2,'discards',3),(1,2,'stands pat',NULL),(1,3,'discards',5),"
            "(2,1,'discards',4),(2,1,'discards',5),(3,1,'discards',5),(3,2,'stands pat',NULL),"
            "(4,1,'discards',3),(5,1,'discards',2)",
        ):
            cursor.execute(sql)
        db = SimpleNamespace(backend=backend_id, get_cursor=connection.cursor)
        registry = analytics.load_default_registry()

        def result(name):
            return analytics.run_definition(db, registry.resolve(name)).rows

        # Each pair is the number of matching decisions and known decisions.
        for name, count, sample in (
            ("pat_1", 1, 6),
            ("d1_1", 1, 6),
            ("d2_1", 1, 6),
            ("d3p_1", 3, 6),
            ("d3_1", 0, 6),
            ("d4_1", 2, 6),
            ("d5_1", 1, 5),
            ("pat_2", 1, 2),
            ("d3_2", 1, 2),
            ("d5_3", 1, 1),
        ):
            (row,) = result(name)
            assert (row.actions, row.opportunities) == (count, sample), name
        for name, mean, sample in (("avg_draw_1", 16 / 6, 6), ("avg_draw_2", 1.5, 2), ("avg_draw_3", 5, 1)):
            (row,) = result(name)
            # MySQL/MariaDB returns AVG(integer) with four decimal places.
            assert float(row.value) == pytest.approx(mean, abs=0.00005)
            assert row.opportunities == sample
        (row,) = result("unknown_draw_1")
        assert row.opportunities == 4
        # The legacy grouped zero bucket also contains zero-count discards.
        grouped = {
            (row.group["draw_number"], row.group["cards_drawn"]): row.opportunities
            for row in result("draw_decision_distribution")
        }
        assert grouped[(1, 0)] == 2
    finally:
        connection.close()
