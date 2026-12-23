"""Live PT4 extraction and fresh-database audit orchestration."""

from __future__ import annotations

import csv
import json
import os
import secrets
import subprocess  # nosec B404 - catches errors from fixed Windows ACL helper calls
import sys
from collections import Counter
from collections.abc import Sequence
from getpass import getpass
from pathlib import Path
from typing import Any

from tools.pt4_audit_pipeline import (
    PipelineExitError,
    _write_json,
    compare,
    import_disposable,
    plan_live_metrics,
    reconcile,
)


def rebuild_disposable_hudcache(database_path: Path) -> None:
    """Rebuild HudCache only inside the isolated database created for this run."""
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    folder = database_path.parent
    config_path = folder / "HUD_config.xml"
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": 4, "db-databaseName": str(database_path), "db-path": ""})
    config.get_db_parameters = lambda: params
    database = Database(config)
    try:
        database.rebuild_cache(None, None, "HudCache")
    finally:
        database.close_connection()


def run_live(  # noqa: C901, PLR0912, PLR0915
    output_dir: Path,
    *,
    limit: int,
    sites: Sequence[str],
    variant: str | None,
    stakes: str | None,
    date_from: str | None,
    date_to: str | None,
    seed: int,
    metrics: Sequence[str],
) -> dict[str, Any]:
    """Run guarded PT4 extraction and fresh SQLite import/export end to end.

    No PT4 or FPDB snapshot paths are accepted by this entry point. All row
    joins are generated from the source histories and this run's fresh DB.
    """
    from fpdb_3_legacy.pt4_adapter.connection import Pt4Config
    from fpdb_3_legacy.pt4_adapter.live_extract import LiveExtractRequest, extract_live_bundle
    from tools.pt4_fresh_export import (
        _ensure_private_dir,
        build_live_identity_bridge,
        export_fresh_fpdb,
        materialize_pt4_histories,
    )

    output_dir = output_dir.expanduser().resolve()
    requested_metrics = plan_live_metrics(metrics, ())[0]
    request = LiveExtractRequest(
        limit=limit,
        sites=tuple(sites),
        variant=variant,
        stakes=stakes,
        date_from=date_from,
        date_to=date_to,
        seed=seed,
        metrics=tuple(requested_metrics),
    )
    try:
        request.validate()
    except ValueError as exc:
        raise PipelineExitError(str(exc), 2) from exc
    if output_dir.exists():
        raise PipelineExitError("live output must be a new empty private directory", 3)
    if not sys.stdin.isatty():
        raise PipelineExitError(
            "live mode requires a local interactive terminal for secure password entry; run this command locally: uv run python tools/pt4_audit_pipeline.py run --live --output-dir /secure/path/live-audit-001 --limit 1000 --sites PokerStars,Winamax,iPoker --metrics vpip,pfr,3bet,4bet_plus",
            5,
        )
    password = getpass("PokerTracker 4 PostgreSQL password: ")
    if not password:
        raise PipelineExitError("no PT4 password was supplied", 5)
    config = Pt4Config(
        host=os.environ.get("PT4_HOST", "localhost"),
        port=int(os.environ.get("PT4_PORT", "5432")),
        user=os.environ.get("PT4_USER", "postgres"),
        password=password,
        database=os.environ.get("PT4_DATABASE", "PT4 DB"),
    )
    try:
        output_dir.mkdir(parents=True, mode=448, exist_ok=False)
    except FileExistsError as exc:
        raise PipelineExitError("live output must be a new empty private directory", 3) from exc
    try:
        _ensure_private_dir(output_dir, "live output directory")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise PipelineExitError("live output directory permissions could not be restricted", 5) from exc
    private_dir = output_dir / "private"
    private_dir.mkdir(mode=448)
    try:
        _ensure_private_dir(private_dir, "live private directory")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise PipelineExitError("live private directory permissions could not be restricted", 5) from exc
    key = secrets.token_bytes(32)
    key_path = private_dir / "pseudonym.key"
    key_path.write_bytes(key)
    key_path.chmod(384)
    extraction = extract_live_bundle(config, request, private_dir / "pt4")
    if extraction.transaction_read_only != "on" or extraction.default_transaction_read_only != "on":
        raise PipelineExitError("PT4 read-only gates are not verified; live run aborted", 5)
    if extraction.source_mode != "live_pt4":
        raise PipelineExitError("live extraction returned a non-live source label", 5)
    histories_dir = private_dir / "history-files"
    source_index = private_dir / "source-index.csv"
    source_summary = materialize_pt4_histories(
        Path(extraction.histories_path), histories_dir, index_path=source_index, pseudonym_key=key
    )
    db_dir = private_dir / "fresh-fpdb"
    import_summary = import_disposable(histories_dir, db_dir, "auto", "shuffle", seed)
    if import_summary["persisted_hands"] != extraction.selected_hand_count:
        raise PipelineExitError("fresh FPDB import did not persist every selected PT4 history; comparison blocked", 6)
    if import_summary["foreign_key_violations"]:
        raise PipelineExitError("fresh FPDB database has foreign-key violations; comparison blocked", 6)
    export_dir = private_dir / "fresh-export-before-rebuild"
    export_summary = export_fresh_fpdb(
        db_dir / "fpdb.sqlite3", export_dir, expected_hands=extraction.selected_hand_count
    )
    rebuild_disposable_hudcache(db_dir / "fpdb.sqlite3")
    rebuilt_export_dir = private_dir / "fresh-export-after-rebuild"
    rebuilt_export_summary = export_fresh_fpdb(
        db_dir / "fpdb.sqlite3", rebuilt_export_dir, expected_hands=extraction.selected_hand_count
    )
    if rebuilt_export_summary["handsplayers_sha256"] != export_summary["handsplayers_sha256"]:
        raise PipelineExitError("HudCache rebuild changed explicit HandsPlayers counters; comparison blocked", 6)
    if export_summary["handsplayers_rows"] != extraction.pt4_player_row_count:
        raise PipelineExitError("fresh FPDB and PT4 selected player-row counts differ; comparison blocked", 7)
    bridge_dir = private_dir / "identity"
    identity_summary = build_live_identity_bridge(
        Path(extraction.reference_rows_path),
        rebuilt_export_dir / rebuilt_export_summary["player_export_path"],
        source_index,
        bridge_dir,
        pseudonym_key=key,
    )
    reconciled = reconcile(
        bridge_dir / "pt4-live-keyed-private.csv",
        bridge_dir / "fpdb-live-keyed-private.csv",
        bridge_dir / "live-identity-bridge-private.csv",
        private_dir / "reconciled",
    )
    if (
        reconciled["pt4_rows_without_bridge"]
        or reconciled["fpdb_rows_without_bridge"]
        or reconciled["pt4_rows"] != reconciled["fpdb_rows"]
    ):
        raise PipelineExitError("fresh live identity reconciliation is incomplete; comparison blocked", 7)
    unsupported = set(extraction.unsupported_metrics)
    _, comparison_metrics, uncompared_metrics = plan_live_metrics(metrics, extraction.unsupported_metrics)
    if not comparison_metrics:
        comparison_status = "READY_WITH_DOCUMENTED_LIMITATIONS"
        comparison_counts: dict[str, Any] = {"comparison_rows": 0, "join_finding_count": 0, "metrics_compared": []}
        _write_json(
            output_dir / "comparison.json",
            {
                "schema_version": 1,
                "status": comparison_status,
                "comparisons": [],
                "join_findings": [],
                "native_metric_status": extraction.native_metric_status,
                "metrics_requested": list(dict.fromkeys(requested_metrics)),
                "metrics_compared": [],
                "unsupported_metrics": list(extraction.unsupported_metrics),
                "uncompared_metrics": uncompared_metrics,
            },
        )
        with (output_dir / "comparison.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=["metric", "status", "reason"])
            writer.writeheader()
            for name in sorted(set(extraction.unsupported_metrics) | set(uncompared_metrics)):
                writer.writerow(
                    {
                        "metric": name,
                        "status": "UNSUPPORTED" if name in unsupported else "UNCOMPARED",
                        "reason": "no certified comparator mapping for this requested metric",
                    }
                )
        (output_dir / "comparison.md").write_text(
            f"# PT4 differential comparison\n\nStatus: `READY_WITH_DOCUMENTED_LIMITATIONS`. No requested metric has a certified comparator mapping.\n\nUnsupported: {', '.join(extraction.unsupported_metrics) or 'none'}. Uncompared: {', '.join(uncompared_metrics) or 'none'}.\n",
            encoding="utf-8",
        )
    else:
        compare_metrics = ",".join(dict.fromkeys(comparison_metrics))
        comparison_path = output_dir / "comparison.json"
        status = compare(
            private_dir / "reconciled/pt4-reconciled.csv",
            private_dir / "reconciled/fpdb-reconciled.csv",
            comparison_path,
            "json",
            compare_metrics,
        )
        if status != 0:
            raise PipelineExitError("comparator failed on fresh run", 8)
        comparison_document = json.loads(comparison_path.read_text(encoding="utf-8"))
        comparison_status = (
            "READY_WITH_DOCUMENTED_LIMITATIONS"
            if unsupported or uncompared_metrics or extraction.native_metric_status
            else "completed"
        )
        comparison_document.update(
            {
                "status": comparison_status,
                "native_metric_status": extraction.native_metric_status,
                "metrics_requested": list(dict.fromkeys(requested_metrics)),
                "metrics_compared": list(dict.fromkeys(comparison_metrics)),
                "unsupported_metrics": list(extraction.unsupported_metrics),
                "uncompared_metrics": uncompared_metrics,
            }
        )
        _write_json(comparison_path, comparison_document)
        comparison_rows = comparison_document.get("comparisons", [])
        comparison_counts = {
            "comparison_rows": len(comparison_rows),
            "join_finding_count": len(comparison_document.get("join_findings", [])),
            "verdict_counts": dict(
                sorted(Counter(row.get("verdict", "MISSING_SOURCE_DATA") for row in comparison_rows).items())
            ),
            "metrics_compared": list(dict.fromkeys(comparison_metrics)),
        }
        for output_format in ("csv", "markdown"):
            suffix = "md" if output_format == "markdown" else output_format
            compare(
                private_dir / "reconciled/pt4-reconciled.csv",
                private_dir / "reconciled/fpdb-reconciled.csv",
                output_dir / f"comparison.{suffix}",
                output_format,
                compare_metrics,
            )
    provenance = {
        "schema_version": 2,
        "mode": "live_pt4_fresh_fpdb",
        "source_mode": extraction.source_mode,
        "pt4_connection_established": True,
        "transaction_read_only": extraction.transaction_read_only,
        "default_transaction_read_only": extraction.default_transaction_read_only,
        "pt4_version": extraction.pt4_version,
        "selected_hands": extraction.selected_hand_count,
        "pt4_player_rows": extraction.pt4_player_row_count,
        "fpdb_hands": import_summary["persisted_hands"],
        "fpdb_player_rows": export_summary["handsplayers_rows"],
        "hudcache_rows": rebuilt_export_summary["hudcache_rows"],
        "source_fingerprint": extraction.source_fingerprint,
        "history_fingerprint": extraction.history_fingerprint,
        "reference_fingerprint": extraction.reference_fingerprint,
        "definition_fingerprint": extraction.definition_fingerprint,
        "fresh_database_sha256": rebuilt_export_summary["database_sha256"],
        "fresh_export_sha256": rebuilt_export_summary["export_sha256"],
        "request_fingerprint": extraction.request_fingerprint,
        "fresh_database_for_current_run": True,
        "preexisting_fpdb_snapshot_consumed": False,
        "rebuild_cache_completed": True,
        "rebuilt_export_sha256": rebuilt_export_summary["export_sha256"],
        "handsplayers_unchanged_after_hudcache_rebuild": True,
        "unsupported_metrics": list(extraction.unsupported_metrics),
        "uncompared_metrics": uncompared_metrics,
        "native_metric_status": extraction.native_metric_status,
        "missing_fields": list(extraction.missing_fields),
        "unsupported_rooms": list(extraction.unsupported_rooms),
        "source_file_count": source_summary["history_count"],
        "import_summary": import_summary,
        "export_summary": export_summary,
        "identity_summary": identity_summary,
        "comparison_status": comparison_status,
        **comparison_counts,
        "raw_ids_or_names_emitted": False,
        "credential_emitted": False,
    }
    _write_json(output_dir / "pipeline-provenance.json", provenance)
    (output_dir / "report.md").write_text(
        f"# Live PT4 differential run\n\nMode: `{provenance['mode']}`. PT4 read-only gates: `on` / `on`.\n\nSelected hands: {extraction.selected_hand_count}; PT4 player rows: {extraction.pt4_player_row_count}; fresh FPDB rows: {rebuilt_export_summary['handsplayers_rows']}; HudCache rows: {rebuilt_export_summary['hudcache_rows']}.\n\nComparison status: `{comparison_status}`. Unsupported metrics: {', '.join(extraction.unsupported_metrics) or 'none'}. Uncompared metrics: {', '.join(uncompared_metrics) or 'none'}.\n\nThe comparison read its FPDB counters from the disposable database created during this run. No pre-existing FPDB row snapshot was consumed.\n",
        encoding="utf-8",
    )
    return provenance
