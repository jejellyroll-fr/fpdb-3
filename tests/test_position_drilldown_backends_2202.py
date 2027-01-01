"""Position drill-down must match the applied report on each SQL backend."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.ring_stats.controller import position_source_sql


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_POSITION_2202_ENGINES", "").split(","))])
def drilldown_db(request, legacy_config):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-drilldown-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        yield db


def test_position_pages_keep_capacity_currency_and_actor_filters(drilldown_db):
    cursor = drilldown_db.get_cursor()
    try:
        for statement in (
            "CREATE TEMPORARY TABLE Hands (id INTEGER, seats INTEGER, sourceResolved INTEGER, startTime INTEGER)",
            "CREATE TEMPORARY TABLE Gametypes (id INTEGER, base VARCHAR(20), maxSeats INTEGER, currency VARCHAR(3))",
            "CREATE TEMPORARY TABLE Sites (id INTEGER, name VARCHAR(20))",
            "CREATE TEMPORARY TABLE HandsPlayers (handId INTEGER, playerId INTEGER, position VARCHAR(8), "
            "street0VPI INTEGER, street0VPIChance INTEGER, street0Aggr INTEGER, street0AggrChance INTEGER, "
            "game INTEGER, site INTEGER)",
            "INSERT INTO Hands VALUES (1,6,1,10),(2,6,1,2),(3,6,0,3),(4,6,1,4),(5,9,1,5),(6,6,1,6)",
            "INSERT INTO Gametypes VALUES (1,'hold',6,'EUR'),(2,'hold',9,'USD'),(3,'hold',6,'USD')",
            "INSERT INTO Sites VALUES (1,'Room A'),(2,'Room B')",
            "INSERT INTO HandsPlayers VALUES "
            "(1,11,'S',1,1,0,1,1,1),(1,12,'S',1,1,1,1,1,1),"
            "(2,11,'S',0,1,0,0,1,2),(3,11,'S',1,1,0,1,1,1),"
            "(4,11,'S',1,1,0,1,2,1),(5,11,'S',1,1,0,1,2,1),"
            "(6,11,'S',1,1,0,1,3,1)",
        ):
            cursor.execute(statement)
        source = """select count(1) from HandsPlayers hp
            join Hands h on h.id=hp.handId join Gametypes gt on gt.id=hp.game
            join Sites s on s.id=hp.site
            where h.sourceResolved = 1 and hp.playerId in (11,12)
            group by hp.position"""
        row = {"source_positions": ["S"], "position_seats": 6, "position_base": "hold", "position_capacity": 6}

        def page(subset, *, currency="EUR", limit=20, offset=0):
            query = position_source_sql(
                source,
                row,
                subset,
                mysql=drilldown_db.backend == drilldown_db.MYSQL_INNODB,
                limit=limit,
                offset=offset,
                currency=currency,
            )
            cursor.execute(query)
            return [tuple(result) for result in cursor.fetchall()]

        assert page("all") == [(1, 12, "Room A"), (1, 11, "Room A"), (2, 11, "Room B")]
        assert page("vpip_no_raise") == [(1, 11, "Room A")]
        assert page("pfr") == [(1, 12, "Room A")]
        assert page("all", limit=1, offset=1) == [(1, 11, "Room A")]
        assert page("all", currency="USD") == [(6, 11, "Room A")]
        row["position_capacity"] = 9
        assert page("all", currency="USD") == [(4, 11, "Room A")]
        row["position_seats"] = 9
        assert page("all", currency="USD") == [(5, 11, "Room A")]
    finally:
        cursor.close()
