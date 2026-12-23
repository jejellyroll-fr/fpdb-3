"""Bounded, read-only discovery of PT4 tables used by differential audits.

This command reads PostgreSQL catalog metadata only. It never selects poker
rows, and it fails closed if the connection's read-only gates are not enabled.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import importlib
import json
import os
import plistlib
import re
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Direct script invocation sets sys.path[0] to tools/, not the repository root.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

_pt4_connection = importlib.import_module("fpdb_3_legacy.pt4_adapter.connection")
Pt4Config = _pt4_connection.Pt4Config
connect_pt4 = _pt4_connection.connect_pt4

SCHEMA_VERSION = 1
CATALOG_QUERY_VERSION = 2
STATEMENT_TIMEOUT = "10s"
SUPPORTED_SCHEMA = "public"
DEFAULT_METRICS = ("vpip", "pfr", "3bet", "4bet_plus")
RELEVANT_TABLES = (
    "cash_hand_player_statistics",
    "cash_hand_summary",
    "cash_hand_histories",
    "cash_limit",
    "lookup_actions_p",
    "lookup_sites",
    "player",
    "tourney_hand_player_statistics",
    "tourney_hand_summary",
    "tourney_hand_histories",
    "tourney_summary",
    "tourney_blinds",
)

# These are minimum structural contracts for the already-used history import
# path. Betting/action/limit leaves are deliberately inventory-only until a
# reviewed PT4 relationship establishes their physical binding.
REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "cash_hand_player_statistics": ("id_hand", "id_player"),
    "cash_hand_summary": ("id_hand", "id_site", "hand_no", "date_played"),
    "cash_hand_histories": ("id_hand", "history"),
    "lookup_sites": ("id_site", "site_name"),
    "player": ("id_player", "player_name"),
    "tourney_hand_player_statistics": ("id_hand", "id_player"),
    "tourney_hand_summary": ("id_hand", "id_site", "id_tourney"),
    "tourney_hand_histories": ("id_hand", "history"),
    "tourney_summary": ("id_tourney", "id_site", "tourney_no", "summary"),
}
EXPECTED_TYPES: dict[tuple[str, str], tuple[str, ...]] = {
    ("cash_hand_player_statistics", "id_hand"): ("smallint", "integer", "bigint"),
    ("cash_hand_player_statistics", "id_player"): ("smallint", "integer", "bigint"),
    ("cash_hand_summary", "id_hand"): ("smallint", "integer", "bigint"),
    ("cash_hand_summary", "id_site"): ("smallint", "integer", "bigint"),
    ("cash_hand_summary", "hand_no"): ("text", "character varying", "character"),
    ("cash_hand_summary", "date_played"): ("date", "timestamp without time zone", "timestamp with time zone"),
    ("cash_hand_histories", "id_hand"): ("smallint", "integer", "bigint"),
    ("cash_hand_histories", "history"): ("text", "character varying", "character", "bytea"),
    ("lookup_sites", "id_site"): ("smallint", "integer", "bigint"),
    ("lookup_sites", "site_name"): ("text", "character varying", "character"),
    ("player", "id_player"): ("smallint", "integer", "bigint"),
    ("player", "player_name"): ("text", "character varying", "character"),
    ("tourney_hand_player_statistics", "id_hand"): ("smallint", "integer", "bigint"),
    ("tourney_hand_player_statistics", "id_player"): ("smallint", "integer", "bigint"),
    ("tourney_hand_summary", "id_hand"): ("smallint", "integer", "bigint"),
    ("tourney_hand_histories", "id_hand"): ("smallint", "integer", "bigint"),
    ("tourney_hand_histories", "history"): ("text", "character varying", "character", "bytea"),
}

_USER_TABLES_SQL = """/* pt4-schema:tables */
SELECT table_schema, table_name, table_type
FROM information_schema.tables
WHERE table_name = ANY(%s)
  AND table_schema NOT IN ('pg_catalog', 'information_schema')
ORDER BY table_schema, table_name
"""

_COLUMNS_SQL = """/* pt4-schema:columns */
SELECT table_schema, table_name, column_name, ordinal_position,
       data_type, udt_name, is_nullable, character_maximum_length,
       numeric_precision, numeric_scale
FROM information_schema.columns
WHERE table_schema = %s AND table_name = ANY(%s)
ORDER BY table_schema, table_name, ordinal_position
"""

_CONSTRAINTS_SQL = """/* pt4-schema:constraints */
SELECT tc.table_schema, tc.table_name, tc.constraint_name, tc.constraint_type
FROM information_schema.table_constraints tc
WHERE tc.table_schema = %s AND tc.table_name = ANY(%s)
ORDER BY tc.table_schema, tc.table_name, tc.constraint_name
"""

_KEY_COLUMNS_SQL = """/* pt4-schema:key-columns */
SELECT table_schema, table_name, constraint_name, column_name,
       ordinal_position, position_in_unique_constraint
FROM information_schema.key_column_usage
WHERE table_schema = %s AND table_name = ANY(%s)
ORDER BY table_schema, table_name, constraint_name, ordinal_position
"""

_REFERENTIAL_CONSTRAINTS_SQL = """/* pt4-schema:referential-constraints */
SELECT rc.constraint_schema, rc.constraint_name, rc.unique_constraint_schema,
       rc.unique_constraint_name, rc.match_option, rc.update_rule, rc.delete_rule
FROM information_schema.referential_constraints rc
WHERE (rc.constraint_schema, rc.constraint_name) IN (
    SELECT tc.constraint_schema, tc.constraint_name
    FROM information_schema.table_constraints tc
    WHERE tc.table_schema = %s AND tc.table_name = ANY(%s)
      AND tc.constraint_type = 'FOREIGN KEY'
)
ORDER BY rc.constraint_schema, rc.constraint_name, rc.unique_constraint_schema,
         rc.unique_constraint_name, rc.match_option, rc.update_rule, rc.delete_rule
"""

_INDEXES_SQL = """/* pt4-schema:indexes */
SELECT schemaname, tablename, indexname, indexdef
FROM pg_catalog.pg_indexes
WHERE schemaname = %s AND tablename = ANY(%s)
ORDER BY schemaname, tablename, indexname
"""

_CONSTRAINT_LINKS_SQL = """/* pt4-schema:constraint-links */
SELECT ns.nspname, src.relname, c.conname, c.contype,
       ARRAY(SELECT a.attname
             FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord)
             JOIN pg_catalog.pg_attribute a
               ON a.attrelid = c.conrelid AND a.attnum = k.attnum
             ORDER BY k.ord),
       ref_ns.nspname, ref.relname,
       ARRAY(SELECT a.attname
             FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, ord)
             JOIN pg_catalog.pg_attribute a
               ON a.attrelid = c.confrelid AND a.attnum = k.attnum
             ORDER BY k.ord),
       c.convalidated, c.confupdtype, c.confdeltype, c.confmatchtype
FROM pg_catalog.pg_constraint c
JOIN pg_catalog.pg_class src ON src.oid = c.conrelid
JOIN pg_catalog.pg_namespace ns ON ns.oid = src.relnamespace
LEFT JOIN pg_catalog.pg_class ref ON ref.oid = c.confrelid
LEFT JOIN pg_catalog.pg_namespace ref_ns ON ref_ns.oid = ref.relnamespace
WHERE ns.nspname = %s AND src.relname = ANY(%s)
  AND c.contype IN ('p', 'u', 'f')
ORDER BY ns.nspname, src.relname, c.conname
"""


class SchemaDiscoveryError(RuntimeError):
    """Raised when a safe schema manifest cannot be produced."""


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _as_json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _installed_pt4_metadata() -> tuple[str | None, str | None]:
    """Return local stock PT4 definition hash and app version, without copying it."""
    bundles = (Path("/Applications/PokerTracker 4.app"), Path.home() / "Applications" / "PokerTracker 4.app")
    for bundle in bundles:
        definitions = bundle / "Contents/Resources/Data/Stats/StatDefinitions.pt4"
        if not definitions.is_file():
            continue
        fingerprint = _sha256(definitions.read_bytes())
        version = None
        try:
            with (bundle / "Contents/Info.plist").open("rb") as handle:
                info = plistlib.load(handle)
            version = str(info.get("CFBundleVersion")) if info.get("CFBundleVersion") else None
        except (OSError, ValueError, plistlib.InvalidFileException):
            version = None
        return fingerprint, version
    return None, None


@contextmanager
def _cursor(conn: Any) -> Iterator[Any]:
    with conn.cursor() as cur:
        yield cur


def _read_only_gate(conn: Any) -> tuple[str, str, str | None]:
    """Verify both server-enforced read-only settings before catalog reads."""
    with _cursor(conn) as cur:
        cur.execute("SELECT pg_catalog.set_config('statement_timeout', %s, false)", (STATEMENT_TIMEOUT,))
        cur.execute("SHOW transaction_read_only")
        tx = cur.fetchone()
        cur.execute("SHOW default_transaction_read_only")
        default = cur.fetchone()
        cur.execute("SHOW server_version")
        server = cur.fetchone()
    transaction_read_only = str(tx[0]).lower() if tx else "missing"
    default_transaction_read_only = str(default[0]).lower() if default else "missing"
    if transaction_read_only != "on" or default_transaction_read_only != "on":
        raise SchemaDiscoveryError("PT4 read-only gate failed; catalog discovery aborted")
    return transaction_read_only, default_transaction_read_only, str(server[0]) if server else None


def _fetch(cur: Any, query: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
    cur.execute(query, params)
    return list(cur.fetchall())


def _table_records(rows: list[tuple[Any, ...]]) -> list[dict[str, str]]:
    return [{"schema": str(row[0]), "table": str(row[1]), "kind": str(row[2])} for row in rows]


def _group_key_rows(
    rows: list[tuple[Any, ...]], *, with_position: bool
) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = (str(row[0]), str(row[1]), str(row[2]))
        item: dict[str, Any] = {"column": str(row[3]), "ordinal_position": int(row[4])}
        if with_position:
            item["position_in_unique_constraint"] = row[5]
        grouped.setdefault(key, []).append(item)
    return grouped


def _assemble_constraints(
    constraint_rows: list[tuple[Any, ...]],
    key_rows: list[tuple[Any, ...]],
    constraint_links: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge constraint metadata by source table and name.

    PostgreSQL allows several tables of one schema to share a constraint name,
    so foreign-key rules come from the table-qualified pg_constraint links.
    """
    keys = _group_key_rows(key_rows, with_position=True)
    links = {(link["schema"], link["table"], link["name"]): link for link in constraint_links}
    constraints = []
    for row in constraint_rows:
        schema, table, name, kind = row
        key = (str(schema), str(table), str(name))
        link = links.get(key, {})
        constraints.append(
            {
                "schema": str(schema),
                "table": str(table),
                "name": str(name),
                "type": str(kind),
                "columns": keys.get(key, []),
                "update_rule": link.get("update_rule"),
                "delete_rule": link.get("delete_rule"),
                "match_option": link.get("match_option"),
            }
        )
    return constraints


def _referential_action(code: Any) -> str:
    return {
        "a": "NO ACTION",
        "r": "RESTRICT",
        "c": "CASCADE",
        "n": "SET NULL",
        "d": "SET DEFAULT",
    }.get(code, "UNKNOWN")


def _unqualified_column_collisions(columns: list[dict[str, Any]]) -> dict[str, list[str]]:
    tables_by_name: dict[str, set[str]] = {}
    for column in columns:
        tables_by_name.setdefault(column["name"], set()).add(column["table"])
    return {name: sorted(tables) for name, tables in tables_by_name.items() if len(tables) > 1}


def _catalog_details(cur: Any, table_names: list[str]) -> dict[str, Any]:
    column_rows = _fetch(cur, _COLUMNS_SQL, (SUPPORTED_SCHEMA, table_names))
    columns = [
        {
            "schema": str(row[0]),
            "table": str(row[1]),
            "name": str(row[2]),
            "ordinal_position": int(row[3]),
            "data_type": str(row[4]),
            "udt_name": str(row[5]),
            "nullable": str(row[6]).upper() == "YES",
            "character_maximum_length": row[7],
            "numeric_precision": row[8],
            "numeric_scale": row[9],
        }
        for row in column_rows
    ]
    constraint_rows = _fetch(cur, _CONSTRAINTS_SQL, (SUPPORTED_SCHEMA, table_names))
    key_rows = _fetch(cur, _KEY_COLUMNS_SQL, (SUPPORTED_SCHEMA, table_names))
    referential_rows = _fetch(cur, _REFERENTIAL_CONSTRAINTS_SQL, (SUPPORTED_SCHEMA, table_names))
    referential_metadata = [
        {
            "constraint_schema": str(row[0]),
            "constraint_name": str(row[1]),
            "unique_constraint_schema": str(row[2]),
            "unique_constraint_name": str(row[3]),
            "match_option": str(row[4]),
            "update_rule": str(row[5]),
            "delete_rule": str(row[6]),
            "source_table_qualified": False,
        }
        for row in referential_rows
    ]
    index_rows = _fetch(cur, _INDEXES_SQL, (SUPPORTED_SCHEMA, table_names))
    indexes = [
        {"schema": str(row[0]), "table": str(row[1]), "name": str(row[2]), "definition": str(row[3])}
        for row in index_rows
    ]
    link_rows = _fetch(cur, _CONSTRAINT_LINKS_SQL, (SUPPORTED_SCHEMA, table_names))
    constraint_targets = [
        {
            "schema": str(row[5]),
            "table": str(row[6]),
            "constraint_name": str(row[2]),
            "column": str(column),
            "ordinal_position": position,
        }
        for row in link_rows
        if row[6] is not None
        for position, column in enumerate(row[7] or [], start=1)
    ]
    constraint_links = [
        {
            "schema": str(row[0]),
            "table": str(row[1]),
            "name": str(row[2]),
            "type": str(row[3]),
            "columns": [str(name) for name in (row[4] or [])],
            "referenced_schema": str(row[5]) if row[5] is not None else None,
            "referenced_table": str(row[6]) if row[6] is not None else None,
            "referenced_columns": [str(name) for name in (row[7] or [])],
            "validated": bool(row[8]),
            # PostgreSQL stores a blank, not NULL, in these fields for other kinds.
            "update_rule": _referential_action(row[9]) if row[3] == "f" else None,
            "delete_rule": _referential_action(row[10]) if row[3] == "f" else None,
            "match_option": (
                {"s": "SIMPLE", "f": "FULL", "p": "PARTIAL"}.get(row[11], "UNKNOWN") if row[3] == "f" else None
            ),
        }
        for row in link_rows
    ]
    constraints = _assemble_constraints(constraint_rows, key_rows, constraint_links)
    return {
        "columns": columns,
        "constraints": constraints,
        "constraint_targets": constraint_targets,
        "referential_constraint_metadata": referential_metadata,
        "constraint_links": constraint_links,
        "indexes": indexes,
    }


def discover_schema(conn: Any, requested_metrics: tuple[str, ...] = DEFAULT_METRICS) -> dict[str, Any]:
    """Return a bounded catalog manifest for the allowlisted PT4 tables.

    The query discovers duplicate table names across user schemas before it
    reads details. The current reviewed adapter supports only ``public``; a
    relevant table found elsewhere is reported as unsupported and is not used.
    """
    gate = _read_only_gate(conn)
    with conn.transaction():
        with _cursor(conn) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute(
                "SELECT pg_catalog.set_config('statement_timeout', %s, true)",
                (STATEMENT_TIMEOUT,),
            )
            table_rows = _fetch(cur, _USER_TABLES_SQL, (list(RELEVANT_TABLES),))
            tables = _table_records(table_rows)
            by_name: dict[str, list[str]] = {}
            for table in tables:
                by_name.setdefault(table["table"], []).append(table["schema"])
            ambiguous = {name: schemas for name, schemas in by_name.items() if len(set(schemas)) > 1}
            unsupported = [table for table in tables if table["schema"] != SUPPORTED_SCHEMA]
            unsupported_kinds = [table for table in tables if table["kind"] != "BASE TABLE"]

            public_names = [
                name
                for name in RELEVANT_TABLES
                if (SUPPORTED_SCHEMA, name) in {(t["schema"], t["table"]) for t in tables}
            ]
            details: dict[str, Any] = {
                "columns": [],
                "constraints": [],
                "constraint_targets": [],
                "constraint_links": [],
                "indexes": [],
            }
            details_available = False
            # Do not resolve same-name objects by search_path or inspect a table
            # in an unreviewed schema. Any duplicate relevant name fails closed.
            if not ambiguous and not unsupported and not unsupported_kinds:
                details = _catalog_details(cur, public_names)
                details_available = True

    columns = details["columns"]

    discovered = {(item["schema"], item["table"]) for item in tables}
    missing_tables = [name for name in RELEVANT_TABLES if (SUPPORTED_SCHEMA, name) not in discovered]
    columns_by_table: dict[str, set[str]] = {}
    for column in columns:
        columns_by_table.setdefault(column["table"], set()).add(column["name"])
    missing_columns = {
        table: [column for column in required if column not in columns_by_table.get(table, set())]
        for table, required in REQUIRED_COLUMNS.items()
        if (SUPPORTED_SCHEMA, table) in discovered and details_available
    }
    missing_columns = {table: missing for table, missing in missing_columns.items() if missing}
    unexpected_types = []
    for column in columns:
        expected = EXPECTED_TYPES.get((column["table"], column["name"]))
        if expected and column["data_type"] not in expected:
            unexpected_types.append(
                {
                    "table": column["table"],
                    "column": column["name"],
                    "observed": column["data_type"],
                    "expected_any_of": list(expected),
                }
            )
    errors = []
    if ambiguous:
        errors.append("ambiguous_table_names_across_schemas")
    if unsupported:
        errors.append("relevant_tables_in_unsupported_schema")
    if unsupported_kinds:
        errors.append("relevant_objects_not_base_tables")
    if unexpected_types:
        errors.append("unexpected_required_column_types")

    schema_payload = {
        "supported_schema": SUPPORTED_SCHEMA,
        "tables": tables,
        "columns": columns,
        **details,
        "missing_tables": missing_tables,
        "missing_required_columns": missing_columns,
        "unexpected_required_column_types": unexpected_types,
        "unqualified_column_collisions": _unqualified_column_collisions(columns),
        "ambiguous_tables": ambiguous,
        "unsupported_schema_tables": unsupported,
        "unsupported_object_kinds": unsupported_kinds,
        "detail_inventory_status": "complete" if details_available else "blocked_by_schema_name_or_kind",
    }
    pt4_definition_fingerprint, pt4_application_version = _installed_pt4_metadata()
    catalog_complete = not errors and not missing_tables and not missing_columns
    native_metric_support = {metric: "unverified_pending_join_validation" for metric in requested_metrics}
    return {
        "schema_version": SCHEMA_VERSION,
        "source_mode": "live_pt4_catalog_only",
        "created_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "discovery_mode": "catalog_only_no_player_rows",
        "catalog_query_version": CATALOG_QUERY_VERSION,
        "statement_timeout": STATEMENT_TIMEOUT,
        "read_only_gate": {"transaction_read_only": gate[0], "default_transaction_read_only": gate[1]},
        "postgres_server_version": gate[2],
        "pt4_application_version": pt4_application_version,
        "pt4_definition_fingerprint": pt4_definition_fingerprint,
        "pt4_definition_provenance": (
            "local_installed_stock_resource_sha256" if pt4_definition_fingerprint else "unavailable"
        ),
        "catalog_inventory_complete": catalog_complete,
        "catalog_inventory_status": "complete" if catalog_complete else "incomplete",
        "native_metric_support": native_metric_support,
        "errors": errors,
        "schema_fingerprint": _sha256(_as_json_bytes(schema_payload)),
        **schema_payload,
    }


def _preflight_output_dir(output_dir: Path) -> None:
    """Reject pre-existing outputs, including broken symlinks, before PT4 access."""
    if output_dir.exists() or output_dir.is_symlink():
        raise FileExistsError("schema output path must not already exist")
    if output_dir.parent.exists() and not output_dir.parent.is_dir():
        raise NotADirectoryError("schema output parent is not a directory")


def _safe_sqlstate(exc: Exception) -> str | None:
    state = getattr(exc, "sqlstate", None)
    return state if isinstance(state, str) and re.fullmatch(r"[0-9A-Z]{5}", state) else None


def _failure_category(stage: str, exc: Exception, sqlstate: str | None) -> str:
    stage_categories = {
        "connect": "connection_failed",
        "catalog": "catalog_query",
        "connection_close": "connection_close",
        "credential_prompt": "credential_prompt",
    }
    if stage == "connect" and sqlstate == "28P01":
        stage_categories[stage] = "authentication_failed"
    elif stage == "connect" and isinstance(exc, (RuntimeError, SchemaDiscoveryError)):
        stage_categories[stage] = "read_only_gate"
    elif stage == "catalog" and isinstance(exc, SchemaDiscoveryError):
        stage_categories[stage] = "read_only_gate"
    elif stage == "catalog" and sqlstate == "42501":
        stage_categories[stage] = "catalog_permission"
    elif stage == "catalog" and (sqlstate == "57014" or isinstance(exc, TimeoutError)):
        stage_categories[stage] = "catalog_timeout"
    return stage_categories.get(stage, "manifest_output")


def _write_manifest(output_dir: Path, manifest: dict[str, Any]) -> Path:
    _preflight_output_dir(output_dir)
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(mode=stat.S_IRWXU, exist_ok=False)
    path = output_dir / "pt4-schema-manifest.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return path


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True, help="explicitly enable live catalog inspection")
    parser.add_argument(
        "--metrics", required=True, help="comma-separated requested metrics to record in the discovery manifest"
    )
    parser.add_argument("--output-dir", required=True, type=Path, help="new private directory for catalog-only output")
    parser.add_argument("--schema", default=SUPPORTED_SCHEMA, help="supported PT4 schema name (currently public only)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    metrics = tuple(dict.fromkeys(part.strip() for part in args.metrics.split(",") if part.strip()))
    allowed_metrics = {"vpip", "pfr", "3bet", "4bet_plus"}
    if not metrics or set(metrics) - allowed_metrics:
        raise SystemExit("unsupported or empty metrics list")
    if args.schema != SUPPORTED_SCHEMA:
        raise SystemExit(f"unsupported PT4 schema: {args.schema}")
    try:
        _preflight_output_dir(args.output_dir)
    except OSError:
        print("Schema output path must be new and unused.", file=sys.stderr)
        return 2
    if not sys.stdin.isatty():
        raise SystemExit("interactive TTY required for secure PT4 password prompt")
    stage = "credential_prompt"
    try:
        config = Pt4Config.from_env()
        config.password = getpass.getpass("PokerTracker 4 PostgreSQL password: ")
        stage = "manifest_output"
        _preflight_output_dir(args.output_dir)
        stage = "connect"
        conn = connect_pt4(config, connect_timeout=10, statement_timeout=STATEMENT_TIMEOUT)
        try:
            stage = "catalog"
            manifest = discover_schema(conn, metrics)
        except Exception:
            with contextlib.suppress(Exception):
                conn.close()
            raise
        stage = "connection_close"
        conn.close()
        stage = "manifest_output"
        manifest["requested_metrics"] = list(metrics)
        path = _write_manifest(args.output_dir, manifest)
    except Exception as exc:
        sqlstate = _safe_sqlstate(exc)
        failure = {"status": "error", "failure_category": _failure_category(stage, exc, sqlstate)}
        if sqlstate:
            failure["sqlstate"] = sqlstate
        print(json.dumps(failure, sort_keys=True), file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "catalog_inventory_complete": manifest["catalog_inventory_complete"],
                "catalog_inventory_status": manifest["catalog_inventory_status"],
                "native_metric_support": manifest["native_metric_support"],
                "schema_fingerprint": manifest["schema_fingerprint"],
                "manifest": str(path),
            }
        )
    )
    return 0 if manifest["catalog_inventory_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
