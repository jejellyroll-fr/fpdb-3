"""Repair legacy PostgreSQL Check-Raise V2 observation columns."""

from __future__ import annotations

from typing import Any

from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("db")

# HandsPlayers stores per-hand observations. HudCache stores integer totals.
CHECK_RAISE_V2_COLUMNS = tuple(
    f"street{street}CheckRaise{suffix}V2" for street in range(1, 5) for suffix in ("Chance", "Done")
)


def _pg_check_raise_v2_column_types(cursor: Any) -> dict[str, tuple[str, str | None]]:
    cursor.execute(
        "SELECT a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), "
        "pg_catalog.pg_get_expr(d.adbin, d.adrelid) "
        "FROM pg_catalog.pg_attribute a LEFT JOIN pg_catalog.pg_attrdef d "
        "ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
        "WHERE a.attrelid = pg_catalog.to_regclass('handsplayers') "
        "AND NOT a.attisdropped AND a.attname = ANY(%s)",
        ([column.lower() for column in CHECK_RAISE_V2_COLUMNS],),
    )
    return {name: (kind, default) for name, kind, default in cursor.fetchall()}


def repair_pg_check_raise_v2_types(self) -> None:
    """Repair integer columns from older PostgreSQL migrations, preserving defaults and NULLs.

    A single TYPE statement rewrites the table once. The caller bounds lock
    waits and retries failed migrations on a later connection.
    """

    try:
        c = self.get_cursor()
        types = _pg_check_raise_v2_column_types(c)
        if not any(kind in {"smallint", "integer", "bigint"} for kind, _ in types.values()):
            return
        # Recheck under the lock so concurrent inserts or migrations cannot
        # change the data between validation and conversion.
        c.execute("LOCK TABLE HandsPlayers IN ACCESS EXCLUSIVE MODE")
        types = _pg_check_raise_v2_column_types(c)
        columns = _convert_pg_check_raise_v2_columns(self, c, types)
        self.commit()
        if columns:
            log.info("Repaired PostgreSQL Check-Raise V2 columns: %s", ", ".join(columns))
    except Exception:  # noqa: BLE001 - preserve data and retry on the next connection.
        self.rollback()
        log.warning("Could not repair PostgreSQL Check-Raise V2 columns", exc_info=True)


def _convert_pg_check_raise_v2_columns(self, c: Any, types: dict[str, tuple[str, str | None]]) -> list[str]:
    """Validate and convert columns while the caller holds an exclusive lock."""
    from psycopg import sql

    columns = []
    defaults = {}
    for name, (kind, default) in types.items():
        if kind == "boolean":
            continue
        if kind not in {"smallint", "integer", "bigint"}:
            raise ValueError(f"Unexpected type {kind} for {name}")
        if default not in {None, "0", "1", "NULL::integer", "NULL::bigint", "NULL::smallint"}:
            raise ValueError(f"Unexpected default {default} for {name}")
        columns.append(name)
        if default in {"0", "1"}:
            defaults[name] = default == "1"
    if not columns:
        return columns
    invalid = sql.SQL(" OR ").join(sql.Composed([sql.Identifier(name), sql.SQL(" NOT IN (0, 1)")]) for name in columns)
    validation = sql.Composed([sql.SQL("SELECT 1 FROM HandsPlayers WHERE "), invalid, sql.SQL(" LIMIT 1")])
    c.execute(validation)
    if c.fetchone() is not None:
        raise ValueError("Check-Raise V2 contains values other than 0, 1 or NULL")
    drops = sql.SQL(", ").join(
        sql.Composed([sql.SQL("ALTER COLUMN "), sql.Identifier(n), sql.SQL(" DROP DEFAULT")]) for n in columns
    )
    c.execute(sql.Composed([sql.SQL("ALTER TABLE HandsPlayers "), drops]))
    conversions = sql.SQL(", ").join(
        sql.Composed(
            [
                sql.SQL("ALTER COLUMN "),
                sql.Identifier(n),
                sql.SQL(" TYPE BOOLEAN USING ("),
                sql.Identifier(n),
                sql.SQL(" <> 0)"),
            ]
        )
        for n in columns
    )
    c.execute(sql.Composed([sql.SQL("ALTER TABLE HandsPlayers "), conversions]))
    if defaults:
        restores = sql.SQL(", ").join(
            sql.Composed(
                [
                    sql.SQL("ALTER COLUMN "),
                    sql.Identifier(name),
                    sql.SQL(" SET DEFAULT "),
                    sql.Literal(value),
                ]
            )
            for name, value in defaults.items()
        )
        c.execute(sql.Composed([sql.SQL("ALTER TABLE HandsPlayers "), restores]))
    repaired = _pg_check_raise_v2_column_types(c)
    if any(repaired.get(name, (None,))[0] != "boolean" for name in columns):
        raise ValueError("Check-Raise V2 type verification failed")
    return columns
