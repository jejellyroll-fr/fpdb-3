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
import os
import re
import sqlite3
import unicodedata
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
# PokerStarsToFpdb.POKERSTARS_SKIN_IDS lists the importer-supported skins.
PT4_FPDB_SITE_ALIASES = {
    "pokerstars": frozenset(
        {
            "pokerstars.com",
            "pokerstars.fr",
            "pokerstars.it",
            "pokerstars.es",
            "pokerstars.pt",
            "pokerstars.eu",
            "pokerstars.de",
            "pokerstars.uk",
            "pokerstars.ro",
            "pokerstars on betfair",
            "pokerstars on paddy power",
            "pokerstars on sky",
            "pokerstars on sisal",
            "pokerstars on snai",
        }
    )
}
SITE_QUERY = """SELECT hp.id AS fpdb_hp_id, h.id AS fpdb_hand_id,
       hp.playerId AS fpdb_player_id, hp.position, hp.seatNo,
       h.siteHandNo, h.startTime, s.name AS site_name,
       p.name AS player_name, f.file AS source_file_path,
       {columns}
FROM HandsPlayers AS hp
JOIN Hands AS h ON h.id = hp.handId
JOIN Players AS p ON p.id = hp.playerId
JOIN Gametypes AS g ON g.id = h.gametypeId
JOIN Files AS f ON f.id = h.fileId
JOIN Sites AS s ON s.id = g.siteId
ORDER BY h.id, hp.id"""


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[0]) for row in connection.execute("SELECT name FROM pragma_table_info(?)", (table,))}


def _quote_identifier(identifier: str) -> str:
    """Quote a schema identifier after restricting it to SQLite's simple names."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", identifier):
        raise ValueError("unsupported SQL identifier")
    return f'"{identifier}"'


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def _require_columns(rows: list[dict[str, str]], columns: set[str], label: str) -> None:
    found = set(rows[0]) if rows else set()
    missing = columns - found
    if missing:
        raise ValueError(f"{label} is missing required columns: {', '.join(sorted(missing))}")


def _normalize_identity_text(value: str) -> str:
    """Normalize a site or player name for private matching."""
    if not isinstance(value, str):
        raise ValueError("private identity field is missing")
    return unicodedata.normalize("NFC", " ".join(value.split())).casefold()


def _record_scoped_player(
    site: str,
    name: str,
    player_id: str,
    by_name: dict[tuple[str, str], str],
    by_id: dict[tuple[str, str], str],
) -> None:
    """Require a one-to-one name/ID mapping within each site."""
    if not site or not name or not isinstance(player_id, str) or not player_id.strip():
        raise ValueError("private row has missing site or player identity")
    player_id = player_id.strip()
    if by_name.setdefault((site, name), player_id) != player_id:
        raise ValueError("private site player name maps to multiple identities")
    if by_id.setdefault((site, player_id), name) != name:
        raise ValueError("private site player identity maps to multiple names")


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
    created = not path.exists()
    if created:
        path.mkdir(mode=0o700)
    if os.name == "nt":
        try:
            _apply_private_windows_dacl(path)
        except OSError as exc:
            raise ValueError(f"{label} ACL could not be restricted to the current user") from exc
        return
    if path.stat().st_mode & 0o077:
        raise ValueError(f"{label} must be private (mode 0700)")


def _apply_private_windows_dacl(path: Path) -> None:
    """Protect a new directory and its children for the current owner only."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    descriptor = wintypes.LPVOID()
    convert = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.DWORD),
    )
    convert.restype = wintypes.BOOL
    if not convert("D:P(A;OICI;FA;;;OW)", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        set_security = advapi32.SetFileSecurityW
        set_security.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID)
        set_security.restype = wintypes.BOOL
        dacl_security_information = 0x00000004 | 0x80000000
        if not set_security(str(path.resolve()), dacl_security_information, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.LocalFree.argtypes = (wintypes.HLOCAL,)
        kernel32.LocalFree.restype = wintypes.HLOCAL
        kernel32.LocalFree(descriptor)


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


def build_live_identity_bridge(  # noqa: C901, PLR0912, PLR0915
    pt4_reference_csv: Path,
    fpdb_rows_csv: Path,
    source_index_csv: Path,
    output_dir: Path,
    *,
    pseudonym_key: bytes,
) -> dict[str, Any]:
    """Reconcile a PT4 reference to fresh FPDB rows via source file + player.

    The imported ``Files.file`` path is reduced to its opaque per-run filename.
    Names and IDs are checked within each site before producing site scoped
    anonymous player keys. Reviewed FPDB sub-sites may share one PT4 identity.
    Missing, ambiguous, or one-sided identities block the bridge.
    """
    if len(pseudonym_key) < 32:
        raise ValueError("per-run pseudonym key must be at least 32 bytes")
    _ensure_private_dir(output_dir, "live identity bridge directory")
    source_rows = _read_csv(source_index_csv)
    pt4_rows = _read_csv(pt4_reference_csv)
    fpdb_rows = _read_csv(fpdb_rows_csv)
    _require_columns(source_rows, {"pt4_hand_id", "filename", "site"}, "private source index")
    _require_columns(pt4_rows, {"pt4_hand_id", "pt4_player_id", "player_name"}, "private PT4 reference")
    _require_columns(fpdb_rows, {"source_file_path", "fpdb_player_id", "site_name", "player_name"}, "fresh FPDB export")
    if not pt4_rows or not fpdb_rows:
        raise ValueError("live identity bridge requires non-empty PT4 and fresh FPDB rows")

    token_by_hand: dict[str, str] = {}
    token_by_filename: dict[str, str] = {}
    site_by_token: dict[str, str] = {}
    for row in source_rows:
        hand_id = row["pt4_hand_id"].strip()
        site = _normalize_identity_text(row["site"])
        filename = Path(row["filename"]).name
        filename_stem = Path(filename).stem
        if not hand_id or not site or filename_stem in token_by_filename:
            raise ValueError("private source index has empty or duplicate selected hands")
        if not filename.startswith("hand-") or not filename.endswith(".txt"):
            raise ValueError("private source index has an invalid opaque filename")
        token = filename_stem[5:]
        if hand_id in token_by_hand or not token:
            raise ValueError("private source index is not one-to-one")
        token_by_hand[hand_id] = token
        token_by_filename[filename_stem] = token
        site_by_token[token] = site

    def private_key(*parts: str) -> str:
        payload = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hmac.new(pseudonym_key, payload, hashlib.sha256).hexdigest()

    def row_key(token: str, site: str, name: str) -> str:
        if not token or not site or not name:
            raise ValueError("private row has missing source or player identity")
        return private_key("row", token, site, name)

    pt4_by_key: dict[str, dict[str, str]] = {}
    pt4_identity_by_key: dict[str, tuple[str, str, str]] = {}
    pt4_by_name: dict[tuple[str, str], str] = {}
    pt4_by_id: dict[tuple[str, str], str] = {}
    seen_hand_ids: set[str] = set()
    for row in pt4_rows:
        hand_id = row["pt4_hand_id"].strip()
        token = token_by_hand.get(hand_id)
        if token is None:
            raise ValueError("PT4 reference contains a hand outside the selected source set")
        seen_hand_ids.add(hand_id)
        site = site_by_token[token]
        name = _normalize_identity_text(row["player_name"])
        player_id = row["pt4_player_id"].strip()
        _record_scoped_player(site, name, player_id, pt4_by_name, pt4_by_id)
        key = row_key(token, site, name)
        if key in pt4_by_key:
            raise ValueError("PT4 selected hand/player identity is not unique")
        pt4_identity_by_key[key] = (hand_id, player_id, site)
        hand_anon = private_key("hand", token)
        player_anon = private_key("player", site, player_id)
        pt4_by_key[key] = {
            "cohort_key_hmac": key,
            "hand_anon": f"h{hand_anon[:32]}",
            "player_anon": f"p{player_anon[:32]}",
            **{
                name: value
                for name, value in row.items()
                if name not in {"pt4_hand_id", "pt4_player_id", "player_name"}
            },
        }
    if seen_hand_ids != set(token_by_hand):
        raise ValueError("PT4 reference does not cover every selected source hand")

    fpdb_by_key: dict[str, dict[str, str]] = {}
    fpdb_identity_by_key: dict[str, str] = {}
    fpdb_by_name: dict[tuple[str, str], str] = {}
    fpdb_by_id: dict[tuple[str, str], str] = {}
    for row in fpdb_rows:
        # Importer.addFileToList stores Files.file without its extension.
        filename = Path(row["source_file_path"]).stem
        token = token_by_filename.get(filename)
        if token is None:
            raise ValueError("fresh FPDB row references a source outside the current live run")
        site = _normalize_identity_text(row["site_name"])
        pt4_site = site_by_token[token]
        if site != pt4_site and site not in PT4_FPDB_SITE_ALIASES.get(pt4_site, frozenset()):
            raise ValueError("fresh FPDB row site does not match its selected source hand")
        name = _normalize_identity_text(row["player_name"])
        fpdb_player_id = row["fpdb_player_id"]
        _record_scoped_player(site, name, fpdb_player_id, fpdb_by_name, fpdb_by_id)
        key = row_key(token, pt4_site, name)
        if key in fpdb_by_key:
            raise ValueError("fresh FPDB hand/player identity is not unique")
        fpdb_identity_by_key[key] = fpdb_player_id.strip()
        aliases = {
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
        }
        fpdb_payload = {
            aliases.get(name, name): value
            for name, value in row.items()
            if name
            not in {
                "source_file_path",
                "fpdb_hp_id",
                "fpdb_hand_id",
                "fpdb_player_id",
                "player_name",
                "siteHandNo",
                "site_name",
                "startTime",
            }
        }
        fpdb_by_key[key] = {
            "cohort_key_hmac": key,
            **fpdb_payload,
        }

    pt4_keys, fpdb_keys = set(pt4_by_key), set(fpdb_by_key)
    common = pt4_keys & fpdb_keys
    if pt4_keys - fpdb_keys or fpdb_keys - pt4_keys:
        raise ValueError("live PT4 and fresh FPDB row populations do not reconcile one-to-one")
    if len(common) != len(pt4_rows) or len(common) != len(fpdb_rows):
        raise ValueError("live identity bridge row counts are inconsistent")
    pt4_identity_by_fpdb_id: dict[str, tuple[str, str]] = {}
    for key in common:
        _, pt4_player_id, pt4_site = pt4_identity_by_key[key]
        fpdb_player_id = fpdb_identity_by_key[key]
        if pt4_identity_by_fpdb_id.setdefault(fpdb_player_id, (pt4_site, pt4_player_id)) != (pt4_site, pt4_player_id):
            raise ValueError("fresh FPDB player identity maps to multiple PT4 identities")

    _write_rows(
        output_dir / "pt4-live-keyed-private.csv",
        list(pt4_by_key.values()),
        list(next(iter(pt4_by_key.values()))),
    )
    _write_rows(
        output_dir / "fpdb-live-keyed-private.csv",
        list(fpdb_by_key.values()),
        list(next(iter(fpdb_by_key.values()))),
    )
    bridge_rows = [
        {
            "cohort_key_hmac": key,
            "hand_anon": pt4_by_key[key]["hand_anon"],
            "player_anon": pt4_by_key[key]["player_anon"],
            "pt4_hand_id": pt4_identity_by_key[key][0],
            "pt4_player_id": pt4_identity_by_key[key][1],
            "site_key": pt4_identity_by_key[key][2],
        }
        for key in sorted(common)
    ]
    bridge_path = output_dir / "live-identity-bridge-private.csv"
    _write_rows(
        bridge_path,
        bridge_rows,
        ["cohort_key_hmac", "hand_anon", "player_anon", "pt4_hand_id", "pt4_player_id", "site_key"],
    )
    bridge_path.chmod(0o600)
    return {
        "status": "exact-live-source-identity-bridge",
        "pt4_rows": len(pt4_rows),
        "fpdb_rows": len(fpdb_rows),
        "common_rows": len(common),
        "pt4_only_rows": 0,
        "fpdb_only_rows": 0,
        "duplicate_rows": 0,
        "site_scoped_identity_verified": True,
        "private_bridge_contains_source_ids": True,
        "raw_ids_or_names_emitted": False,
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
    _ensure_private_dir(output_dir, "fresh FPDB export directory")
    if not database.is_file():
        raise ValueError("fresh FPDB database does not exist")
    uri = f"file:{database.as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        for table, required in {
            "Hands": set(HAND_CONTEXT),
            "Files": {"id", "file"},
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

        projection = [
            f"hp.{_quote_identifier(column)} AS {_quote_identifier(name)}" for name, column in PLAYER_COUNTERS.items()
        ]
        # Counter names come from the fixed PLAYER_COUNTERS mapping and are identifier-quoted.
        query = SITE_QUERY.format(columns=",\n       ".join(projection))  # nosec B608  # nosemgrep
        rows = [dict(row) for row in connection.execute(query)]  # nosec B608  # nosemgrep
        distinct_rows = int(
            connection.execute(
                "SELECT COUNT(DISTINCT hp.id) FROM HandsPlayers AS hp "
                "JOIN Hands AS h ON h.id = hp.handId "
                "JOIN Players AS p ON p.id = hp.playerId "
                "JOIN Gametypes AS g ON g.id = h.gametypeId "
                "JOIN Files AS f ON f.id = h.fileId "
                "JOIN Sites AS s ON s.id = g.siteId"
            ).fetchone()[0]
        )
        if distinct_rows != len(rows) or len({row["fpdb_hp_id"] for row in rows}) != len(rows):
            raise ValueError("fresh FPDB export join multiplied or duplicated player-hand rows")

        hud_projection = [
            f"hc.{_quote_identifier(column)} AS {_quote_identifier(name)}" for name, column in PLAYER_COUNTERS.items()
        ]
        hud_query = (
            "SELECT hc.id AS fpdb_hudcache_id, hc.playerId AS fpdb_player_id, "
            "hc.position, hc.gametypeId, hc.n, " + ", ".join(hud_projection) + " FROM HudCache AS hc ORDER BY hc.id"  # nosec B608  # nosemgrep
        )  # nosec B608  # nosemgrep
        hud_rows = [dict(row) for row in connection.execute(hud_query)]  # nosec B608  # nosemgrep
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
            "source_file_path",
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
            "handsplayers_sha256": hashlib.sha256(player_path.read_bytes()).hexdigest(),
            "hudcache_sha256": hashlib.sha256(hud_path.read_bytes()).hexdigest(),
            "export_sha256": hashlib.sha256(player_path.read_bytes() + hud_path.read_bytes()).hexdigest(),
            "raw_identifiers_in_public_provenance": False,
        }
        (output_dir / "fresh-export-private-provenance.json").write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return summary
    finally:
        connection.close()
