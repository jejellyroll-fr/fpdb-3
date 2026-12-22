"""Bounded, guarded PT4 source and reference extraction for audit runs.

Raw histories and PT4 identities are written only into the caller's private
run directory. The manifest contains counts, filters, schema/fingerprint data,
and read-only gate results, but never row identifiers or names.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import plistlib
import re
import stat
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .connection import Pt4Config, connect_pt4

SCHEMA_VERSION = 1
SUPPORTED_METRICS = {
    "vpip": ("flg_vpip",),
    "pfr": ("cnt_p_raise",),
    "3bet": ("flg_p_3bet", "flg_p_3bet_opp"),
    "4bet": ("flg_p_4bet", "flg_p_4bet_opp"),
    "c4bet": ("flg_p_4bet", "flg_p_4bet_opp", "flg_p_3bet_def_opp"),
    "4bet_plus": ("flg_p_4bet", "flg_p_4bet_opp"),
    "squeeze": ("enum_p_squeeze_action", "flg_p_squeeze_opp"),
    "steal": ("flg_steal_att", "flg_steal_opp"),
}
_BASE_REFERENCE_COLUMNS = ("id_hand", "id_player", "position")
_HAND_COLUMNS = ("id_hand", "hand_no", "date_played")


@dataclass(frozen=True)
class LiveExtractRequest:  # pylint: disable=too-many-instance-attributes
    """Validated selection parameters for one bounded extraction."""

    limit: int
    sites: tuple[str, ...] = ("PokerStars", "Winamax", "iPoker")
    variant: str | None = None
    stakes: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    seed: int = 0
    metrics: tuple[str, ...] = ("vpip", "pfr", "3bet", "4bet_plus")
    kinds: tuple[str, ...] = ("cash",)
    manifest: str | None = None
    resume: bool = False

    def validate(self) -> None:
        if self.limit < 1 or self.limit > 100_000:
            raise ValueError("limit must be between 1 and 100000")
        if not self.sites or any(not site.strip() for site in self.sites):
            raise ValueError("at least one non-empty site is required")
        unknown = set(self.metrics) - set(SUPPORTED_METRICS)
        if unknown:
            raise ValueError("unsupported metrics: " + ", ".join(sorted(unknown)))
        if self.kinds != ("cash",):
            raise ValueError("live audit extraction currently supports cash histories only")
        if self.variant or self.stakes:
            raise ValueError("variant/stakes filters are not yet verified against the installed PT4 schema")
        _validate_dates(self.date_from, self.date_to)
        if self.resume:
            raise ValueError("resume is not supported until a signed, immutable manifest is supplied")


@dataclass(frozen=True)
class LiveExtractResult:  # pylint: disable=too-many-instance-attributes
    """Private file locations plus sanitized provenance returned to the CLI."""

    schema_version: int
    source_mode: str
    manifest_path: str
    histories_path: str
    reference_rows_path: str
    selected_hand_count: int
    pt4_player_row_count: int
    pt4_version: str | None
    schema_fingerprint: str
    source_fingerprint: str
    history_fingerprint: str
    reference_fingerprint: str
    definition_fingerprint: str | None
    request_fingerprint: str
    transaction_read_only: str
    default_transaction_read_only: str
    unsupported_rooms: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    unsupported_metrics: tuple[str, ...] = ()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_dates(date_from: str | None, date_to: str | None) -> None:
    for value in (date_from, date_to):
        if value is not None:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("date filters must use YYYY-MM-DD") from exc
    if date_from and date_to and date_from > date_to:
        raise ValueError("date_from must not be after date_to")


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _columns(conn: Any, table: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
            (table,),
        )
        return {str(row[0]) for row in cur.fetchall()}


def _quote_identifier(identifier: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", identifier):
        raise ValueError("unsupported SQL identifier")
    return f'"{identifier}"'


def _gate(conn: Any) -> tuple[str, str]:
    with conn.cursor() as cur:
        cur.execute("SHOW transaction_read_only;")
        tx = cur.fetchone()
        cur.execute("SHOW default_transaction_read_only;")
        default = cur.fetchone()
    tx_value = str(tx[0]).lower() if tx else "missing"
    default_value = str(default[0]).lower() if default else "missing"
    if tx_value != "on" or default_value != "on":
        raise RuntimeError("PT4 read-only gate failed; live extraction aborted")
    return tx_value, default_value


def _write_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def _history_text(value: Any) -> str:
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    return ""


def _installed_pt4_definitions() -> tuple[str | None, str | None]:
    """Fingerprint installed stock definitions without copying them into artifacts."""
    bundles = (
        Path("/Applications/PokerTracker 4.app"),
        Path.home() / "Applications" / "PokerTracker 4.app",
    )
    for bundle in bundles:
        definitions = bundle / "Contents/Resources/Data/Stats/StatDefinitions.pt4"
        if not definitions.is_file():
            continue
        definition_fp = _sha256(definitions.read_bytes())
        version: str | None = None
        plist = bundle / "Contents/Info.plist"
        try:
            with plist.open("rb") as handle:
                info = plistlib.load(handle)
            version = str(info.get("CFBundleVersion")) if info.get("CFBundleVersion") else None
        except (OSError, ValueError, plistlib.InvalidFileException):
            version = None
        return definition_fp, version
    return None, None


def _select_hand_ids(cur: Any, request: LiveExtractRequest, supported_sites: tuple[str, ...]) -> list[int]:
    """Select a reproducible cohort with bounded, keyset-paginated reads."""
    selection_sql = (
        "SELECT h.id_hand, md5(h.id_hand::text || %s) AS sample_key FROM cash_hand_summary h "
        "JOIN cash_hand_histories x ON x.id_hand = h.id_hand "
        "JOIN lookup_sites site ON site.id_site = h.id_site "
        "WHERE site.site_name = ANY(%s) "
        "AND (%s::date IS NULL OR h.date_played >= %s::date) "
        "AND (%s::date IS NULL OR h.date_played < (%s::date + INTERVAL '1 day')) "
        "AND (%s::text IS NULL OR md5(h.id_hand::text || %s) > %s "
        "OR (md5(h.id_hand::text || %s) = %s AND h.id_hand > %s)) "
        "ORDER BY sample_key, h.id_hand LIMIT %s"
    )
    seed = str(request.seed)
    selected: list[int] = []
    cursor_key: str | None = None
    cursor_id: int | None = None
    while len(selected) < request.limit:
        page_size = min(1000, request.limit - len(selected))
        page_params = (
            seed,
            list(supported_sites),
            request.date_from,
            request.date_from,
            request.date_to,
            request.date_to,
            cursor_key,
            seed,
            cursor_key,
            seed,
            cursor_key,
            cursor_id,
            page_size,
        )
        cur.execute(selection_sql, page_params)
        page = cur.fetchall()
        if not page:
            break
        selected.extend(int(row[0]) for row in page)
        cursor_id = int(page[-1][0])
        cursor_key = str(page[-1][1])
        if len(page) < page_size:
            break
    return selected


def _fetch_population(
    conn: Any,
    request: LiveExtractRequest,
    reference_columns: tuple[str, ...],
) -> tuple[list[int], list[tuple], list[tuple], tuple[str, ...]]:
    """Select one deterministic history cohort and its reference rows in one snapshot."""
    history_sql = (
        "SELECT h.id_hand, site.site_name, h.hand_no, x.history "
        "FROM cash_hand_summary h JOIN cash_hand_histories x ON x.id_hand = h.id_hand "
        "JOIN lookup_sites site ON site.id_site = h.id_site "
        "WHERE h.id_hand = ANY(%s) ORDER BY h.id_hand"
    )
    quoted_stats = ", ".join(
        ["s." + _quote_identifier(column) for column in reference_columns[: len(_BASE_REFERENCE_COLUMNS)]]
        + ["p." + _quote_identifier("player_name")]
        + ["s." + _quote_identifier(column) for column in reference_columns[len(_BASE_REFERENCE_COLUMNS) :]]
    )
    # Metric names come only from SUPPORTED_METRICS and every identifier is strictly quoted above.
    stats_sql = (  # nosec B608  # nosemgrep
        "SELECT " + quoted_stats + " FROM cash_hand_player_statistics s JOIN player p ON p.id_player = s.id_player "  # nosec B608  # nosemgrep
        "WHERE s.id_hand = ANY(%s) ORDER BY s.id_hand, s.id_player"
    )
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '30s'")
            cur.execute("SELECT DISTINCT site_name FROM lookup_sites ORDER BY site_name")
            known_sites = {str(row[0]) for row in cur.fetchall()}
            unsupported_sites = tuple(sorted(set(request.sites) - known_sites))
            supported_sites = tuple(site for site in request.sites if site in known_sites)
            if not supported_sites:
                raise RuntimeError("no requested room names exist in the PT4 lookup table")
            selected = _select_hand_ids(cur, request, supported_sites)
            if len(selected) != len(set(selected)):
                raise RuntimeError("PT4 selection returned duplicate hand keys")
            if not selected:
                raise RuntimeError("PT4 selection returned no supported histories")
            cur.execute(history_sql, (selected,))
            history_data = cur.fetchall()
            cur.execute(stats_sql, (selected,))  # nosec B608  # nosemgrep
            reference_data = cur.fetchall()
    return selected, history_data, reference_data, unsupported_sites


def _write_bundle_files(
    root: Path, history_rows: list[dict[str, Any]], reference_rows: list[dict[str, Any]], ref_names: list[str]
) -> tuple[Path, Path, bytes, bytes]:
    history_path = root / "pt4-histories.csv"
    reference_path = root / "pt4-reference.csv"
    _write_rows(history_path, list(history_rows[0]), history_rows)
    _write_rows(reference_path, ref_names, reference_rows)
    return history_path, reference_path, history_path.read_bytes(), reference_path.read_bytes()


def _metric_projection(metrics: tuple[str, ...], available_columns: set[str]) -> tuple[list[str], list[str], list[str]]:
    projection = list(dict.fromkeys(column for metric in metrics for column in SUPPORTED_METRICS[metric]))
    unsupported: list[str] = []
    optional_missing: list[str] = []
    if "pfr" in metrics:
        if "cnt_pfr_opp" in available_columns:
            projection.append("cnt_pfr_opp")
        else:
            unsupported.append("pfr")
            optional_missing.append("cash_hand_player_statistics.cnt_pfr_opp (aggregate expression, no stored column)")
    return list(dict.fromkeys(projection)), unsupported, optional_missing


def extract_live_bundle(
    config: Pt4Config,
    request: LiveExtractRequest,
    output_dir: str | os.PathLike[str],
) -> LiveExtractResult:
    """Extract one bounded cash population and its PT4 rows under one read-only snapshot.

    `output_dir` is required to be a private run directory. The only history and
    identity-bearing outputs are `pt4-histories.csv` and `pt4-reference.csv`;
    callers must not publish these files.
    """
    request.validate()
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True, mode=stat.S_IRWXU)
    os.chmod(root, stat.S_IRWXU)
    if any(root.iterdir()):
        raise FileExistsError("live extraction output directory must be empty")

    metrics = tuple(dict.fromkeys(request.metrics))
    conn = connect_pt4(config)
    try:
        tx_gate, default_gate = _gate(conn)
        # Fail before any row export if the configured request does not fit the real schema.
        summary_cols = _columns(conn, "cash_hand_summary")
        history_cols = _columns(conn, "cash_hand_histories")
        site_cols = _columns(conn, "lookup_sites")
        stat_cols = _columns(conn, "cash_hand_player_statistics")
        player_cols = _columns(conn, "player")
        stat_columns, unsupported_metrics, optional_missing_fields = _metric_projection(metrics, stat_cols)
        reference_columns = (*_BASE_REFERENCE_COLUMNS, *stat_columns)
        required = {
            "cash_hand_summary": set(_HAND_COLUMNS) | {"id_site"},
            "cash_hand_histories": {"id_hand", "history"},
            "lookup_sites": {"id_site", "site_name"},
            "cash_hand_player_statistics": set(reference_columns),
            "player": {"id_player", "player_name"},
        }
        observed = {
            "cash_hand_summary": summary_cols,
            "cash_hand_histories": history_cols,
            "lookup_sites": site_cols,
            "cash_hand_player_statistics": stat_cols,
            "player": player_cols,
        }
        missing = tuple(
            f"{table}.{column}" for table, names in required.items() for column in sorted(names - observed[table])
        )
        if missing:
            raise RuntimeError("PT4 schema does not support requested fields: " + ", ".join(missing))

        request_payload = asdict(request)
        request_fp = _sha256(_canonical_json(request_payload))
        selected, history_data, reference_data, unsupported_rooms = _fetch_population(conn, request, reference_columns)
        history_ids = [int(row[0]) for row in history_data]
        if history_ids != sorted(selected) or len(history_ids) != len(set(history_ids)):
            raise RuntimeError("PT4 history extraction does not match the selected hand population")
        reference_ids = [int(row[0]) for row in reference_data]
        if set(reference_ids) != set(selected) or len(reference_ids) != len(
            set((row[0], row[1]) for row in reference_data)
        ):
            raise RuntimeError("PT4 reference extraction is incomplete or has duplicate player-hand keys")

        history_rows = [
            {"pt4_hand_id": row[0], "site": row[1], "hand_no": row[2], "history": _history_text(row[3])}
            for row in history_data
        ]
        ref_names = ["pt4_hand_id", "pt4_player_id", "position", "player_name", *stat_columns]
        reference_rows = [dict(zip(ref_names, row, strict=True)) for row in reference_data]
        history_path, reference_path, history_bytes, reference_bytes = _write_bundle_files(
            root, history_rows, reference_rows, ref_names
        )
        ids_fp = _sha256(_canonical_json(sorted(selected)))
        schema_doc = {table: sorted(cols) for table, cols in observed.items()}
        schema_fp = _sha256(_canonical_json(schema_doc))
        source_fp = _sha256(_canonical_json({"schema": schema_fp, "hand_ids": ids_fp, "request": request_fp}))
        definition_fp, pt4_version = _installed_pt4_definitions()
        metadata = {
            "schema_version": SCHEMA_VERSION,
            "source_mode": "live_pt4",
            "request": request_payload,
            "selected_hand_count": len(selected),
            "pt4_player_row_count": len(reference_rows),
            "pt4_version": pt4_version,
            "schema_fingerprint": schema_fp,
            "source_fingerprint": source_fp,
            "history_fingerprint": _sha256(history_bytes),
            "reference_fingerprint": _sha256(reference_bytes),
            "definition_fingerprint": definition_fp,
            "transaction_read_only": tx_gate,
            "default_transaction_read_only": default_gate,
            "unsupported_rooms": list(unsupported_rooms),
            "missing_fields": [],
            "optional_missing_fields": optional_missing_fields,
            "unsupported_metrics": unsupported_metrics,
            "history_file": history_path.name,
            "reference_file": reference_path.name,
        }
        manifest_path = root / "live-extraction-manifest.json"
        manifest_path.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
        return LiveExtractResult(
            schema_version=SCHEMA_VERSION,
            source_mode="live_pt4",
            manifest_path=str(manifest_path),
            histories_path=str(history_path),
            reference_rows_path=str(reference_path),
            selected_hand_count=len(selected),
            pt4_player_row_count=len(reference_rows),
            pt4_version=pt4_version,
            schema_fingerprint=schema_fp,
            source_fingerprint=source_fp,
            history_fingerprint=metadata["history_fingerprint"],
            reference_fingerprint=metadata["reference_fingerprint"],
            definition_fingerprint=definition_fp,
            request_fingerprint=request_fp,
            transaction_read_only=tx_gate,
            default_transaction_read_only=default_gate,
            unsupported_rooms=unsupported_rooms,
            missing_fields=(),
            unsupported_metrics=tuple(unsupported_metrics),
        )
    finally:
        conn.close()
