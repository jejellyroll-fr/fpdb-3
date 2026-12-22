"""Read explicit statistical counters from a freshly imported FPDB SQLite DB.

This module deliberately exports only to a private run directory. The raw
``handId`` / ``playerId`` fields are database-local and must be reconciled to
anonymous source keys before any shared report is produced.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import sqlite3
from pathlib import Path
from typing import Any

PLAYER_COUNTERS: dict[str, str] = {
    "vpip_done": "street0VPI",
    "vpip_opp": "street0VPIChance",
    "pfr_done": "street0Aggr",
    "pfr_opp": "street0AggrChance",
    "threebet_done": "street0_3BDone",
    "threebet_opp": "street0_3BChance",
    "fourbet_done": "street0_4BDone",
    "fourbet_opp": "street0_4BChance",
    "cold_fourbet_done": "street0_C4BDone",
    "cold_fourbet_opp": "street0_C4BChance",
    "squeeze_done": "street0_SqueezeDone",
    "squeeze_opp": "street0_SqueezeChance",
    "steal_done": "stealDone",
    "steal_opp": "stealChance",
    "fold_to_2bet_done": "street0_FoldTo2BDone",
    "fold_to_2bet_opp": "street0_FoldTo2BChance",
    "fold_to_3bet_done": "street0_FoldTo3BDone",
    "fold_to_3bet_opp": "street0_FoldTo3BChance",
    "fold_to_4bet_done": "street0_FoldTo4BDone",
    "fold_to_4bet_opp": "street0_FoldTo4BChance",
    "fold_to_squeeze_done": "street0_FoldToSqueezeDone",
    "fold_to_squeeze_opp": "street0_FoldToSqueezeChance",
}

ROW_CONTEXT = ("id", "handId", "playerId", "position", "seatNo")
HAND_CONTEXT = ("id", "siteHandNo", "gametypeId", "fileId", "startTime")
SITE_QUERY = """SELECT hp.id AS fpdb_hp_id, h.id AS fpdb_hand_id,
       hp.playerId AS fpdb_player_id, hp.position, hp.seatNo,
       h.siteHandNo, h.startTime, s.name AS site_name,
       p.name AS player_name,
       {columns}
FROM HandsPlayers AS hp
JOIN Hands AS h ON h.id = hp.handId
JOIN Players AS p ON p.id = hp.playerId
JOIN Gametypes AS g ON g.id = h.gametypeId
JOIN Sites AS s ON s.id = g.siteId
ORDER BY h.id, hp.id"""


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _require_schema(connection: sqlite3.Connection, table: str, required: set[str]) -> None:
    present = _columns(connection, table)
    missing = required - present
    if missing:
        raise ValueError(f"fresh FPDB database missing {table} fields: {', '.join(sorted(missing))}")


def _write_rows(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def _database_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_private_dir(path: Path, label: str) -> None:
    if not path.exists():
        path.mkdir(mode=0o700)
    if path.stat().st_mode & 0o077:
        raise ValueError(f"{label} must be private (mode 0700)")


def _read_pt4_histories(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = {"pt4_hand_id", "site", "hand_no", "history"}
        if not required <= set(reader.fieldnames or []):
            raise ValueError("PT4 histories export is missing required fields")
        rows = list(reader)
    if not rows:
        raise ValueError("PT4 histories export is empty")
    return rows


def materialize_pt4_histories(
    histories_csv: Path,
    output_dir: Path,
    *,
    index_path: Path,
    pseudonym_key: bytes,
) -> dict[str, Any]:
    """Write one private import file per selected PT4 history.

    Input CSV is Agent 7's private schema. Output filenames are opaque HMAC
    tokens; the separate index is private and maps each filename back to the
    PT4 hand id for automatic reconciliation after production import.
    """
    if len(pseudonym_key) < 32:
        raise ValueError("per-run pseudonym key must be at least 32 bytes")
    _ensure_private_dir(index_path.parent, "PT4 history index directory")
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    _ensure_private_dir(output_dir, "PT4 history directory")
    rows = _read_pt4_histories(histories_csv)

    seen_hand_ids: set[str] = set()
    seen_tokens: set[str] = set()
    index_rows: list[dict[str, str]] = []
    for row in rows:
        hand_id = row["pt4_hand_id"].strip()
        history = row["history"]
        if not hand_id or not history.strip() or hand_id in seen_hand_ids:
            raise ValueError("PT4 histories export has empty or duplicate selected hands")
        seen_hand_ids.add(hand_id)
        token = hmac.new(pseudonym_key, hand_id.encode("utf-8"), hashlib.sha256).hexdigest()
        if token in seen_tokens:
            raise ValueError("pseudonym token collision in PT4 history set")
        seen_tokens.add(token)
        filename = f"hand-{token}.txt"
        path = output_dir / filename
        if path.exists():
            raise ValueError("private import source already exists; refusing stale-source reuse")
        path.write_text(history, encoding="utf-8")
        path.chmod(0o600)
        index_rows.append(
            {
                "pt4_hand_id": hand_id,
                "site": row["site"].strip(),
                "hand_no": row["hand_no"].strip(),
                "filename": filename,
                "history_sha256": hashlib.sha256(history.encode("utf-8")).hexdigest(),
            }
        )

    index_path.parent.chmod(0o700)
    with index_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["pt4_hand_id", "site", "hand_no", "filename", "history_sha256"],
        )
        writer.writeheader()
        writer.writerows(index_rows)
    index_path.chmod(0o600)
    return {
        "status": "private-histories-materialized",
        "history_count": len(index_rows),
        "unique_selected_hand_ids": len(seen_hand_ids),
        "source_paths_emitted": False,
        "raw_ids_or_histories_in_public_summary": False,
        "index_path": index_path.name,
    }


def export_fresh_fpdb(database: Path, output_dir: Path, *, expected_hands: int) -> dict[str, Any]:
    """Export row counters and independent HudCache sums from a fresh SQLite DB.

    The caller must pass the database created for the current run. Export files
    include database-local IDs and player names and therefore belong only in a
    mode-0700 private directory. This function validates the expected imported
    hand count, all named columns, join cardinality, and the FK check before
    reporting the export complete. SQL NULL is retained as NULL/empty CSV, never
    coerced to zero.
    """
    database = database.resolve()
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if output_dir.stat().st_mode & 0o077:
        raise ValueError("fresh FPDB export directory must be private (mode 0700)")
    if not database.is_file():
        raise ValueError("fresh FPDB database does not exist")
    uri = f"file:{database.as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        for table, required in {
            "Hands": set(HAND_CONTEXT),
            "HandsPlayers": set(ROW_CONTEXT) | set(PLAYER_COUNTERS.values()),
            "Players": {"id", "name"},
            "Gametypes": {"id", "siteId"},
            "Sites": {"id", "name"},
            "HudCache": {"playerId", "position", *PLAYER_COUNTERS.values()},
        }.items():
            _require_schema(connection, table, required)

        db_hand_count = int(connection.execute("SELECT COUNT(*) FROM Hands").fetchone()[0])
        if db_hand_count != int(expected_hands):
            raise ValueError("fresh FPDB database hand count differs from the current import")

        projection = [f'hp."{column}" AS "{name}"' for name, column in PLAYER_COUNTERS.items()]
        query = SITE_QUERY.format(columns=",\n       ".join(projection))
        rows = [dict(row) for row in connection.execute(query)]
        distinct_rows = int(
            connection.execute(
                "SELECT COUNT(DISTINCT hp.id) FROM HandsPlayers AS hp "
                "JOIN Hands AS h ON h.id = hp.handId "
                "JOIN Players AS p ON p.id = hp.playerId "
                "JOIN Gametypes AS g ON g.id = h.gametypeId "
                "JOIN Sites AS s ON s.id = g.siteId"
            ).fetchone()[0]
        )
        if distinct_rows != len(rows) or len({row["fpdb_hp_id"] for row in rows}) != len(rows):
            raise ValueError("fresh FPDB export join multiplied or duplicated player-hand rows")

        hud_projection = [f'hc."{column}" AS "{name}"' for name, column in PLAYER_COUNTERS.items()]
        hud_query = (
            "SELECT hc.id AS fpdb_hudcache_id, hc.playerId AS fpdb_player_id, "
            "hc.position, hc.gametypeId, hc.n, " + ", ".join(hud_projection) + " FROM HudCache AS hc ORDER BY hc.id"
        )
        hud_rows = [dict(row) for row in connection.execute(hud_query)]
        fk_errors = list(connection.execute("PRAGMA foreign_key_check"))
        if fk_errors:
            raise ValueError("fresh FPDB database has foreign-key violations")

        fields = [
            "fpdb_hp_id",
            "fpdb_hand_id",
            "fpdb_player_id",
            "siteHandNo",
            "site_name",
            "player_name",
            "position",
            "seatNo",
            "startTime",
        ]
        fields.extend(PLAYER_COUNTERS)
        hud_fields = ["fpdb_hudcache_id", "fpdb_player_id", "position", "gametypeId", "n", *PLAYER_COUNTERS]
        player_path = output_dir / "fpdb-handsplayers-private.csv"
        hud_path = output_dir / "fpdb-hudcache-private.csv"
        _write_rows(player_path, rows, fields)
        _write_rows(hud_path, hud_rows, hud_fields)

        summary = {
            "schema_version": 1,
            "status": "fresh-fpdb-sqlite-exported",
            "database_mode": "read_only",
            "db_hand_count": db_hand_count,
            "handsplayers_rows": len(rows),
            "distinct_joined_handsplayers_rows": distinct_rows,
            "hudcache_rows": len(hud_rows),
            "foreign_key_errors": 0,
            "null_values_preserved": True,
            "player_export_path": player_path.name,
            "hudcache_export_path": hud_path.name,
            "database_sha256": _database_sha256(database),
            "export_sha256": hashlib.sha256(player_path.read_bytes() + hud_path.read_bytes()).hexdigest(),
            "raw_identifiers_in_public_provenance": False,
        }
        (output_dir / "fresh-export-private-provenance.json").write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return summary
    finally:
        connection.close()
