"""Regression tests for primary HUD cache write queries."""

import sqlite3

from fpdb_3_legacy.SQL import Sql
from fpdb_3_legacy.sql_queries_hud_cache_write import hud_cache_write_queries


def test_hud_cache_write_queries_are_installed_with_sqlite_placeholders() -> None:
    expected = hud_cache_write_queries()
    assert len(expected) == 7
    for backend in ("mysql", "postgresql"):
        assert expected.items() <= Sql(db_server=backend).query.items()
    sqlite_expected = {key: value.replace("%s", "?") for key, value in expected.items()}
    assert sqlite_expected.items() <= Sql(db_server="sqlite").query.items()


def test_hud_cache_write_keeps_position_and_turn_extension_columns() -> None:
    queries = hud_cache_write_queries()
    insert = queries["insert_hudcache"]
    update = queries["update_hudcache"]

    for column in (
        "street2DelayedCBChance",
        "street2DelayedCBDone",
        "street2ProbeChance",
        "street2ProbeDone",
    ):
        assert column in insert
        assert column in update
    for key in ("select_hudcache_ring", "select_hudcache_tour"):
        assert "position=%s" in queries[key]
        assert "styleKey = %s" in queries[key]


def test_v2_check_raise_cache_addition_treats_unknown_nulls_as_unmeasured() -> None:
    update = hud_cache_write_queries()["update_hudcache"]
    for street in range(1, 5):
        for field in ("Chance", "Done"):
            column = f"street{street}CheckRaise{field}V2"
            assert f"{column}={column}+%s" in update


def test_v2_hud_cache_preserves_unknown_counts() -> None:
    columns = [f"street{street}CheckRaise{field}V2" for street in range(1, 5) for field in ("Chance", "Done")]
    query = hud_cache_write_queries()["update_hudcache"]
    assignments = [f"{column}={column}+?" for column in columns]
    assert all(assignment.replace("?", "%s") in query for assignment in assignments)
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE HudCache (" + ", ".join(f"{column} INTEGER" for column in columns) + ")")
        connection.execute("INSERT INTO HudCache VALUES (" + ", ".join("NULL" for _ in columns) + ")")
        update = "UPDATE HudCache SET " + ", ".join(assignments)
        connection.execute(update, (1,) * len(columns))
        assert connection.execute("SELECT * FROM HudCache").fetchone() == (None,) * len(columns)
        connection.execute("UPDATE HudCache SET " + ", ".join(f"{column}=0" for column in columns))
        connection.execute(update, (1,) * len(columns))
        assert connection.execute("SELECT * FROM HudCache").fetchone() == (1,) * len(columns)
    finally:
        connection.close()


def test_hud_cache_bulk_lookups_cover_both_families_in_one_statement() -> None:
    """The bulk lookups exist so a remote database is asked once per family (#680)."""
    queries = hud_cache_write_queries()
    ring = queries["select_hudcache_ring_bulk"]
    tour = queries["select_hudcache_tour_bulk"]
    assert "tourneyTypeId IS NULL" in ring
    assert "IN (<tuples>)" in ring
    assert "tourneyTypeId" in tour
    assert "IN (<tuples>)" in tour
