"""The HUD must not turn incomplete V2 buckets into measured rates."""
import re
import sqlite3

import pytest

from fpdb_3_legacy.sql_queries_hud_aggregated_stats import hud_aggregated_stats_queries
from fpdb_3_legacy.sql_queries_hud_current_stats import hud_current_stats_queries
from tests.test_wave3_cache_nulls import cache_connection as cache_connection


@pytest.mark.parametrize("aggregated", [False, True])
@pytest.mark.parametrize("second", [None, 0, 1])
def test_hud_v2_aggregate_requires_complete_buckets(aggregated, second):
    query = (hud_aggregated_stats_queries()["get_stats_from_hand_aggregated"] if aggregated
             else hud_current_stats_queries()["get_stats_from_hand"])
    query = query.replace("<chipev_columns>", "").replace("%s", "?")
    columns = sorted(set(re.findall(r"\bhc\.([A-Za-z_]\w*)", query, flags=re.IGNORECASE)))
    columns = list({column.lower(): column for column in [*columns, "seats"]}.values())
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE HudCache (" + ", ".join('"' + c + '"' for c in columns) + ")")
        db.execute("CREATE TABLE Hands (id INTEGER, gametypeId INTEGER)")
        db.execute("CREATE TABLE HandsPlayers (handId INTEGER, playerId INTEGER, seatNo INTEGER)")
        db.execute("CREATE TABLE Players (id INTEGER, name TEXT)")
        game_columns = set(re.findall(r"\bgt(?:1|2)?\.([A-Za-z_]\w*)", query, flags=re.IGNORECASE))
        game_columns.update(("id", "siteid", "type", "category", "limittype", "bigblind"))
        db.execute("CREATE TABLE Gametypes (" + ", ".join(sorted(game_columns)) + ")")
        db.execute("INSERT INTO Hands VALUES (1, 1)")
        db.execute("INSERT INTO HandsPlayers VALUES (1, 1, 1)")
        db.execute("INSERT INTO Players VALUES (1, 'Hero')")
        db.execute("INSERT INTO Gametypes (id, siteid, type, category, limittype, bigblind) VALUES (1, 1, 'ring', 'holdem', 'nl', 1)")
        fields = ["playerId", "gametypeId", "styleKey", "seats"] + [
            f"street{street}CheckRaise{kind}V2" for street in range(1, 5) for kind in ("Chance", "Done")
        ]
        for style, value in (("d20260101", 1), ("d20260102", second)):
            values = [1, 1, style, 2] + [value] * 8
            db.execute("INSERT INTO HudCache (" + ", ".join(fields) + ") VALUES (" +
                       ", ".join("?" for _ in fields) + ")", values)
        args = ((1, 1, "d00000000", 1, 1, 1, 0, 10, 1, "d00000000", 1, 1, 1, 0, 10)
                if aggregated else (1, "d00000000"))
        cursor = db.execute(query, args)
        row = dict(zip((col[0] for col in cursor.description), cursor.fetchone(), strict=True))
        expected = None if second is None else 1 + second
        for street in range(1, 5):
            assert row[f"ccr_opp_{street}"] == expected
            assert row[f"cr_{street}"] == expected


def test_v2_hud_expressions_on_native_backends(cache_connection):
    from fpdb_3_legacy.postgresql_check_raise_migration import CHECK_RAISE_V2_COLUMNS

    connection, placeholder = cache_connection
    current = hud_current_stats_queries()["get_stats_from_hand"]
    aggregated = hud_aggregated_stats_queries()["get_stats_from_hand_aggregated"]
    cursor = connection.cursor()
    columns = ", ".join(column + " INTEGER" for column in CHECK_RAISE_V2_COLUMNS)
    cursor.execute("CREATE TEMPORARY TABLE wave3_hud_bucket_probe (" + columns + ")")
    insert = {
        "?": "INSERT INTO wave3_hud_bucket_probe VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        "%s": "INSERT INTO wave3_hud_bucket_probe VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
    }[placeholder]
    cursor.execute(insert, (1,) * 8)
    cursor.execute(insert, (None,) * 8)
    for query in (current, aggregated):
        expressions = re.findall(
            r"CASE WHEN COUNT\(hc\.(street[1-4]CheckRaise(?:Chance|Done)V2)\) < COUNT\(\*\) "
            r"THEN NULL ELSE SUM\(hc\.\1\) END", query
        )
        assert len(expressions) == 8
        selected = ", ".join(
            f"CASE WHEN COUNT(hc.{column}) < COUNT(*) THEN NULL ELSE SUM(hc.{column}) END"
            for column in expressions
        )
        cursor.execute("SELECT " + selected + " FROM wave3_hud_bucket_probe hc")
        assert cursor.fetchone() == (None,) * 8
    connection.commit()
