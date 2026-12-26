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
    from fpdb_3_legacy.database_caches import _execute_cache_update

    update = hud_cache_write_queries()["update_hudcache"]
    columns = [f"street{street}CheckRaise{field}V2" for street in range(1, 5) for field in ("Chance", "Done")]
    for column in columns:
        assert f"{column}={column}+%s" in update

    # Exercise the production nullable writer for every V2 column.
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(
            "CREATE TABLE HudCache ("
            "street1CheckRaiseChanceV2 INTEGER, street1CheckRaiseDoneV2 INTEGER, "
            "street2CheckRaiseChanceV2 INTEGER, street2CheckRaiseDoneV2 INTEGER, "
            "street3CheckRaiseChanceV2 INTEGER, street3CheckRaiseDoneV2 INTEGER, "
            "street4CheckRaiseChanceV2 INTEGER, street4CheckRaiseDoneV2 INTEGER)"
        )
        connection.execute("INSERT INTO HudCache DEFAULT VALUES")
        sql = (
            "UPDATE HudCache SET "
            "street1CheckRaiseChanceV2=street1CheckRaiseChanceV2+%s, "
            "street1CheckRaiseDoneV2=street1CheckRaiseDoneV2+%s, "
            "street2CheckRaiseChanceV2=street2CheckRaiseChanceV2+%s, "
            "street2CheckRaiseDoneV2=street2CheckRaiseDoneV2+%s, "
            "street3CheckRaiseChanceV2=street3CheckRaiseChanceV2+%s, "
            "street3CheckRaiseDoneV2=street3CheckRaiseDoneV2+%s, "
            "street4CheckRaiseChanceV2=street4CheckRaiseChanceV2+%s, "
            "street4CheckRaiseDoneV2=street4CheckRaiseDoneV2+%s"
        )
        cursor = connection.cursor()
        _execute_cache_update(cursor, sql, [1] * len(columns), "?")
        assert cursor.execute("SELECT * FROM HudCache").fetchone() == (None,) * len(columns)
        cursor.execute(
            "UPDATE HudCache SET street1CheckRaiseChanceV2=0, street1CheckRaiseDoneV2=0, "
            "street2CheckRaiseChanceV2=0, street2CheckRaiseDoneV2=0, "
            "street3CheckRaiseChanceV2=0, street3CheckRaiseDoneV2=0, "
            "street4CheckRaiseChanceV2=0, street4CheckRaiseDoneV2=0"
        )
        _execute_cache_update(cursor, sql, [1] * len(columns), "?")
        assert cursor.execute("SELECT * FROM HudCache").fetchone() == (1,) * len(columns)
        _execute_cache_update(cursor, sql, [None] * len(columns), "?")
        assert cursor.execute("SELECT * FROM HudCache").fetchone() == (None,) * len(columns)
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
