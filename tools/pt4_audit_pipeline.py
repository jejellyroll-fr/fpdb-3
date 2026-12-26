"""Safe orchestration for reproducible PT4 ↔ FPDB differential audits.

Live PT4 extraction is deliberately not implemented by this CLI.  The offline
``run`` command consumes an explicitly labelled, pre-existing sanitized PT4
snapshot, an FPDB row snapshot, and an approved HMAC-to-anonymous-key bridge.
It then calls the PR #1479 comparator rather than implementing a second one.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import dataclasses
import getpass
import hashlib
import importlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess  # nosec B404
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:  # package import when called from tests or an installed project
    from tools.pt4_differential_audit import main as compare_main
except ModuleNotFoundError:  # direct ``python tools/pt4_audit_pipeline.py`` execution
    from pt4_differential_audit import main as compare_main


class AuditPipelineError(ValueError):
    """Safe user-facing pipeline error with no embedded input values."""


class PipelineExitError(AuditPipelineError):
    """Safe pipeline failure with a stable documented CLI status code."""

    def __init__(self, message: str, exit_code: int):
        super().__init__(message)
        self.exit_code = exit_code


DEFAULT_DOCTOR_MODULES = (
    "psycopg",
    "PySide6",
    "fpdb_3_legacy",
    "fpdb_3_legacy.pt4_adapter.connection",
    "fpdb_3_legacy.pt4_adapter.live_extract",
    "tools.pt4_differential_audit",
    "tools.pt4_fresh_export",
    "tools.pt4_live_pipeline",
)

_JOIN_REQUIRED_COLUMNS: dict[str, dict[str, str]] = {
    "cash_hand_player_statistics": {
        "id_hand": "integer",
        "id_player": "integer",
        "id_limit": "smallint",
        "id_action_p": "integer",
    },
    "cash_hand_summary": {
        "id_hand": "integer",
        "id_limit": "smallint",
        "id_site": "smallint",
        "cnt_players_f": "smallint",
    },
    "cash_limit": {"id_limit": "smallint", "amt_bb": "numeric"},
    "lookup_actions": {"id_action": "integer", "action": "text"},
    "lookup_sites": {"id_site": "integer"},
    "player": {"id_player": "integer"},
    "tourney_hand_player_statistics": {
        "id_hand": "integer",
        "id_player": "integer",
        "id_tourney": "integer",
        "id_blinds": "smallint",
        "id_action_p": "integer",
    },
    "tourney_hand_summary": {
        "id_hand": "integer",
        "id_site": "smallint",
        "id_tourney": "integer",
        "id_blinds": "smallint",
    },
    "tourney_blinds": {"id_blinds": "smallint", "amt_bb": "numeric"},
    "tourney_summary": {"id_tourney": "integer"},
}

LIVE_JOIN_EXIT_CODES = {
    0: "JOINS_VERIFIED",
    1: "PARTIALLY_COMPARABLE",
    2: "INVALID_REQUEST",
    3: "MANIFEST_REPOSITORY_OR_SCHEMA_INCOMPATIBLE",
    4: "READ_ONLY_GATE_FAILED",
    5: "INTERACTIVE_AUTHENTICATION_REQUIRED",
    6: "CONNECTION_OR_QUERY_FAILED",
}


def _read_v10_manifest(path: Path) -> tuple[dict[str, Any], str]:
    """Validate the existing catalog-only manifest without echoing its path or contents."""
    path = path.expanduser()
    if not path.is_file() or path.is_symlink():
        raise PipelineExitError("verified Wave 16 v10 catalog manifest is unavailable", 3)
    try:
        info = path.stat()
        parent_info = path.parent.stat()
        if stat.S_IMODE(info.st_mode) != 0o600 or stat.S_IMODE(parent_info.st_mode) != 0o700:
            raise PipelineExitError("catalog manifest permissions are not private", 3)
        raw = path.read_bytes()
        manifest = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PipelineExitError("verified Wave 16 catalog manifest is invalid", 3) from exc
    if not isinstance(manifest, dict):
        raise PipelineExitError("verified Wave 16 catalog manifest is invalid", 3)
    gate = manifest.get("read_only_gate")
    gate_ok = isinstance(gate, dict) and all(
        str(gate.get(name, "")).lower() in {"on", "true", "1"}
        for name in ("transaction_read_only", "default_transaction_read_only")
    )
    if (
        manifest.get("schema_version") != 1
        or manifest.get("catalog_query_version") != 4
        or manifest.get("catalog_inventory_complete") is not True
        or manifest.get("catalog_inventory_status") != "complete"
        or gate_ok is not True
    ):
        raise PipelineExitError("Wave 16 v10 catalog manifest is incompatible or incomplete", 3)
    return manifest, hashlib.sha256(raw).hexdigest()


def _resolve_v10_manifest(path: Path, expected_sha256: str) -> Path:
    """Resolve the local v10 manifest without echoing any private path."""
    if str(path) != "AUTO_V10":
        return path
    audit_root = Path.home() / "Documents" / "fpdb-audits"
    matches = []
    for candidate in audit_root.glob("schema-run-v10-*/pt4-schema-manifest.json"):
        if candidate.is_symlink() or not candidate.is_file():
            continue
        try:
            data = candidate.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() == expected_sha256:
            matches.append(candidate)
    if not matches:
        raise PipelineExitError("verified Wave 16 v10 catalog manifest was not found", 3)
    return max(matches, key=lambda item: item.stat().st_mtime_ns)


def _expected_catalog_pairs() -> set[tuple[str, str]]:
    return {(table, column) for table, columns in _JOIN_REQUIRED_COLUMNS.items() for column in columns}


def _verify_manifest_columns(manifest: dict[str, Any]) -> None:
    observed = {
        (row.get("table"), row.get("name"))
        for row in manifest.get("columns", [])
        if isinstance(row, dict) and row.get("schema") == "public"
    }
    missing = _expected_catalog_pairs() - observed
    if missing:
        raise PipelineExitError("Wave 16 catalog manifest lacks a required reviewed join column", 3)
    for table, columns in _JOIN_REQUIRED_COLUMNS.items():
        for column, expected_type in columns.items():
            row = next(
                (
                    item
                    for item in manifest["columns"]
                    if isinstance(item, dict)
                    and item.get("schema") == "public"
                    and item.get("table") == table
                    and item.get("name") == column
                ),
                None,
            )
            if row is None or row.get("data_type") != expected_type:
                raise PipelineExitError("Wave 16 catalog manifest has an incompatible reviewed join type", 3)


def _verify_live_schema_manifest(connection: Any, manifest: dict[str, Any]) -> str:
    """Require exact compatibility with the same v4 catalog implementation used by v10."""
    from tools.pt4_schema_discovery import discover_schema

    current = discover_schema(
        connection,
        tuple(manifest.get("requested_metrics", ("vpip", "pfr", "3bet"))),
        transaction_open=True,
    )
    if current.get("catalog_query_version") != 4 or current.get("catalog_inventory_complete") is not True:
        raise PipelineExitError("current PT4 catalog is incomplete for the verified join contract", 3)
    if current.get("schema_fingerprint") != manifest.get("schema_fingerprint"):
        raise PipelineExitError("current PT4 catalog fingerprint differs from the verified v10 manifest", 3)
    if current.get("pt4_application_version") != manifest.get("pt4_application_version"):
        raise PipelineExitError("current PT4 application version differs from the verified v10 manifest", 3)
    if current.get("pt4_definition_fingerprint") != manifest.get("pt4_definition_fingerprint"):
        raise PipelineExitError("current PT4 definition resource differs from the verified v10 manifest", 3)
    return str(current["schema_fingerprint"])


def _reviewed_join_contracts() -> tuple[Any, ...]:
    """Return the finite single-edge contracts used by the v10 native definitions."""
    from tools.pt4_join_validation import JoinContract

    specs = (
        (
            "cash_stats_to_cash_summary",
            "cash_hand_player_statistics",
            ("id_player", "id_hand"),
            ("id_hand", "id_limit"),
            "cash_hand_summary",
            ("id_hand", "id_limit"),
            "id_hand",
            False,
        ),
        (
            "cash_stats_to_action_p",
            "cash_hand_player_statistics",
            ("id_player", "id_hand"),
            ("id_action_p",),
            "lookup_actions",
            ("id_action",),
            "id_action",
            True,
        ),
        (
            "cash_stats_to_player",
            "cash_hand_player_statistics",
            ("id_player", "id_hand"),
            ("id_player",),
            "player",
            ("id_player",),
            "id_player",
            False,
        ),
        (
            "cash_summary_to_site",
            "cash_hand_summary",
            ("id_hand", "id_limit"),
            ("id_site",),
            "lookup_sites",
            ("id_site",),
            "id_site",
            False,
        ),
        (
            "cash_stats_to_limit",
            "cash_hand_player_statistics",
            ("id_player", "id_hand"),
            ("id_limit",),
            "cash_limit",
            ("id_limit",),
            "id_limit",
            False,
        ),
        (
            "tourney_stats_to_hand_summary",
            "tourney_hand_player_statistics",
            ("id_player", "id_hand"),
            ("id_hand",),
            "tourney_hand_summary",
            ("id_hand",),
            "id_hand",
            False,
        ),
        (
            "tourney_stats_to_action_p",
            "tourney_hand_player_statistics",
            ("id_player", "id_hand"),
            ("id_action_p",),
            "lookup_actions",
            ("id_action",),
            "id_action",
            True,
        ),
        (
            "tournament_stats_to_player",
            "tourney_hand_player_statistics",
            ("id_player", "id_hand"),
            ("id_player",),
            "player",
            ("id_player",),
            "id_player",
            False,
        ),
        (
            "tournament_summary_to_site",
            "tourney_hand_summary",
            ("id_hand",),
            ("id_site",),
            "lookup_sites",
            ("id_site",),
            "id_site",
            False,
        ),
        (
            "tournament_summary_to_blinds",
            "tourney_hand_summary",
            ("id_hand",),
            ("id_blinds",),
            "tourney_blinds",
            ("id_blinds",),
            "id_blinds",
            False,
        ),
        (
            "tournament_summary_to_tourney",
            "tourney_hand_summary",
            ("id_hand",),
            ("id_tourney",),
            "tourney_summary",
            ("id_tourney",),
            "id_tourney",
            False,
        ),
    )
    return tuple(
        JoinContract(
            name=name,
            source_table=source,
            source_identity_columns=identity,
            source_join_columns=source_keys,
            target_table=target,
            target_join_columns=target_keys,
            target_identity_column=target_identity,
            allow_null_source_key=allow_null,
        )
        for name, source, identity, source_keys, target, target_keys, target_identity, allow_null in specs
    )


def _git_executable() -> str:
    executable = shutil.which("git")
    if executable is None:
        raise OSError("git executable unavailable")
    return executable


def _current_commit(project_root: Path) -> str:
    try:
        # The executable is resolved from the fixed name git and arguments are fixed.
        completed = subprocess.run(  # nosec B603  # nosemgrep
            [_git_executable(), "-C", str(project_root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PipelineExitError("candidate repository revision cannot be verified", 3) from exc
    if completed.returncode != 0:
        raise PipelineExitError("candidate repository revision cannot be verified", 3)
    return completed.stdout.strip()


def _working_tree_clean(project_root: Path) -> bool:
    try:
        # No shell is used and the repository path is passed as one argument.
        completed = subprocess.run(  # nosec B603  # nosemgrep
            [_git_executable(), "-C", str(project_root), "status", "--porcelain"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0 and not completed.stdout.strip()


def _run_join_probes(connection: Any, sample_limit: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from tools.pt4_join_validation import (
        execute_cumulative_probe,
        execute_join_probe,
        reviewed_candidate_composition,
        validate_cumulative_counts,
        validate_join_counts,
    )

    individual = [
        validate_join_counts(contract, execute_join_probe(connection, contract, sample_limit=sample_limit)).to_dict()
        for contract in _reviewed_join_contracts()
    ]
    cumulative = []
    for name in ("cash_vpip", "cash_pfr", "tournament_vpip", "tournament_pfr"):
        base_table, identity_columns, steps = reviewed_candidate_composition(name)
        counts = execute_cumulative_probe(connection, base_table, identity_columns, steps, sample_limit=sample_limit)
        cumulative.append(validate_cumulative_counts(name, counts).to_dict())
    return individual, cumulative


def _join_phase_status(individual: list[dict[str, Any]], cumulative: list[dict[str, Any]]) -> str:
    verified = all(row["status"] == "VERIFIED_EMPIRICAL" for row in (*individual, *cumulative))
    return "JOINS_VERIFIED" if verified else "PARTIALLY_COMPARABLE"


def _join_summary(
    status: str, individual: list[dict[str, Any]], cumulative: list[dict[str, Any]], metrics: Sequence[str]
) -> dict[str, Any]:
    return {
        "phase": status,
        "overall_status": "PARTIALLY_COMPARABLE",
        "next_phase": "NATIVE_PROJECTION_PARTIAL" if status == "JOINS_VERIFIED" else "BLOCKED",
        "scope": "bounded_deterministic_source_prefix_samples_only",
        "cohort_binding": "UNBOUND_PREFIX_SAMPLE",
        "projection_gate": "CLOSED",
        "projection_gate_reason": "no exact hand-identity cohort fingerprint was bound to this prefix sample",
        "exit_code": 0 if status == "JOINS_VERIFIED" else 1,
        "catalog_query_version": 4,
        "read_only_verified": True,
        "individual_join_count": len(individual),
        "individual_join_verified_count": sum(row["status"] == "VERIFIED_EMPIRICAL" for row in individual),
        "cumulative_join_count": len(cumulative),
        "cumulative_join_verified_count": sum(row["status"] == "VERIFIED_EMPIRICAL" for row in cumulative),
        "unexpected_duplicate_destination_keys": sum(
            row["counts"]["duplicate_destination_key_count"] for row in individual
        ),
        "unmatched_nonnull_source_rows": sum(row["counts"]["unmatched_nonnull_source_rows"] for row in individual),
        "row_multiplication_count": sum(row["counts"]["multiplied_source_rows"] for row in individual)
        + sum(row["counts"]["multiplied_source_rows"] for row in cumulative),
        "native_projection_verified": False,
        "statistical_extraction_executed": False,
        "top20_comparison_executed": False,
        "requested_metrics": list(metrics),
    }


def _write_join_results(output_dir: Path, private_manifest: dict[str, Any], summary: dict[str, Any]) -> None:
    files = {
        "join-validation-manifest.json": private_manifest,
        "join-validation-summary.json": summary,
    }
    for filename, content in files.items():
        path = output_dir / filename
        path.write_text(json.dumps(content, sort_keys=True, indent=2), encoding="utf-8")
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _write_join_failure(output_dir: Path, stage: str, error: BaseException, exit_code: int) -> None:
    """Write a private, allowlisted failure summary without exception text."""
    safe_stages = {
        "CONNECT": "connection_failed",
        "BEGIN_SNAPSHOT": "snapshot_gate_failed",
        "SCHEMA_PREFLIGHT": "schema_preflight_failed",
        "JOIN_PROBES": "join_probe_failed",
        "FINALIZE": "finalize_failed",
    }
    category = safe_stages.get(stage, "guarded_join_failed")
    sqlstate = None
    current: BaseException | None = error
    for _ in range(3):
        raw_state = getattr(current, "sqlstate", None) if current is not None else None
        if isinstance(raw_state, str) and re.fullmatch(r"[0-9A-Z]{5}", raw_state):
            sqlstate = raw_state
            if raw_state == "57014":
                category = "query_timeout_or_cancelled"
            elif raw_state.startswith("28"):
                category = "authentication_failed"
            elif raw_state.startswith("42"):
                category = "sql_definition_or_permission_error"
            else:
                category = "database_error"
            break
        current = current.__cause__ if current is not None else None
    path = output_dir / "join-validation-failure.json"
    payload = {
        "status": "JOIN_VALIDATION_FAILED",
        "failure_stage": stage,
        "failure_category": category,
        "exit_code": int(exit_code),
        "sqlstate": sqlstate,
        "read_only_protection_requested": True,
        "query_details_emitted": False,
        "paths_or_identities_emitted": False,
    }
    # Failure reporting must not replace the original safe exit status.
    with contextlib.suppress(OSError):
        path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _pt4_config_for_masked_password() -> Any:
    from fpdb_3_legacy.pt4_adapter.connection import Pt4Config

    password = getpass.getpass("PokerTracker 4 PostgreSQL password: ")
    if not password:
        raise PipelineExitError("no PT4 password was supplied", 5)
    config = Pt4Config(
        host=os.environ.get("PT4_HOST", "localhost"),
        port=int(os.environ.get("PT4_PORT", "5432")),
        user=os.environ.get("PT4_USER", "postgres"),
        password=password,
        database=os.environ.get("PT4_DATABASE", "PT4 DB"),
    )
    del password
    return config


def _connect_join_read_only(config: Any) -> Any:
    from fpdb_3_legacy.pt4_adapter.connection import connect_pt4

    try:
        return connect_pt4(config, connect_timeout=10, statement_timeout="15s")
    except RuntimeError as exc:
        raise PipelineExitError("read-only PostgreSQL connection gate failed", 4) from exc
    except Exception as exc:
        raise PipelineExitError("PT4 connection failed; credential and server details omitted", 6) from exc


def verify_joins_live(
    manifest_path: Path,
    output_dir: Path,
    *,
    sample_limit: int = 25_000,
    requested_metrics: Sequence[str] = ("vpip", "pfr", "3bet", "fold_to_3bet", "4bet_plus"),
    expected_manifest_sha256: str,
    catalog_candidate_commit: str,
    expected_commit: str,
) -> dict[str, Any]:
    """Run only the bounded read-only join phase; never extract native stats or histories."""
    current_commit, manifest, manifest_sha256, metrics = _preflight_join_run(
        manifest_path,
        output_dir,
        sample_limit,
        requested_metrics,
        expected_manifest_sha256,
        catalog_candidate_commit,
        expected_commit,
    )
    output_dir = output_dir.expanduser()
    if not sys.stdin.isatty():
        raise PipelineExitError("interactive TTY required for secure masked PT4 authentication", 5)
    config = _pt4_config_for_masked_password()
    try:
        output_dir.mkdir(parents=True, mode=stat.S_IRWXU, exist_ok=False)
        os.chmod(output_dir, stat.S_IRWXU)
    except OSError as exc:
        raise PipelineExitError("private output directory could not be created", 3) from exc

    conn = None
    stage = "CONNECT"
    try:
        conn = _connect_join_read_only(config)
        stage = "BEGIN_SNAPSHOT"
        transaction_gate, default_gate, isolation_level = _begin_read_only_snapshot(conn)
        stage = "SCHEMA_PREFLIGHT"
        live_fingerprint = _verify_live_schema_manifest(conn, manifest)
        stage = "JOIN_PROBES"
        individual, cumulative = _run_join_probes(conn, sample_limit)
        stage = "FINALIZE"
        status = _join_phase_status(individual, cumulative)
        summary = _join_summary(status, individual, cumulative, metrics)
        private_manifest = _private_join_manifest(
            status,
            current_commit,
            catalog_candidate_commit,
            manifest_sha256,
            live_fingerprint,
            sample_limit,
            metrics,
            transaction_gate,
            default_gate,
            isolation_level,
            individual,
            cumulative,
        )
        _write_join_results(output_dir, private_manifest, summary)
        return summary
    except PipelineExitError as exc:
        _write_join_failure(output_dir, stage, exc, exc.exit_code)
        raise
    except Exception as exc:
        _write_join_failure(output_dir, stage, exc, 6)
        raise PipelineExitError(
            f"guarded join verification failed at {stage}; no identities or query details emitted", 6
        ) from exc
    finally:
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.rollback()
            with contextlib.suppress(Exception):
                conn.close()


def _preflight_join_run(
    manifest_path: Path,
    output_dir: Path,
    sample_limit: int,
    requested_metrics: Sequence[str],
    expected_manifest_sha256: str,
    catalog_candidate_commit: str,
    expected_commit: str,
) -> tuple[str, dict[str, Any], str, tuple[str, ...]]:
    """Validate candidate, manifest and request before prompting or connecting."""
    if sample_limit < 1 or sample_limit > 100_000:
        raise PipelineExitError("sample limit must be between 1 and 100000", 2)
    metrics = tuple(dict.fromkeys(requested_metrics))
    if not metrics or set(metrics) - {"vpip", "pfr", "3bet", "fold_to_3bet", "4bet_plus"}:
        raise PipelineExitError("unsupported or empty metric request", 2)
    current_commit = _current_commit(Path(__file__).resolve().parents[1])
    if current_commit != expected_commit or not _working_tree_clean(Path(__file__).resolve().parents[1]):
        raise PipelineExitError("candidate repository revision differs from the pinned revision", 3)
    manifest_path = _resolve_v10_manifest(manifest_path, expected_manifest_sha256)
    manifest, manifest_sha256 = _read_v10_manifest(manifest_path)
    if manifest_sha256 != expected_manifest_sha256:
        raise PipelineExitError("Wave 16 v10 manifest fingerprint differs from the verified source", 3)
    if catalog_candidate_commit != "a517a81d7d7277a588ff5c85cf93be2f527a5168":
        raise PipelineExitError("Wave 16 v10 catalog producer is not the verified candidate", 3)
    _verify_manifest_columns(manifest)
    if output_dir.expanduser().exists() or output_dir.expanduser().is_symlink():
        raise PipelineExitError("private output directory must be new and unused", 3)
    return current_commit, manifest, manifest_sha256, metrics


def _begin_read_only_snapshot(connection: Any) -> tuple[str, str, str]:
    with connection.cursor() as cursor:
        cursor.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cursor.execute("SHOW transaction_read_only")
        transaction_gate = str(cursor.fetchone()[0]).lower()
        cursor.execute("SHOW default_transaction_read_only")
        default_gate = str(cursor.fetchone()[0]).lower()
        cursor.execute("SHOW transaction_isolation")
        isolation_level = str(cursor.fetchone()[0]).lower()
    if transaction_gate != "on" or default_gate != "on" or isolation_level != "repeatable read":
        raise PipelineExitError("read-only repeatable-read PostgreSQL gates failed", 4)
    return transaction_gate, default_gate, isolation_level


def _private_join_manifest(
    status: str,
    current_commit: str,
    catalog_candidate_commit: str,
    manifest_sha256: str,
    live_fingerprint: str,
    sample_limit: int,
    metrics: Sequence[str],
    transaction_gate: str,
    default_gate: str,
    isolation_level: str,
    individual: list[dict[str, Any]],
    cumulative: list[dict[str, Any]],
) -> dict[str, Any]:
    from tools.pt4_join_validation import reviewed_candidate_composition

    contract_doc = {
        "individual": [dataclasses.asdict(item) for item in _reviewed_join_contracts()],
        "cumulative": {
            name: {
                "base_table": base_table,
                "identity_columns": identity_columns,
                "steps": [dataclasses.asdict(step) for step in steps],
            }
            for name in ("cash_vpip", "cash_pfr", "tournament_vpip", "tournament_pfr")
            for base_table, identity_columns, steps in (reviewed_candidate_composition(name),)
        },
    }
    contract_fingerprint = hashlib.sha256(
        json.dumps(contract_doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    probe_plan_fingerprint = hashlib.sha256(
        f"{contract_fingerprint}\n{sample_limit}\npublic\nrepeatable-read-read-only".encode()
    ).hexdigest()
    return {
        "schema_version": 1,
        "phase": status,
        "candidate_commit": current_commit,
        "catalog_query_version": 4,
        "catalog_source_commit": catalog_candidate_commit,
        "catalog_manifest_sha256": manifest_sha256,
        "live_catalog_fingerprint": live_fingerprint,
        "contract_version": "1.0.0",
        "contract_fingerprint": contract_fingerprint,
        "probe_plan_fingerprint": probe_plan_fingerprint,
        "scope": "bounded_deterministic_source_prefix_samples_only",
        "cohort_fingerprint": None,
        "cohort_binding_status": "UNBOUND_PREFIX_SAMPLE",
        "projection_gate": "CLOSED",
        "sample_limit_per_probe": sample_limit,
        "requested_metrics": list(metrics),
        "transaction_read_only": transaction_gate,
        "default_transaction_read_only": default_gate,
        "transaction_isolation": isolation_level,
        "individual_joins": individual,
        "cumulative_joins": cumulative,
        "native_projection_status": "NOT_RUN",
        "top20_status": "NOT_RUN",
    }


def doctor(modules: Sequence[str] = DEFAULT_DOCTOR_MODULES) -> dict[str, Any]:
    """Probe live CLI imports without emitting tracebacks or filesystem paths."""
    results = []
    for module_name in modules:
        try:
            importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            missing = exc.name or "unknown"
            safe_missing = (
                missing if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", missing) else "unknown"
            )
            own_component = module_name == safe_missing or module_name.startswith(f"{safe_missing}.")
            status = "TRANSITIVE_DEPENDENCY_MISSING"
            remediation = "Run `uv sync --locked` for declared dependencies, then rerun `doctor`."
            if safe_missing == "tools" and own_component:
                status = "SCRIPT_MODULE_PATH_ERROR"
                remediation = (
                    "Run from the FPDB-3 checkout root using `uv run python -m tools.pt4_audit_pipeline doctor`."
                )
            elif safe_missing == "fpdb_3_legacy" and own_component:
                status = "UNPUBLISHED_MODULE"
                remediation = "Verify the FPDB-3 source package is present in this checkout."
            elif own_component:
                status = "MISSING_DECLARED_DEPENDENCY"
            results.append(
                {
                    "module": module_name,
                    "status": status,
                    "missing_module": safe_missing,
                    "remediation": remediation,
                }
            )
        except Exception as exc:
            results.append(
                {
                    "module": module_name,
                    "status": "IMPORT_FAILED",
                    "error_type": type(exc).__name__,
                    "remediation": "Inspect this module in the isolated project environment; traceback omitted.",
                }
            )
        else:
            results.append({"module": module_name, "status": "AVAILABLE"})
    return {
        "status": "ready" if all(row["status"] == "AVAILABLE" for row in results) else "blocked",
        "modules": results,
    }


def plan_live_metrics(requested: Sequence[str], unsupported: Sequence[str]) -> tuple[list[str], list[str], list[str]]:
    """Return adapter metrics, comparator metrics and explicitly uncompared names."""
    aliases = {"three_bet": "3bet", "3bet": "3bet", "4bet": "4bet_plus", "four_bet": "4bet_plus"}
    adapter_metrics = [aliases.get(name, name) for name in requested]
    unavailable = set(unsupported)
    comparator_supported = {"vpip", "pfr", "three_bet"}
    comparator_metrics = [
        "three_bet" if name == "3bet" else name
        for name in adapter_metrics
        if name not in unavailable and ("three_bet" if name == "3bet" else name) in comparator_supported
    ]
    compared_request_names = {"3bet" if name == "three_bet" else name for name in comparator_metrics}
    uncompared = sorted(set(adapter_metrics) - compared_request_names - unavailable)
    return adapter_metrics, list(dict.fromkeys(comparator_metrics)), uncompared


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _history_files(source: Path, suffixes: set[str]) -> list[Path]:
    root = source.resolve()
    return sorted(
        path
        for path in source.rglob("*")
        if not path.is_symlink()
        and path.is_file()
        and path.suffix.casefold() in suffixes
        and path.resolve().is_relative_to(root)
    )


def _require_columns(rows: list[dict[str, str]], columns: set[str], label: str) -> None:
    found = set(rows[0]) if rows else set()
    missing = columns - found
    if missing:
        raise AuditPipelineError(f"{label} is missing required columns: {', '.join(sorted(missing))}")


def _reject_output_aliases(inputs: Sequence[Path], outputs: Sequence[Path], message: str) -> None:
    input_paths = {path.expanduser().resolve() for path in inputs}
    output_paths = {path.expanduser().resolve() for path in outputs}
    if input_paths & output_paths:
        raise AuditPipelineError(message)


def assess_import_accounting(
    return_counts: Sequence[int], persisted_hands: int, imported_summaries: int = 0
) -> dict[str, bool]:
    """Keep importer return counters separate from persisted table evidence."""
    if len(return_counts) < 5:
        raise AuditPipelineError("import return counters are incomplete")
    normalized = [int(value) for value in return_counts[:5]]
    return {"return_vs_persisted_mismatch": normalized[0] - imported_summaries != int(persisted_hands)}


def discover(source: Path, output: Path, suffixes: Sequence[str]) -> dict[str, Any]:
    """Write a content-addressed, path-free source manifest."""
    if not source.is_dir():
        raise AuditPipelineError("source directory does not exist")
    allowed = {suffix.casefold() if suffix.startswith(".") else f".{suffix.casefold()}" for suffix in suffixes}
    paths = _history_files(source, allowed)
    _reject_output_aliases(paths, [output], "manifest output must be separate from source files")
    entries = []
    for index, path in enumerate(paths, 1):
        entries.append(
            {
                "source_id": f"S{index:06d}",
                "sha256": _sha256(path),
                "bytes": path.stat().st_size,
                "suffix": path.suffix.casefold(),
            }
        )
    manifest = {
        "schema_version": 1,
        "manifest_kind": "content-addressed-source-inventory",
        "source_paths_emitted": False,
        "file_count": len(entries),
        "files": entries,
    }
    _write_json(output, manifest)
    return manifest


def source_inventory_digest(source: Path) -> tuple[int, str]:
    """Return a stable aggregate digest without publishing per-file hashes."""
    if not source.is_dir():
        raise AuditPipelineError("source directory does not exist")
    suffixes = {".txt", ".hh", ".history", ".phh"}
    paths = _history_files(source, suffixes)
    root = hashlib.sha256()
    for path in paths:
        suffix = path.suffix.casefold().encode("utf-8")
        size = path.stat().st_size
        root.update(len(suffix).to_bytes(4, "big"))
        root.update(suffix)
        root.update(size.to_bytes(8, "big"))
        root.update(bytes.fromhex(_sha256(path)))
    return len(paths), root.hexdigest()


def definitions(input_csv: Path, output_csv: Path) -> dict[str, Any]:
    """Copy a sanitized, versioned definitions catalogue and record its hash."""
    sidecar = output_csv.with_suffix(output_csv.suffix + ".provenance.json")
    _reject_output_aliases([input_csv], [output_csv, sidecar], "definitions output must be separate from its input")
    rows = _read_csv(input_csv)
    _require_columns(
        rows, {"category", "label", "native_value_expression", "referenced_pt4_columns"}, "definitions CSV"
    )
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(input_csv, output_csv)
    result = {
        "status": "sanitized-definition-snapshot-copied",
        "input_sha256": _sha256(input_csv),
        "definition_count": len(rows),
        "live_definition_read": False,
    }
    _write_json(sidecar, result)
    return result


def extract_snapshot(snapshot: Path, output_csv: Path) -> dict[str, Any]:
    """Validate and copy an existing sanitized snapshot; never connect to PT4."""
    _reject_output_aliases(
        [snapshot],
        [output_csv, output_csv.with_suffix(output_csv.suffix + ".provenance.json")],
        "extract output must be separate from its input snapshot",
    )
    rows = _read_csv(snapshot)
    if not rows:
        raise AuditPipelineError("snapshot must contain a header and at least one row")
    key_sets = ({"hand_anon", "player_anon"}, {"cohort_key_hmac"})
    if not any(keys <= set(rows[0]) for keys in key_sets):
        raise AuditPipelineError("snapshot needs anonymous hand/player keys or a cohort_key_hmac")
    identity = "anonymous-keys" if {"hand_anon", "player_anon"} <= set(rows[0]) else "cohort-hmac"
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(snapshot, output_csv)
    result = {
        "status": "preexisting-sanitized-snapshot",
        "live_pt4_query": False,
        "identity_format": identity,
        "row_count": len(rows),
        "snapshot_sha256": _sha256(snapshot),
    }
    _write_json(output_csv.with_suffix(output_csv.suffix + ".provenance.json"), result)
    return result


def _bridge_rows(path: Path) -> dict[str, tuple[str, str]]:
    rows = _read_csv(path)
    _require_columns(rows, {"cohort_key_hmac", "hand_anon", "player_anon"}, "identity bridge")
    bridge: dict[str, tuple[str, str]] = {}
    anon_keys: set[tuple[str, str]] = set()
    for row in rows:
        hmac_key = row["cohort_key_hmac"].strip()
        pair = (row["hand_anon"].strip(), row["player_anon"].strip())
        if not hmac_key or not pair[0] or not pair[1]:
            raise AuditPipelineError("identity bridge contains an empty key")
        if hmac_key in bridge or pair in anon_keys:
            raise AuditPipelineError("identity bridge is not one-to-one")
        bridge[hmac_key] = pair
        anon_keys.add(pair)
    return bridge


def _reconcile_pt4_rows(
    rows: list[dict[str, str]], bridge: dict[str, tuple[str, str]]
) -> tuple[list[dict[str, str]], int]:
    seen: set[str] = set()
    normalized = []
    unmatched = 0
    for row in rows:
        hmac_key = row["cohort_key_hmac"].strip()
        if not hmac_key or hmac_key in seen:
            raise AuditPipelineError("PT4 snapshot has a missing or duplicate cohort key")
        seen.add(hmac_key)
        pair = bridge.get(hmac_key)
        if pair is None:
            unmatched += 1
            continue
        payload = {
            key: value for key, value in row.items() if key not in {"cohort_key_hmac", "hand_anon", "player_anon"}
        }
        normalized.append({"hand_anon": pair[0], "player_anon": pair[1], **payload})
    return normalized, unmatched


def _reconcile_fpdb_rows(
    rows: list[dict[str, str]], bridge: dict[str, tuple[str, str]], has_hmac: bool
) -> tuple[list[dict[str, str]], int]:
    seen: set[tuple[str, str]] = set()
    normalized = []
    unmatched = 0
    for row in rows:
        if has_hmac:
            pair = bridge.get(row["cohort_key_hmac"].strip())
            if pair is None:
                unmatched += 1
                continue
        else:
            pair = (row["hand_anon"].strip(), row["player_anon"].strip())
        if not pair[0] or not pair[1] or pair in seen:
            raise AuditPipelineError("FPDB snapshot has a missing or duplicate anonymous key")
        seen.add(pair)
        payload = {
            key: value for key, value in row.items() if key not in {"cohort_key_hmac", "hand_anon", "player_anon"}
        }
        for alias, field in (("fpdb_3BDone", "street0_3BDone"), ("fpdb_3BChance", "street0_3BChance")):
            if field not in payload and alias in payload:
                payload[field] = payload[alias]
        normalized.append({"hand_anon": pair[0], "player_anon": pair[1], **payload})
    return normalized, unmatched


def _write_reconciled(output_dir: Path, pt4_rows: list[dict[str, str]], fpdb_rows: list[dict[str, str]]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for filename, rows in (("pt4-reconciled.csv", pt4_rows), ("fpdb-reconciled.csv", fpdb_rows)):
        fieldnames = list(rows[0]) if rows else ["hand_anon", "player_anon"]
        with (output_dir / filename).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)


def reconcile(
    pt4_snapshot: Path,
    fpdb_snapshot: Path,
    bridge_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """Join an HMAC-keyed PT4 snapshot through an approved anonymous bridge."""
    inputs = {path.expanduser().resolve() for path in (pt4_snapshot, fpdb_snapshot, bridge_path)}
    generated = {
        (output_dir / "pt4-reconciled.csv").resolve(),
        (output_dir / "fpdb-reconciled.csv").resolve(),
        (output_dir / "reconcile-summary.json").resolve(),
    }
    if inputs & generated:
        raise AuditPipelineError("reconcile output must be separate from input snapshots and bridge")
    pt4_rows, fpdb_rows = _read_csv(pt4_snapshot), _read_csv(fpdb_snapshot)
    _require_columns(pt4_rows, {"cohort_key_hmac"}, "PT4 snapshot")
    if not fpdb_rows:
        raise AuditPipelineError("FPDB snapshot must contain rows")
    has_hmac = "cohort_key_hmac" in fpdb_rows[0]
    _require_columns(fpdb_rows, {"cohort_key_hmac"} if has_hmac else {"hand_anon", "player_anon"}, "FPDB snapshot")
    bridge = _bridge_rows(bridge_path)
    normalized_pt4, unmatched_pt4 = _reconcile_pt4_rows(pt4_rows, bridge)
    normalized_fpdb, unmatched_fpdb = _reconcile_fpdb_rows(fpdb_rows, bridge, has_hmac)
    _write_reconciled(output_dir, normalized_pt4, normalized_fpdb)
    result = {
        "status": "reconciled-through-approved-bridge",
        "pt4_rows": len(pt4_rows),
        "fpdb_rows": len(fpdb_rows),
        "pt4_rows_with_bridge": len(normalized_pt4),
        "fpdb_rows_with_bridge": len(normalized_fpdb),
        "pt4_rows_without_bridge": unmatched_pt4,
        "fpdb_rows_without_bridge": unmatched_fpdb,
        "bridge_rows": len(bridge),
        "raw_ids_or_names_emitted": False,
    }
    _write_json(output_dir / "reconcile-summary.json", result)
    return result


def compare(pt4_csv: Path, fpdb_csv: Path, output: Path, output_format: str, metrics: str) -> int:
    return compare_main(
        [
            "--pt4-csv",
            str(pt4_csv),
            "--fpdb-csv",
            str(fpdb_csv),
            "--output",
            str(output),
            "--format",
            output_format,
            "--metrics",
            metrics,
        ]
    )


def investigate(residual_csv: Path, output: Path) -> dict[str, Any]:
    """Aggregate a supplied independent action-oracle ledger without IDs."""
    _reject_output_aliases([residual_csv], [output], "investigate output must be separate from its input ledger")
    rows = _read_csv(residual_csv)
    _require_columns(rows, {"root_cause", "actual_action", "independent_legal_opportunity"}, "residual ledger")

    def safe_action(value: str) -> str:
        normalized = value.strip().casefold()
        return (
            normalized.upper()
            if normalized in {"fold", "folds", "call", "calls", "raise", "raises", "check", "checks"}
            else "OTHER"
        )

    def safe_cause(value: str) -> str:
        normalized = value.casefold()
        if "responsive opponent" in normalized or "no responsive" in normalized:
            return "NO_RESPONSIVE_OPPONENT"
        if "short all-in" in normalized or "short allin" in normalized or "not reopened" in normalized:
            return "ACTION_NOT_REOPENED"
        if "raise layer" in normalized or "prior raises" in normalized or "higher-layer" in normalized:
            return "HIGHER_RAISE_LAYER"
        return "OTHER"

    def safe_legal(value: str) -> str:
        normalized = value.strip().casefold()
        if normalized in {"true", "t", "yes", "1"}:
            return "TRUE"
        if normalized in {"false", "f", "no", "0"}:
            return "FALSE"
        if normalized in {"", "unknown", "null", "none", "n/a"}:
            return "UNKNOWN"
        return "OTHER"

    result = {
        "status": "summarized-independent-action-ledger",
        "rows": len(rows),
        "root_cause_counts": dict(sorted(Counter(safe_cause(r["root_cause"]) for r in rows).items())),
        "action_counts": dict(sorted(Counter(safe_action(r["actual_action"]) for r in rows).items())),
        "independent_legal_counts": dict(
            sorted(Counter(safe_legal(r["independent_legal_opportunity"]) for r in rows).items())
        ),
        "identity_keys_emitted": False,
    }
    _write_json(output, result)
    return result


def regression(snapshots: Sequence[Path], fields: Sequence[str], output: Path) -> dict[str, Any]:
    """Compare row-key and selected-counter stability across sanitized snapshots."""
    _reject_output_aliases(snapshots, [output], "regression output must be separate from its input snapshots")
    if len(snapshots) < 2:
        raise AuditPipelineError("regression needs at least two snapshots")
    fields = tuple(field.strip() for field in fields if field.strip())
    if not fields:
        raise AuditPipelineError("regression needs at least one counter field")
    reports = []
    baseline: dict[tuple[str, str], tuple[str, ...]] | None = None
    for index, path in enumerate(snapshots):
        rows = _read_csv(path)
        _require_columns(rows, {"hand_anon", "player_anon", *fields}, f"snapshot {index + 1}")
        keyed: dict[tuple[str, str], tuple[str, ...]] = {}
        for row in rows:
            pair = (row["hand_anon"], row["player_anon"])
            if not all(pair) or pair in keyed:
                raise AuditPipelineError(f"snapshot {index + 1} has missing or duplicate anonymous keys")
            keyed[pair] = tuple(row[field] for field in fields)
        serialized = "\n".join("|".join(pair) for pair in sorted(keyed)).encode()
        key_digest = hashlib.sha256(serialized).hexdigest()
        if baseline is None:
            baseline = keyed
            changed_rows = 0
            missing = extra = 0
        else:
            missing = len(baseline.keys() - keyed.keys())
            extra = len(keyed.keys() - baseline.keys())
            changed_rows = sum(1 for pair in baseline.keys() & keyed.keys() if baseline[pair] != keyed[pair])
        reports.append(
            {
                "snapshot_index": index + 1,
                "sha256": _sha256(path),
                "rows": len(keyed),
                "keyset_sha256": key_digest,
                "missing_keys_vs_first": missing,
                "extra_keys_vs_first": extra,
                "changed_counter_rows_vs_first": changed_rows,
            }
        )
    result = {
        "status": "stable"
        if all(
            not r["missing_keys_vs_first"] and not r["extra_keys_vs_first"] and not r["changed_counter_rows_vs_first"]
            for r in reports
        )
        else "drift",
        "fields": list(fields),
        "snapshots": reports,
        "identity_keys_emitted": False,
    }
    _write_json(output, result)
    return result


def import_disposable(source: Path, disposable_dir: Path, site: str, order: str, seed: int) -> dict[str, Any]:
    """Import into a new SQLite DB and assess file coverage.

    The duplicate counter reflects importer decisions. Duplicate contents are
    not checked, so any duplicate prevents a complete coverage verdict.
    """
    source = source.expanduser().resolve()
    if not source.is_dir():
        raise AuditPipelineError("source directory does not exist")
    files = _history_files(source, {".txt", ".hh", ".history", ".phh"})
    if not files:
        raise AuditPipelineError("source directory contains no supported history files")
    if order == "reverse":
        files.reverse()
    elif order == "shuffle":
        files.sort(key=lambda path: hashlib.sha256(f"{seed}:{path.relative_to(source).as_posix()}".encode()).digest())
    disposable_dir = disposable_dir.expanduser().resolve()
    if disposable_dir == source or source in disposable_dir.parents:
        raise AuditPipelineError("disposable database directory cannot be inside the source corpus")
    try:
        disposable_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise AuditPipelineError("disposable output directory already exists; choose a fresh path") from exc

    importer = _create_disposable_importer(disposable_dir)
    try:
        if importer._local_first_sync is not None:
            raise AuditPipelineError("local-first synchronization is disabled for disposable imports")
        importer.database.recreate_tables()
        importer.setCallHud(False)
        importer.set_progress_callbacks(lambda _total: None, lambda _name, _count: None, lambda: None)
        first, rejected_file_count = _run_import_files(importer, files, site)
        imported_summaries = sum(
            result.summaries for result in importer.file_results.values() if result.is_summary_file
        )
    finally:
        importer.close()

    hands, hands_players, file_rows, foreign_key_violations = _read_disposable_counts(disposable_dir / "fpdb.sqlite3")
    accounting = assess_import_accounting(first, hands, imported_summaries)
    incomplete = (
        rejected_file_count != 0
        or any(int(count) != 0 for count in first[2:5])
        or accounting["return_vs_persisted_mismatch"]
        or foreign_key_violations != 0
        or hands == 0
    )
    result = {
        "status": (
            "incomplete-file-coverage"
            if incomplete
            else "summary-content-unverified"
            if imported_summaries
            else "duplicate-content-unverified"
            if first[1]
            else "imported-into-disposable-sqlite"
        ),
        "source_file_count": len(files),
        "imported_summary_count": imported_summaries,
        "rejected_file_count": rejected_file_count,
        "order": order,
        "seed": seed if order == "shuffle" else None,
        "import_return": {
            "stored": int(first[0]),
            "duplicates": int(first[1]),
            "partial": int(first[2]),
            "skipped": int(first[3]),
            "errors": int(first[4]),
        },
        "persisted_hands": hands,
        "persisted_handsplayers": hands_players,
        "persisted_files": file_rows,
        "foreign_key_violations": foreign_key_violations,
        **accounting,
        "live_pt4_query": False,
    }
    _write_json(disposable_dir / "import-summary.json", result)
    return result


def _create_disposable_importer(disposable_dir: Path) -> Any:
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Importer import Importer

    sample_config = Path(__file__).resolve().parents[1] / "fpdb_3_legacy" / "HUD_config.xml.example"
    if not sample_config.is_file():
        raise AuditPipelineError("FPDB checkout sample configuration is not available")
    config_path = disposable_dir / "HUD_config.xml"
    shutil.copyfile(sample_config, config_path)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(disposable_dir / "fpdb.sqlite3"),
            "db-path": "",
            "db-local-first": "0",
        }
    )
    config.get_db_parameters = lambda: params
    config.get_server_db_parameters = lambda: {}
    return Importer(caller=None, settings={"testData": False, "threads": 1}, config=config)


def _run_import_files(importer: Any, files: Sequence[Path], site: str) -> tuple[Sequence[int], int]:
    sink = io.StringIO()
    rejected_file_count = 0
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        for path in files:
            if not importer.addImportFile(str(path), site):
                rejected_file_count += 1
        return importer.runImport(), rejected_file_count


def _read_disposable_counts(path: Path) -> tuple[int, int, int, int]:
    connection = sqlite3.connect(path)
    try:
        hands = connection.execute("SELECT COUNT(*) FROM Hands").fetchone()[0]
        hands_players = connection.execute("SELECT COUNT(*) FROM HandsPlayers").fetchone()[0]
        file_rows = connection.execute("SELECT COUNT(*) FROM Files").fetchone()[0]
        foreign_key_violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
        return hands, hands_players, file_rows, foreign_key_violations
    finally:
        connection.close()


def _validate_run_output_paths(output_dir: Path, output_format: str, inputs: set[Path]) -> None:
    generated = [
        output_dir / "pt4-snapshot.csv",
        output_dir / "pt4-snapshot.csv.provenance.json",
        output_dir / "reconciled" / "pt4-reconciled.csv",
        output_dir / "reconciled" / "fpdb-reconciled.csv",
        output_dir / "reconciled" / "reconcile-summary.json",
        output_dir / "comparison.json",
        output_dir / f"comparison.{output_format}",
        output_dir / "pipeline-provenance.json",
    ]
    if output_format == "csv":
        generated.append(output_dir / f"comparison.{output_format}.joins.csv")
    if any(path.resolve() in inputs for path in generated):
        raise AuditPipelineError("pipeline output must be separate from input snapshots and bridge")


def run_snapshot(
    pt4_snapshot: Path,
    fpdb_snapshot: Path,
    bridge: Path,
    output_dir: Path,
    metrics: str,
    output_format: str,
    import_source: Path | None = None,
    disposable_import_dir: Path | None = None,
    import_order: str = "original",
    import_seed: int = 20261222,
) -> dict[str, Any]:
    """One-command offline run over pre-existing snapshots, with provenance."""
    output_dir.mkdir(parents=True, exist_ok=True)
    frozen_inputs = {path.expanduser().resolve() for path in (pt4_snapshot, fpdb_snapshot, bridge)}
    _validate_run_output_paths(output_dir, output_format, frozen_inputs)
    input_hashes = {
        "pt4_snapshot_sha256": _sha256(pt4_snapshot),
        "fpdb_snapshot_sha256": _sha256(fpdb_snapshot),
        "bridge_sha256": _sha256(bridge),
    }
    import_result = None
    source_manifest = None
    if import_source is not None:
        if disposable_import_dir is None:
            raise AuditPipelineError("a fresh disposable import directory is required with --import-source")
        source_count, source_digest = source_inventory_digest(import_source)
        source_manifest = {"file_count": source_count, "aggregate_sha256": source_digest}
        input_hashes["source_manifest_sha256"] = source_digest
        import_result = import_disposable(import_source, disposable_import_dir, "auto", import_order, import_seed)
    extracted = extract_snapshot(pt4_snapshot, output_dir / "pt4-snapshot.csv")
    reconciled = reconcile(pt4_snapshot, fpdb_snapshot, bridge, output_dir / "reconciled")
    if (
        reconciled["pt4_rows_without_bridge"]
        or reconciled["fpdb_rows_without_bridge"]
        or reconciled["pt4_rows"] != reconciled["fpdb_rows"]
    ):
        raise AuditPipelineError("identity reconciliation is incomplete; comparison blocked")
    comparison_path = output_dir / f"comparison.{output_format}"
    comparison_json = output_dir / "comparison.json"
    status = compare(
        output_dir / "reconciled/pt4-reconciled.csv",
        output_dir / "reconciled/fpdb-reconciled.csv",
        comparison_json,
        "json",
        metrics,
    )
    if status != 0:
        raise AuditPipelineError(f"comparator exited with status {status}")
    comparison_document = json.loads(comparison_json.read_text(encoding="utf-8"))
    comparison_rows = comparison_document.get("comparisons", [])
    comparison_counts = {
        "comparison_rows": len(comparison_rows),
        "join_finding_count": len(comparison_document.get("join_findings", [])),
        "verdict_counts": dict(
            sorted(Counter(row.get("verdict", "MISSING_SOURCE_DATA") for row in comparison_rows).items())
        ),
    }
    if output_format != "json":
        status = compare(
            output_dir / "reconciled/pt4-reconciled.csv",
            output_dir / "reconciled/fpdb-reconciled.csv",
            comparison_path,
            output_format,
            metrics,
        )
        if status != 0:
            raise AuditPipelineError(f"comparator exited with status {status}")
    final_hashes = {
        "pt4_snapshot_sha256": _sha256(pt4_snapshot),
        "fpdb_snapshot_sha256": _sha256(fpdb_snapshot),
        "bridge_sha256": _sha256(bridge),
    }
    if source_manifest is not None:
        _, final_hashes["source_manifest_sha256"] = source_inventory_digest(import_source)
    if input_hashes != final_hashes:
        # Source inventory and the three frozen snapshots are immutable inputs;
        # their content hashes are recalculated after all stages.
        raise AuditPipelineError("an input snapshot changed during the run")
    provenance = {
        "schema_version": 1,
        "mode": "offline_snapshot_with_disposable_import_check" if import_result else "offline_snapshot",
        "label": (
            "pre-existing sanitized snapshots; no live PT4 query; optional source import ran in disposable SQLite but is not the FPDB comparison input"
            if import_result
            else "pre-existing sanitized snapshots; not a live extraction or fresh import"
        ),
        "live_pt4_query": False,
        "fresh_fpdb_import": import_result is not None,
        "comparison_fpdb_source": "preexisting sanitized snapshot; not derived from disposable import"
        if import_result
        else "preexisting sanitized snapshot",
        "input_hashes": input_hashes,
        "metrics": [name.strip() for name in metrics.split(",") if name.strip()],
        "stages": {
            "discover": "completed_content_addressed_manifest" if source_manifest else "not_run",
            "definitions": "not_run",
            "extract": extracted["status"],
            "import": (
                "incomplete_file_coverage"
                if import_result and import_result["status"] == "incomplete-file-coverage"
                else "duplicate_content_unverified"
                if import_result and import_result["status"] == "duplicate-content-unverified"
                else "summary_content_unverified"
                if import_result and import_result["status"] == "summary-content-unverified"
                else "completed_with_accounting_mismatch"
                if import_result and import_result["return_vs_persisted_mismatch"]
                else "completed_and_persisted_counts_checked"
                if import_result
                else "not_run; FPDB snapshot was pre-existing"
            ),
            "reconcile": reconciled["status"],
            "compare": "completed_with_join_findings"
            if comparison_counts.get("join_finding_count", 0)
            else "completed",
            "investigate": "not_run; requires independent action ledger",
            "regression": "not_run; requires multiple snapshots",
        },
        "comparison_file": comparison_path.name,
        **comparison_counts,
        "import_summary": import_result,
        "source_file_count": source_manifest["file_count"] if source_manifest else None,
        "raw_ids_or_names_emitted": False,
    }
    _write_json(output_dir / "pipeline-provenance.json", provenance)
    return provenance


def build_parser() -> argparse.ArgumentParser:  # noqa: PLR0915
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("discover", help="create a path-free content-addressed history inventory")
    p.add_argument("--source-dir", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--suffixes", default=".txt,.hh,.history,.phh")

    p = sub.add_parser("definitions", help="copy a sanitized installed-definitions catalogue")
    p.add_argument("--input-csv", type=Path, required=True)
    p.add_argument("--output-csv", type=Path, required=True)

    p = sub.add_parser("extract", help="validate/copy a pre-existing sanitized PT4 snapshot")
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--output-csv", type=Path, required=True)
    p.add_argument("--live", action="store_true", help="refused: live extraction is not part of this CLI")

    p = sub.add_parser("import", help="run the normal importer into a fresh disposable SQLite folder")
    p.add_argument("--source-dir", type=Path, required=True)
    p.add_argument("--disposable-dir", type=Path, required=True)
    p.add_argument("--site", default="auto")
    p.add_argument("--order", choices=("original", "reverse", "shuffle"), default="original")
    p.add_argument("--seed", type=int, default=20261222)

    p = sub.add_parser("reconcile", help="join an HMAC snapshot via an approved anonymous bridge")
    p.add_argument("--pt4-snapshot", type=Path, required=True)
    p.add_argument("--fpdb-snapshot", type=Path, required=True)
    p.add_argument("--bridge", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)

    p = sub.add_parser("compare", help="call the existing sanitized-row comparator")
    p.add_argument("--pt4-csv", type=Path, required=True)
    p.add_argument("--fpdb-csv", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--format", choices=("json", "csv", "markdown"), default="json")
    p.add_argument("--metrics", default="three_bet")

    p = sub.add_parser("investigate", help="summarize a supplied independent action-oracle ledger")
    p.add_argument("--residual-csv", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)

    p = sub.add_parser("regression", help="check keyset/counter stability across sanitized snapshots")
    p.add_argument("--snapshot", type=Path, action="append", required=True)
    p.add_argument("--fields", required=True, help="comma-separated counter fields")
    p.add_argument("--output", type=Path, required=True)

    p = sub.add_parser("doctor", help="safely preflight Python modules needed by the live audit")
    p.add_argument("--modules", help="optional comma-separated import names; defaults to the live CLI module set")

    p = sub.add_parser("verify-joins", help="validate bounded reviewed PT4 joins under a read-only snapshot")
    p.add_argument("--live", action="store_true", required=True, help="explicitly enable guarded live verification")
    p.add_argument("--schema-manifest", type=Path, required=True, help="private Wave 16 v10 catalog manifest")
    p.add_argument("--expected-manifest-sha256", required=True, help=argparse.SUPPRESS)
    p.add_argument("--catalog-candidate-commit", required=True, help=argparse.SUPPRESS)
    p.add_argument("--expected-commit", required=True, help=argparse.SUPPRESS)
    p.add_argument("--output-dir", type=Path, required=True, help="new private output directory")
    p.add_argument("--sample-limit", type=int, default=25_000, help="maximum source identities per probe (1-100000)")
    p.add_argument("--metrics", default="vpip,pfr,3bet,fold_to_3bet,4bet_plus")

    p = sub.add_parser("run", help="one-command offline or guarded live reconciliation and comparison")
    p.add_argument("--live", action="store_true", help="extract live PT4 rows and compare against a fresh FPDB DB")
    p.add_argument("--pt4-snapshot", type=Path)
    p.add_argument("--fpdb-snapshot", type=Path)
    p.add_argument("--bridge", type=Path)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--metrics", default="three_bet")
    p.add_argument("--format", choices=("json", "csv", "markdown"), default="json")
    p.add_argument(
        "--import-source", type=Path, help="optional source corpus to import into a fresh disposable SQLite folder"
    )
    p.add_argument(
        "--disposable-import-dir", type=Path, help="must be a new directory; never points to a user database"
    )
    p.add_argument("--import-order", choices=("original", "reverse", "shuffle"), default="original")
    p.add_argument("--import-seed", type=int, default=20261222)
    p.add_argument("--limit", type=int, default=1000)
    p.add_argument("--sites", default="PokerStars,Winamax,iPoker")
    p.add_argument("--variant")
    p.add_argument("--stakes")
    p.add_argument("--date-from")
    p.add_argument("--date-to")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = _dispatch(args)
    except PipelineExitError as exc:
        parser.exit(exc.exit_code, f"error: {exc}\n")
    except AuditPipelineError as exc:
        parser.exit(2, f"error: {exc}\n")
    except Exception as exc:
        # Direct script mode can load this file as __main__ while the live
        # implementation imports its package module. Preserve safe exit codes
        # across that boundary without printing tracebacks.
        exit_code = getattr(exc, "exit_code", None)
        if type(exc).__name__ == "PipelineExitError" and isinstance(exit_code, int):
            parser.exit(exit_code, f"error: {exc}\n")
        # Exceptions from import/config libraries can include full paths or
        # input filenames.  Keep the user-facing failure non-identifying.
        parser.exit(2, f"error: {type(exc).__name__}; no input path or identity emitted\n")
    if args.command == "doctor" and isinstance(result, dict):
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["status"] == "ready" else 1
    if args.command == "verify-joins" and isinstance(result, dict):
        print(json.dumps(result, indent=2, sort_keys=True))
        return int(result.get("exit_code", 6))
    if isinstance(result, int):
        return result
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _dispatch(args: argparse.Namespace) -> dict[str, Any] | int:
    handlers = {
        "discover": lambda: discover(args.source_dir, args.output, args.suffixes.split(",")),
        "definitions": lambda: definitions(args.input_csv, args.output_csv),
        "extract": lambda: extract_snapshot(args.snapshot, args.output_csv),
        "import": lambda: import_disposable(args.source_dir, args.disposable_dir, args.site, args.order, args.seed),
        "reconcile": lambda: reconcile(args.pt4_snapshot, args.fpdb_snapshot, args.bridge, args.output_dir),
        "compare": lambda: compare(args.pt4_csv, args.fpdb_csv, args.output, args.format, args.metrics),
        "investigate": lambda: investigate(args.residual_csv, args.output),
        "regression": lambda: regression(args.snapshot, args.fields.split(","), args.output),
        "doctor": lambda: doctor(
            [item.strip() for item in args.modules.split(",") if item.strip()]
            if args.modules
            else DEFAULT_DOCTOR_MODULES
        ),
        "verify-joins": lambda: verify_joins_live(
            args.schema_manifest,
            args.output_dir,
            sample_limit=args.sample_limit,
            requested_metrics=[item.strip() for item in args.metrics.split(",") if item.strip()],
            expected_manifest_sha256=args.expected_manifest_sha256,
            catalog_candidate_commit=args.catalog_candidate_commit,
            expected_commit=args.expected_commit,
        ),
        "run": lambda: _run_command(args),
    }
    if args.command == "extract" and args.live:
        raise AuditPipelineError(
            "live PT4 extraction is blocked; use an existing sanitized --snapshot (no PT4 SQL is issued)"
        )
    return handlers[args.command]()


def _run_command(args: argparse.Namespace) -> dict[str, Any]:
    if args.live:
        if any((args.pt4_snapshot, args.fpdb_snapshot, args.bridge, args.import_source, args.disposable_import_dir)):
            raise AuditPipelineError("live mode does not accept snapshots or external import directories")
        from tools.pt4_live_pipeline import run_live

        return run_live(
            args.output_dir,
            limit=args.limit,
            sites=[item.strip() for item in args.sites.split(",") if item.strip()],
            variant=args.variant,
            stakes=args.stakes,
            date_from=args.date_from,
            date_to=args.date_to,
            seed=args.import_seed,
            metrics=[item.strip() for item in args.metrics.split(",") if item.strip()],
        )
    if not all((args.pt4_snapshot, args.fpdb_snapshot, args.bridge)):
        raise AuditPipelineError("offline mode requires --pt4-snapshot, --fpdb-snapshot, and --bridge")
    if bool(args.import_source) != bool(args.disposable_import_dir):
        raise AuditPipelineError("--import-source and --disposable-import-dir must be supplied together")
    return run_snapshot(
        args.pt4_snapshot,
        args.fpdb_snapshot,
        args.bridge,
        args.output_dir,
        args.metrics,
        args.format,
        args.import_source,
        args.disposable_import_dir,
        args.import_order,
        args.import_seed,
    )


if __name__ == "__main__":
    raise SystemExit(main())
