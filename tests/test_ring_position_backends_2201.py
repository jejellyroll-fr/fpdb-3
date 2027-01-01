"""Verify the Ring Stats position rate projection on disposable SQL servers."""

import os
import re
import tempfile
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.ring_stats.controller import RingStatsController
from fpdb_3_legacy.sql_queries_player_detailed import player_detailed_report_queries


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_POSITION_2201_ENGINES", "").split(","))])
def position_db(request, legacy_config):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-position-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        yield db


def test_position_projection_uses_independent_chances_on_every_backend(position_db):
    backend = position_db.backend
    dialect = (
        "mysql" if backend == position_db.MYSQL_INNODB else "postgresql" if backend == position_db.PGSQL else "sqlite"
    )
    host = SimpleNamespace(
        sql=SimpleNamespace(query=player_detailed_report_queries(dialect)),
        db=position_db,
        columns=[["pname", "", False, False], ["plposition", "", False, False]],
        _detail_sql="",
    )
    filters = SimpleNamespace(get_limits_where_clause=lambda _: "")
    sql = RingStatsController._get_refined_sql(
        host,
        "playerDetailedStats",
        False,
        filters,
        [1],
        [1],
        [],
        None,
        [],
        ["2020", "2030"],
        ["holdem"],
        ["EUR"],
        0,
        force_position=True,
    )
    projection = (
        re.search(r"(,sum\(case when .*?)(?=,case when sum\(cast\(hp.street0VPIChance)", sql, re.S | re.I)
        .group(1)
        .lstrip()
        .removeprefix(",")
    )
    cursor = position_db.get_cursor()
    try:
        cursor.execute(
            "CREATE TEMPORARY TABLE position_probe (seats INTEGER, currency VARCHAR(3), "
            "street0VPI INTEGER, street0VPIChance INTEGER, street0Aggr INTEGER, street0AggrChance INTEGER)"
        )
        # Two capacities, independent chances, zero chances and unknown facts.
        cursor.execute(
            "INSERT INTO position_probe VALUES "
            "(6,'EUR',1,1,0,0),(6,'EUR',0,1,1,1),(6,'EUR',NULL,1,-999,1),"
            "(9,'USD',0,0,0,1),(9,'USD',1,1,0,0)"
        )
        # The projection is extracted from the application SQL generator, with no external input.
        cursor.execute(  # nosemgrep
            "SELECT hp.seats, hp.currency, "
            + projection
            + " FROM position_probe hp GROUP BY hp.seats, hp.currency ORDER BY hp.seats"
        )  # nosec B608
        rows = cursor.fetchall()
        assert [tuple(row) for row in rows] == [(6, "EUR", 1, 2, 2, 1, 1, 2), (9, "USD", 1, 1, 2, 0, 1, 2)]
        aggregate = RingStatsController._aggregate_positions(
            [("S", 3, *rows[0][2:], "EUR", 0), ("S", 2, *rows[1][2:], "USD", 0)],
            [
                "plposition",
                "n",
                "vpip_hits",
                "vpip_chances",
                "vpip_covered",
                "pfr_hits",
                "pfr_chances",
                "pfr_covered",
                "currency",
                "net",
            ],
        )
        assert aggregate["SB"]["vpip"] == pytest.approx(200 / 3)
        assert aggregate["SB"]["pfr"] == 50
    finally:
        cursor.close()
