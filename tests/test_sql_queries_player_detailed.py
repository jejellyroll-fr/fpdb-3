"""Regression tests for detailed cash-player report queries."""

import re

from fpdb_3_legacy.SQL import Sql
from fpdb_3_legacy.sql_queries_player_detailed import player_detailed_report_queries


def test_player_detailed_query_is_installed_exactly() -> None:
    for backend in ("mysql", "postgresql", "sqlite"):
        expected = player_detailed_report_queries(backend)
        assert expected.keys() == {"playerDetailedStats"}
        assert expected.items() <= Sql(db_server=backend).query.items()


def test_player_detailed_query_keeps_position_and_dynamic_filters() -> None:
    mysql = player_detailed_report_queries("mysql")["playerDetailedStats"]
    postgresql = player_detailed_report_queries("postgresql")["playerDetailedStats"]
    sqlite = player_detailed_report_queries("sqlite")["playerDetailedStats"]

    for query in (mysql, postgresql, sqlite):
        assert "<position>" in query
        assert "<game_test>" in query
        assert "<site_test>" in query
        assert "street0VPIChance" in query
        assert "totalProfit" in query
    assert "cast(hp.street0VPIChance as SIGNED)" in mysql
    assert "'Z'||<position>" in postgresql
    assert "'Z'||<position>" in sqlite


def test_player_detailed_bet_stats_include_tournament_linked_hands() -> None:
    aliases = ("pf3", "fl3", "tn3", "rv3", "pf4", "fl4", "tn4", "rv4", "pff3", "pff4")
    for backend in ("mysql", "postgresql", "sqlite"):
        query = player_detailed_report_queries(backend)["playerDetailedStats"]
        normalized = query.lower()

        assert "tourneysplayersid is null" not in normalized
        for alias in aliases:
            assert f"as {alias}" in normalized


def test_all_in_ev_coverage_uses_the_same_eligible_player_hand_population() -> None:
    for backend in ("mysql", "postgresql", "sqlite"):
        query = re.sub(r"\s+", " ", player_detailed_report_queries(backend)["playerDetailedStats"].lower())

        assert "sum(case when hp.wentallin or hp.allinevcalculated then 1 else 0 end) as allinhands" in query
        assert "sum(case when hp.wentallin or hp.allinevcalculated then 1 else 0 end) = 0 then -999" in query
        assert "sum(case when hp.allinevcalculated then 1 else 0 end)/" in query
        assert query.count("sum(case when hp.wentallin or hp.allinevcalculated then 1 else 0 end)") >= 3

# Optional server checks use connection-local temporary tables only. Point the
# environment variables at disposable test databases.
import os
import sqlite3
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest


class _Variance:
    def __init__(self):
        self.values = []

    def step(self, value):
        if value is not None:
            self.values.append(float(value))

    def finalize(self):
        if not self.values:
            return None
        mean = sum(self.values) / len(self.values)
        return sum((value - mean) ** 2 for value in self.values) / len(self.values)


@pytest.mark.parametrize("engine", ["sqlite", "postgresql", "mysql", "mariadb"])
def test_position_report_engine_corpus(engine):  # noqa: C901, PLR0912, PLR0915
    from fpdb_3_legacy.ring_stats.controller import RingStatsController, position_source_sql
    from fpdb_3_legacy.sql_queries_player_detailed import player_detailed_report_queries

    if engine == "sqlite":
        connection = sqlite3.connect(":memory:")
        connection.create_aggregate("variance", 1, _Variance)
    else:
        dsn = os.environ.get("FPDB_TEST_POSITIONS_" + engine.upper())
        if not dsn:
            pytest.skip("Disposable engine DSN not supplied")
        if engine == "postgresql":
            import psycopg
            connection = psycopg.connect(dsn)
        else:
            import pymysql
            url = urlparse(dsn)
            options = parse_qs(url.query)
            connection = pymysql.connect(host=url.hostname or "localhost", port=url.port or 3306,
                user=url.username or "root", password=url.password or "", database=url.path.lstrip("/"),
                **({"unix_socket": options["unix_socket"][0]} if "unix_socket" in options else {}))
    dialect = "mysql" if engine == "mariadb" else engine
    host = SimpleNamespace(
        sql=SimpleNamespace(query=player_detailed_report_queries(dialect)),
        db=SimpleNamespace(backend=2 if dialect == "mysql" else 3),
        columns=[["pname", "", False, False], ["plposition", "", False, False]], _detail_sql="",
    )
    sql = RingStatsController._get_refined_sql(
        host, "playerDetailedStats", False, SimpleNamespace(get_limits_where_clause=lambda _: ""),
        [11, 12], [1, 2], [], None, [], ["2020-01-01", "2030-01-01"],
        ["holdem"], ["EUR", "USD"], 0, force_position=True,
    )
    # Minimal synthetic schema for the production projection. Unrelated report
    # columns have neutral values, and all report predicates remain active.
    types = {"hp.position": "varchar(32)", "gt.base": "varchar(16)", "gt.category": "varchar(32)",
             "gt.limittype": "varchar(16)", "gt.currency": "varchar(16)", "p.name": "varchar(32)",
             "s.name": "varchar(32)", "h.starttime": "timestamp" if engine == "postgresql" else "datetime",
             "h.sourceresolved": "boolean" if engine == "postgresql" else "integer"}
    if engine == "postgresql":
        for name in re.findall(r"(?i)(?:when|\bor)\s+(hp\.\w+)", sql):
            types[name.lower()] = "boolean"
    refs = {}
    for alias, column in re.findall(r"\b(hp|h|gt|p|s)\.(\w+)", sql, re.I):
        refs.setdefault(alias.lower(), set()).add(column.lower())
    for alias, columns in {"hp": ["handid", "playerid"], "h": ["id", "gametypeid", "seats", "sourceresolved", "starttime"],
            "gt": ["id", "siteid", "base", "category", "currency", "limittype", "fast", "ante", "bigblind"],
            "p": ["id", "name"], "s": ["id", "name"]}.items():
        refs.setdefault(alias, set()).update(columns)
    tables = {"hp": "HandsPlayers", "h": "Hands", "gt": "Gametypes", "p": "Players", "s": "Sites"}
    cursor = connection.cursor()
    marker = "?" if engine == "sqlite" else "%s"

    def insert(alias, values):
        columns = sorted(refs[alias])
        data = [bool(values.get(c, 1)) if types.get(alias + "." + c) == "boolean" else values.get(c, 1)
                for c in columns]
        cursor.execute(f'insert into {tables[alias]} ({",".join(columns)}) values ({",".join([marker] * len(columns))})', data)

    try:
        for alias, table in tables.items():
            definitions = ", ".join(f'{c} {types.get(alias + "." + c, "integer")}' for c in sorted(refs[alias]))
            cursor.execute(f"create temporary table {table} ({definitions})")
        for site in (1, 2):
            insert("s", {"id": site, "name": f"Room {site}"})
            insert("p", {"id": site + 10, "name": f"Player {site}"})
            insert("gt", {"id": site, "siteid": site, "base": "hold", "category": "holdem",
                          "currency": "EUR" if site == 1 else "USD", "limittype": "NL", "maxseats": 9, "bigblind": site * 100})
        corpus = [(1, 11, 1, 9, "1", 1, 1, 0, 0, 100, 1),
                  (2, 11, 1, 9, "1", 0, 1, 0, 0, -100, 1),
                  (3, 12, 2, 9, "1", 1, 1, 1, 1, 200, 1),
                  (4, 11, 2, 9, "2", 0, 0, 0, 0, 400, 1),
                  (5, 11, 1, 9, "1", 1, 1, 0, 1, 999, 0),
                  (6, 11, 1, 6, "1", 1, 1, None, 1, 300, 1),
                  (7, 11, 1, 9, None, 1, 1, 0, 1, 100, 1)]
        for hand, player, game, seats, pos, v, vc, p, pc, profit, resolved in corpus:
            insert("h", {"id": hand, "gametypeid": game, "seats": seats,
                         "sourceresolved": resolved, "starttime": "2025-01-01 12:00:00"})
            insert("hp", {"handid": hand, "playerid": player, "position": pos,
                          "street0vpi": v, "street0vpichance": vc, "street0aggr": p,
                          "street0aggrchance": pc, "totalprofit": profit})
            # Blind posts belong to other players and must be found before
            # applying the selected-player filter.
            for blind_player, blind in ((91, "S"), (92, "B")):
                insert("hp", {"handid": hand, "playerid": blind_player, "position": blind})
        cursor.execute(sql)
        columns = [d[0].lower() for d in cursor.description]
        stats = RingStatsController._aggregate_positions(cursor.fetchall(), columns)
        assert "9 players · CO" in stats, stats.keys()
        co = stats["9 players · CO"]
        assert (co["n"], co["vpip_hits"], co["vpip_chances"], co["pfr_hits"], co["pfr_chances"]) == (3, 2, 3, 1, 1)
        assert co["net_by_currency"] == {"EUR": 0, "USD": 2}
        assert co["bb_per_100"] == 100 / 3
        assert stats["6 players · CO"]["pfr"] is None
        assert stats["9 players · HJ"]["n"] == 1
        unknown = stats["9 players · Unclassified (None)"]
        assert unknown["source_null_position"] and not unknown["source_positions"]
        cursor.execute(position_source_sql(sql, unknown, "all", mysql=dialect == "mysql", limit=100, offset=0))
        assert {(int(r[0]), int(r[1])) for r in cursor.fetchall()} == {(7, 11)}
        for subset, expected in [("all", {(1, 11), (2, 11), (3, 12)}),
                                 ("vpip_no_raise", {(1, 11)}), ("pfr", {(3, 12)})]:
            cursor.execute(position_source_sql(sql, co, subset, mysql=dialect == "mysql", limit=100, offset=0))
            assert {(int(r[0]), int(r[1])) for r in cursor.fetchall()} == expected
        cursor.execute(position_source_sql(sql, co, "all", mysql=dialect == "mysql",
                                           limit=100, offset=0, currency="USD"))
        assert {(int(r[0]), int(r[1])) for r in cursor.fetchall()} == {(3, 12)}
        minimum_sql = RingStatsController._get_refined_sql(
            host, "playerDetailedStats", False, SimpleNamespace(get_limits_where_clause=lambda _: ""),
            [11, 12], [1, 2], [], None, ["allplayers"], ["2020-01-01", "2030-01-01"],
            ["holdem"], ["EUR", "USD"], 1, force_position=True,
        )
        cursor.execute(minimum_sql)
        columns = [d[0].lower() for d in cursor.description]
        minimum_stats = RingStatsController._aggregate_positions(cursor.fetchall(), columns)
        assert minimum_stats["9 players · CO"]["n"] == 2
    finally:
        cursor.close()
        connection.close()
