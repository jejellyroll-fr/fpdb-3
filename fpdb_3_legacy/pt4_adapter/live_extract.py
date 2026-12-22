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
    # PFR's exact native opportunity counter is a derived expression. Its
    # physical leaves are resolved separately and cannot be extracted until
    # the PT4 action/limit joins have reviewed bindings.
    "pfr": (),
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
class NativeProjectionPlan:
    """A per-player-hand leaf projection for validated native definitions.

    ``joins`` is intentionally supplied by the caller.  This module has no
    verified PT4 relation keys for ``lookup_actions_p`` or ``cash_limit``;
    production callers must not supply guessed joins.
    """

    sql: str
    physical_inputs: tuple[str, ...]
    output_names: tuple[str, ...]


def evaluate_native_component(component: Any, row: dict[str, Any]) -> int:
    """Evaluate one resolver-approved native counter from projected leaves.

    The native expression text is deliberately ignored. Only the resolver's
    finite evaluator-key enum selects code here.
    """
    key = getattr(component.evaluator_key, "value", component.evaluator_key)
    if key == "boolean_sum":
        return int(bool(_native_leaf_value(row, component.physical_inputs[0])))
    if key == "positive_hand_id_count":
        hand_id = _native_leaf_value(row, component.physical_inputs[0])
        return int(hand_id is not None and hand_id > 0)
    if key == "cash_walk_count":
        players_f = _native_leaf_value(row, "cash_hand_summary.cnt_players_f")
        return int(_native_leaf_value(row, "lookup_actions_p.action") == "" and players_f is not None and players_f < 2)
    if key == "cash_no_action_count":
        players_f = _native_leaf_value(row, "cash_hand_summary.cnt_players_f")
        return int(
            _native_leaf_value(row, "lookup_actions_p.action") == "" and players_f is not None and players_f >= 2
        )
    if key == "tournament_walk_count":
        return int(_native_leaf_value(row, "lookup_actions_p.action") == "")
    if key == "positive_raise_count":
        amount = _native_leaf_value(row, component.physical_inputs[0])
        return int(amount is not None and amount > 0)
    if key == "pfr_opportunity":
        return _evaluate_pfr_opportunity(row)
    raise ValueError("unsupported native component evaluator")


def _native_leaf_value(row: dict[str, Any], name: str) -> Any:
    """Resolve a reviewed qualified leaf in a projected row."""
    if name in row:
        return row[name]
    short_name = name.rsplit(".", 1)[-1]
    matches = [value for leaf, value in row.items() if leaf.rsplit(".", 1)[-1] == short_name]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return None
    raise ValueError(f"ambiguous native leaf: {short_name}")


def _evaluate_pfr_opportunity(row: dict[str, Any]) -> int:
    action = _native_leaf_value(row, "lookup_actions_p.action") or ""
    if len(action) >= 2:
        return 1
    if len(action) != 1:
        return 0
    limit_bb = _native_leaf_value(row, "cash_limit.amt_bb")
    if limit_bb is None:
        limit_bb = _native_leaf_value(row, "tourney_blinds.amt_bb")
    ante = _native_leaf_value(row, "amt_ante")
    amount_before = _native_leaf_value(row, "amt_before")
    blind = _native_leaf_value(row, "amt_blind")
    raise_facing = _native_leaf_value(row, "amt_p_raise_facing")
    if any(value is None for value in (limit_bb, ante, amount_before, blind, raise_facing)):
        return 0
    can_raise = (
        amount_before > limit_bb + ante
        and raise_facing < amount_before - (blind + ante)
        and (
            _native_leaf_value(row, "flg_p_open_opp")
            or (_native_leaf_value(row, "cnt_p_face_limpers") or 0) > 0
            or _native_leaf_value(row, "flg_p_3bet_opp")
            or _native_leaf_value(row, "flg_p_4bet_opp")
        )
    )
    return int(can_raise)


def _native_projection_plan(
    resolved: tuple[Any, ...],
    observed_columns: dict[str, set[str]],
    *,
    joins: tuple[str, ...] | None = None,
    leaf_sql: dict[str, str] | None = None,
) -> NativeProjectionPlan:
    """Plan native leaf inputs at player-hand grain, failing closed on joins.

    ``leaf_sql`` and ``joins`` must come from an explicitly reviewed PT4 schema
    binding.  Native expression strings are never interpolated into SQL; the
    resolver's evaluator keys consume the returned physical leaves separately.
    """
    if not resolved or any(item.status.value != "supported" for item in resolved):
        raise ValueError("native projection requires supported resolved metrics")
    leaves = tuple(sorted({leaf for item in resolved for leaf in item.physical_inputs}))
    if any(leaf.startswith(("tourney_hand_player_statistics.", "tourney_blinds.")) for leaf in leaves):
        raise RuntimeError("tournament native projection requires reviewed tourney table bindings")
    if joins is None or leaf_sql is None:
        raise RuntimeError("native projection requires explicitly reviewed PT4 join bindings")
    _validate_native_leaf_bindings(leaves, leaf_sql, observed_columns)
    _validate_native_joins(leaves, leaf_sql, joins)
    projection = [f'{leaf_sql[leaf]} AS "native_leaf_{index}"' for index, leaf in enumerate(leaves)]
    sql = (
        "SELECT s.id_hand, s.id_player, "
        + ", ".join(projection)
        + " FROM cash_hand_player_statistics s JOIN player p ON p.id_player = s.id_player "
        + "JOIN cash_hand_summary h ON h.id_hand = s.id_hand "
        + " ".join(joins)
        + " WHERE s.id_hand = ANY(%s) ORDER BY s.id_hand, s.id_player"
    )
    return NativeProjectionPlan(sql, leaves, tuple(f"native_leaf_{index}" for index in range(len(leaves))))


def _validate_native_leaf_bindings(
    leaves: tuple[str, ...], leaf_sql: dict[str, str], observed_columns: dict[str, set[str]]
) -> None:
    absent = [leaf for leaf in leaves if leaf not in leaf_sql]
    if absent:
        raise RuntimeError("reviewed PT4 bindings are missing native leaves: " + ", ".join(absent))
    tables = {"s": "cash_hand_player_statistics", "h": "cash_hand_summary", "a": "lookup_actions_p", "cl": "cash_limit"}
    for leaf, expression in leaf_sql.items():
        if leaf not in leaves or not re.fullmatch(r"(?:s|h|a|cl)\.[A-Za-z_][A-Za-z0-9_]*", expression):
            raise ValueError("unsupported native leaf binding")
    missing = [
        leaf
        for leaf in leaves
        if (alias := leaf_sql[leaf].split(".", 1)[0])
        and leaf_sql[leaf].split(".", 1)[1] not in observed_columns.get(tables[alias], set())
    ]
    if missing:
        raise RuntimeError("PT4 schema does not support native leaves: " + ", ".join(missing))


def _validate_native_joins(leaves: tuple[str, ...], leaf_sql: dict[str, str], joins: tuple[str, ...]) -> None:
    joined: set[str] = set()
    pattern = re.compile(
        r"LEFT JOIN (lookup_actions_p a|cash_limit cl) ON "
        r"(a|cl)\.[A-Za-z_][A-Za-z0-9_]* = (s|h)\.[A-Za-z_][A-Za-z0-9_]*"
        r"(?: AND (a|cl)\.[A-Za-z_][A-Za-z0-9_]* = (s|h)\.[A-Za-z_][A-Za-z0-9_]*)?"
    )
    for join in joins:
        match = pattern.fullmatch(join)
        if not match or match[1].split()[-1] != match[2] or (match[4] and match[4] != match[2]):
            raise ValueError("unsupported native join binding")
        joined.add(match[2])
    required = {leaf_sql[leaf].split(".", 1)[0] for leaf in leaves} - {"s", "h"}
    if not required.issubset(joined):
        raise RuntimeError("reviewed PT4 bindings are missing required joins")


def fetch_native_projection_rows(
    conn: Any,
    resolved: tuple[Any, ...],
    observed_columns: dict[str, set[str]],
    hand_ids: tuple[int, ...],
    *,
    joins: tuple[str, ...] | None = None,
    leaf_sql: dict[str, str] | None = None,
) -> tuple[NativeProjectionPlan, list[tuple[Any, ...]]]:
    """Fetch native leaves after an explicit reviewed join contract is supplied."""
    if not hand_ids:
        raise ValueError("native projection requires selected hand ids")
    plan = _native_projection_plan(resolved, observed_columns, joins=joins, leaf_sql=leaf_sql)
    _gate(conn)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '30s'")
            cur.execute(plan.sql, (list(hand_ids),))
            return plan, list(cur.fetchall())


def evaluate_native_projection_row(
    resolved: tuple[Any, ...], plan: NativeProjectionPlan, values: tuple[Any, ...]
) -> dict[str, int]:
    """Turn one projected leaf tuple into resolver-named native counters."""
    if len(values) != len(plan.physical_inputs):
        raise ValueError("native projection row does not match its leaf plan")
    leaves = dict(zip(plan.physical_inputs, values, strict=True))
    components: dict[str, int] = {}
    for metric in resolved:
        for component in metric.components:
            components[component.name] = evaluate_native_component(component, leaves)
    return components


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
    """Select one reproducible, bounded cohort with a single ordered scan."""
    selection_sql = (
        "SELECT h.id_hand, md5(h.id_hand::text || %s) AS sample_key FROM cash_hand_summary h "
        "JOIN cash_hand_histories x ON x.id_hand = h.id_hand "
        "JOIN lookup_sites site ON site.id_site = h.id_site "
        "WHERE site.site_name = ANY(%s) "
        "AND (%s::date IS NULL OR h.date_played >= %s::date) "
        "AND (%s::date IS NULL OR h.date_played < (%s::date + INTERVAL '1 day')) "
        "ORDER BY sample_key, h.id_hand LIMIT %s"
    )
    seed = str(request.seed)
    cur.execute(
        selection_sql,
        (
            seed,
            list(supported_sites),
            request.date_from,
            request.date_from,
            request.date_to,
            request.date_to,
            request.limit,
        ),
    )
    return [int(row[0]) for row in cur.fetchall()]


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


def _metric_projection(
    metrics: tuple[str, ...], available_columns: set[str]
) -> tuple[list[str], list[str], list[str], dict[str, str]]:
    projection: list[str] = []
    unsupported: list[str] = []
    optional_missing: list[str] = []
    native_status: dict[str, str] = {}
    for metric in metrics:
        columns = SUPPORTED_METRICS[metric]
        if metric == "pfr":
            unsupported.append(metric)
            native_status[metric] = "unavailable_unverified_action_and_limit_joins"
            continue
        missing = [column for column in columns if column not in available_columns]
        if missing:
            unsupported.append(metric)
            optional_missing.extend(missing)
        else:
            projection.extend(columns)
            if metric == "vpip":
                native_status[metric] = "event_numerator_only_denominator_unavailable_unverified_action_join"
    return list(dict.fromkeys(projection)), unsupported, list(dict.fromkeys(optional_missing)), native_status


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
        stat_columns, unsupported_metrics, optional_missing_fields, native_metric_status = _metric_projection(
            metrics, stat_cols
        )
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
            "native_metric_status": native_metric_status,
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
