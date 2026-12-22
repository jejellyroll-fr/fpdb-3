"""Safe orchestration for reproducible PT4 ↔ FPDB differential audits.

Live PT4 extraction is deliberately not implemented by this CLI.  The offline
``run`` command consumes an explicitly labelled, pre-existing sanitized PT4
snapshot, an FPDB row snapshot, and an approved HMAC-to-anonymous-key bridge.
It then calls the PR #1479 comparator rather than implementing a second one.
"""

from __future__ import annotations

import argparse
import csv
import contextlib
import hashlib
import io
import json
import random
import shutil
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

try:  # package import when called from tests or an installed project
    from tools.pt4_differential_audit import main as compare_main
except ModuleNotFoundError:  # direct ``python tools/pt4_audit_pipeline.py`` execution
    from pt4_differential_audit import main as compare_main


class AuditPipelineError(ValueError):
    """Safe user-facing pipeline error with no embedded input values."""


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


def _require_columns(rows: list[dict[str, str]], columns: set[str], label: str) -> None:
    found = set(rows[0]) if rows else set()
    missing = columns - found
    if missing:
        raise ValueError(f"{label} is missing required columns: {', '.join(sorted(missing))}")


def assess_import_accounting(
    return_counts: Sequence[int], input_files: int, persisted_hands: int
) -> dict[str, bool]:
    """Keep importer return counters separate from persisted table evidence."""
    if len(return_counts) < 5:
        raise ValueError("import return counters are incomplete")
    normalized = [int(value) for value in return_counts[:5]]
    return {
        "return_vs_persisted_mismatch": normalized[0] != int(persisted_hands),
        "counter_partition_mismatch": sum(normalized) != int(input_files),
    }


def discover(source: Path, output: Path, suffixes: Sequence[str]) -> dict[str, Any]:
    """Write a content-addressed, path-free source manifest."""
    if not source.is_dir():
        raise ValueError("source directory does not exist")
    allowed = {suffix.casefold() if suffix.startswith(".") else f".{suffix.casefold()}" for suffix in suffixes}
    paths = sorted(p for p in source.rglob("*") if p.is_file() and p.suffix.casefold() in allowed)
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
        raise ValueError("source directory does not exist")
    suffixes = {".txt", ".hh", ".history", ".phh"}
    paths = sorted(p for p in source.rglob("*") if p.is_file() and p.suffix.casefold() in suffixes)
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
    rows = _read_csv(input_csv)
    _require_columns(rows, {"category", "label", "native_value_expression", "referenced_pt4_columns"}, "definitions CSV")
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(input_csv, output_csv)
    result = {
        "status": "sanitized-definition-snapshot-copied",
        "input_sha256": _sha256(input_csv),
        "definition_count": len(rows),
        "live_definition_read": False,
    }
    _write_json(output_csv.with_suffix(output_csv.suffix + ".provenance.json"), result)
    return result


def extract_snapshot(snapshot: Path, output_csv: Path) -> dict[str, Any]:
    """Validate and copy an existing sanitized snapshot; never connect to PT4."""
    rows = _read_csv(snapshot)
    if not rows:
        raise ValueError("snapshot must contain a header and at least one row")
    key_sets = ({"hand_anon", "player_anon"}, {"cohort_key_hmac"})
    if not any(keys <= set(rows[0]) for keys in key_sets):
        raise ValueError("snapshot needs anonymous hand/player keys or a cohort_key_hmac")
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
            raise ValueError("identity bridge contains an empty key")
        if hmac_key in bridge or pair in anon_keys:
            raise ValueError("identity bridge is not one-to-one")
        bridge[hmac_key] = pair
        anon_keys.add(pair)
    return bridge


def reconcile(
    pt4_snapshot: Path,
    fpdb_snapshot: Path,
    bridge_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """Join an HMAC-keyed PT4 snapshot through an approved anonymous bridge."""
    pt4_rows = _read_csv(pt4_snapshot)
    fpdb_rows = _read_csv(fpdb_snapshot)
    _require_columns(pt4_rows, {"cohort_key_hmac"}, "PT4 snapshot")
    bridge = _bridge_rows(bridge_path)
    if not fpdb_rows:
        raise ValueError("FPDB snapshot must contain rows")
    fpdb_has_hmac = "cohort_key_hmac" in fpdb_rows[0]
    if not fpdb_has_hmac:
        _require_columns(fpdb_rows, {"hand_anon", "player_anon"}, "FPDB snapshot")
    else:
        _require_columns(fpdb_rows, {"cohort_key_hmac"}, "FPDB snapshot")

    pt4_seen: set[str] = set()
    normalized_pt4: list[dict[str, str]] = []
    unmatched_pt4 = 0
    for row in pt4_rows:
        hmac_key = row["cohort_key_hmac"].strip()
        if not hmac_key or hmac_key in pt4_seen:
            raise ValueError("PT4 snapshot has a missing or duplicate cohort key")
        pt4_seen.add(hmac_key)
        pair = bridge.get(hmac_key)
        if pair is None:
            unmatched_pt4 += 1
            continue
        normalized_pt4.append(
            {
                "hand_anon": pair[0],
                "player_anon": pair[1],
                **{k: v for k, v in row.items() if k not in {"cohort_key_hmac", "hand_anon", "player_anon"}},
            }
        )

    fpdb_seen: set[tuple[str, str]] = set()
    normalized_fpdb: list[dict[str, str]] = []
    unmatched_fpdb = 0
    for row in fpdb_rows:
        if fpdb_has_hmac:
            hmac_key = row["cohort_key_hmac"].strip()
            pair = bridge.get(hmac_key)
            if pair is None:
                unmatched_fpdb += 1
                continue
        else:
            pair = (row["hand_anon"].strip(), row["player_anon"].strip())
        if not pair[0] or not pair[1] or pair in fpdb_seen:
            raise ValueError("FPDB snapshot has a missing or duplicate anonymous key")
        fpdb_seen.add(pair)
        payload = {k: v for k, v in row.items() if k not in {"cohort_key_hmac", "hand_anon", "player_anon"}}
        # Eighth-wave certifications use FPDB-prefixed aliases; normalize these
        # two columns to the comparator's long-standing field names.
        if "street0_3BDone" not in payload and "fpdb_3BDone" in payload:
            payload["street0_3BDone"] = payload["fpdb_3BDone"]
        if "street0_3BChance" not in payload and "fpdb_3BChance" in payload:
            payload["street0_3BChance"] = payload["fpdb_3BChance"]
        normalized_fpdb.append({"hand_anon": pair[0], "player_anon": pair[1], **payload})

    output_dir.mkdir(parents=True, exist_ok=True)
    for filename, rows, preferred in (
        ("pt4-reconciled.csv", normalized_pt4, None),
        ("fpdb-reconciled.csv", normalized_fpdb, None),
    ):
        fields = list(rows[0]) if rows else ["hand_anon", "player_anon"]
        with (output_dir / filename).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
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
    rows = _read_csv(residual_csv)
    _require_columns(rows, {"root_cause", "actual_action", "independent_legal_opportunity"}, "residual ledger")
    def safe_action(value: str) -> str:
        normalized = value.strip().casefold()
        return normalized.upper() if normalized in {"fold", "folds", "call", "calls", "raise", "raises", "check", "checks"} else "OTHER"

    def safe_cause(value: str) -> str:
        normalized = value.casefold()
        if "responsive opponent" in normalized or "no responsive" in normalized:
            return "NO_RESPONSIVE_OPPONENT"
        if "short all-in" in normalized or "short allin" in normalized or "not reopened" in normalized:
            return "ACTION_NOT_REOPENED"
        if "raise layer" in normalized or "prior raises" in normalized or "higher-layer" in normalized:
            return "HIGHER_RAISE_LAYER"
        return "OTHER"

    result = {
        "status": "summarized-independent-action-ledger",
        "rows": len(rows),
        "root_cause_counts": dict(sorted(Counter(safe_cause(r["root_cause"]) for r in rows).items())),
        "action_counts": dict(sorted(Counter(safe_action(r["actual_action"]) for r in rows).items())),
        "independent_legal_counts": dict(sorted(Counter(r["independent_legal_opportunity"] for r in rows).items())),
        "identity_keys_emitted": False,
    }
    _write_json(output, result)
    return result


def regression(snapshots: Sequence[Path], fields: Sequence[str], output: Path) -> dict[str, Any]:
    """Compare row-key and selected-counter stability across sanitized snapshots."""
    if len(snapshots) < 2:
        raise ValueError("regression needs at least two snapshots")
    reports = []
    baseline: dict[tuple[str, str], tuple[str, ...]] | None = None
    baseline_digest: str | None = None
    for index, path in enumerate(snapshots):
        rows = _read_csv(path)
        _require_columns(rows, {"hand_anon", "player_anon", *fields}, f"snapshot {index + 1}")
        keyed: dict[tuple[str, str], tuple[str, ...]] = {}
        for row in rows:
            pair = (row["hand_anon"], row["player_anon"])
            if not all(pair) or pair in keyed:
                raise ValueError(f"snapshot {index + 1} has missing or duplicate anonymous keys")
            keyed[pair] = tuple(row[field] for field in fields)
        serialized = "\n".join("|".join(pair) for pair in sorted(keyed)).encode()
        key_digest = hashlib.sha256(serialized).hexdigest()
        if baseline is None:
            baseline, baseline_digest = keyed, key_digest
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
    result = {"status": "stable" if all(not r["missing_keys_vs_first"] and not r["extra_keys_vs_first"] and not r["changed_counter_rows_vs_first"] for r in reports) else "drift", "fields": list(fields), "snapshots": reports, "identity_keys_emitted": False}
    _write_json(output, result)
    return result


def import_disposable(source: Path, disposable_dir: Path, site: str, order: str, seed: int) -> dict[str, Any]:
    """Import files through the normal importer into a brand-new local SQLite DB."""
    source = source.expanduser().resolve()
    if not source.is_dir():
        raise ValueError("source directory does not exist")
    files = sorted(p for p in source.rglob("*") if p.is_file() and p.suffix.casefold() in {".txt", ".hh", ".history", ".phh"})
    if not files:
        raise ValueError("source directory contains no supported history files")
    if order == "reverse":
        files.reverse()
    elif order == "shuffle":
        random.Random(seed).shuffle(files)
    disposable_dir = disposable_dir.expanduser().resolve()
    if disposable_dir == source or source in disposable_dir.parents:
        raise ValueError("disposable database directory cannot be inside the source corpus")
    try:
        disposable_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise ValueError("disposable output directory already exists; choose a fresh path") from exc

    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config_path = disposable_dir / "HUD_config.xml"
    config_candidates = (Path(__file__).resolve().parents[1] / "HUD_config.xml", Path.cwd() / "HUD_config.xml")
    source_config = next((candidate for candidate in config_candidates if candidate.is_file()), None)
    if source_config is None:
        raise ValueError("FPDB checkout HUD_config.xml is not available")
    shutil.copyfile(source_config, config_path)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": 4, "db-databaseName": str(disposable_dir / "fpdb.sqlite3"), "db-path": ""})
    config.get_db_parameters = lambda: params
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=database.sql)
    importer.database = database
    importer.setCallHud(False)
    # Importer progress lines may contain source filenames.  Keep them out of
    # CLI stdout/stderr and return only aggregate counters.
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        for path in files:
            importer.addImportFile(str(path), site)
        first = importer.runImport()
    importer.close()

    connection = sqlite3.connect(disposable_dir / "fpdb.sqlite3")
    try:
        hands = connection.execute("SELECT COUNT(*) FROM Hands").fetchone()[0]
        hands_players = connection.execute("SELECT COUNT(*) FROM HandsPlayers").fetchone()[0]
        file_rows = connection.execute("SELECT COUNT(*) FROM Files").fetchone()[0]
        foreign_key_violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
    finally:
        connection.close()
    accounting = assess_import_accounting(first, len(files), hands)
    result = {
        "status": "imported-into-disposable-sqlite",
        "source_file_count": len(files),
        "order": order,
        "seed": seed if order == "shuffle" else None,
        "import_return": {"stored": int(first[0]), "duplicates": int(first[1]), "partial": int(first[2]), "skipped": int(first[3]), "errors": int(first[4])},
        "persisted_hands": hands,
        "persisted_handsplayers": hands_players,
        "persisted_files": file_rows,
        "foreign_key_violations": foreign_key_violations,
        **accounting,
        "live_pt4_query": False,
    }
    _write_json(disposable_dir / "import-summary.json", result)
    return result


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
    input_hashes = {"pt4_snapshot_sha256": _sha256(pt4_snapshot), "fpdb_snapshot_sha256": _sha256(fpdb_snapshot), "bridge_sha256": _sha256(bridge)}
    import_result = None
    source_manifest = None
    if import_source is not None:
        if disposable_import_dir is None:
            raise ValueError("a fresh disposable import directory is required with --import-source")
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
    status = compare(output_dir / "reconciled/pt4-reconciled.csv", output_dir / "reconciled/fpdb-reconciled.csv", comparison_path, output_format, metrics)
    if status != 0:
        raise RuntimeError(f"comparator exited with status {status}")
    comparison_counts: dict[str, Any] = {}
    if output_format == "json":
        comparison_document = json.loads(comparison_path.read_text(encoding="utf-8"))
        comparison_rows = comparison_document.get("comparisons", [])
        comparison_counts = {
            "comparison_rows": len(comparison_rows),
            "join_finding_count": len(comparison_document.get("join_findings", [])),
            "verdict_counts": dict(sorted(Counter(row.get("verdict", "MISSING_SOURCE_DATA") for row in comparison_rows).items())),
        }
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
        raise RuntimeError("an input snapshot changed during the run")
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
        "comparison_fpdb_source": "preexisting sanitized snapshot; not derived from disposable import" if import_result else "preexisting sanitized snapshot",
        "input_hashes": input_hashes,
        "metrics": [name.strip() for name in metrics.split(",") if name.strip()],
        "stages": {
            "discover": "completed_content_addressed_manifest" if source_manifest else "not_run",
            "definitions": "not_run",
            "extract": extracted["status"],
            "import": (
                "completed_with_accounting_mismatch"
                if import_result and (import_result["return_vs_persisted_mismatch"] or import_result["counter_partition_mismatch"])
                else "completed_and_persisted_counts_checked"
                if import_result
                else "not_run; FPDB snapshot was pre-existing"
            ),
            "reconcile": reconciled["status"],
            "compare": "completed_with_join_findings" if comparison_counts.get("join_finding_count", 0) else "completed",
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


def build_parser() -> argparse.ArgumentParser:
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

    p = sub.add_parser("run", help="one-command offline reconciliation and comparison")
    p.add_argument("--pt4-snapshot", type=Path, required=True)
    p.add_argument("--fpdb-snapshot", type=Path, required=True)
    p.add_argument("--bridge", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--metrics", default="three_bet")
    p.add_argument("--format", choices=("json", "csv", "markdown"), default="json")
    p.add_argument("--import-source", type=Path, help="optional source corpus to import into a fresh disposable SQLite folder")
    p.add_argument("--disposable-import-dir", type=Path, help="must be a new directory; never points to a user database")
    p.add_argument("--import-order", choices=("original", "reverse", "shuffle"), default="original")
    p.add_argument("--import-seed", type=int, default=20261222)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "discover":
            result = discover(args.source_dir, args.output, args.suffixes.split(","))
        elif args.command == "definitions":
            result = definitions(args.input_csv, args.output_csv)
        elif args.command == "extract":
            if args.live:
                raise AuditPipelineError("live PT4 extraction is blocked; use an existing sanitized --snapshot (no PT4 SQL is issued)")
            result = extract_snapshot(args.snapshot, args.output_csv)
        elif args.command == "import":
            result = import_disposable(args.source_dir, args.disposable_dir, args.site, args.order, args.seed)
        elif args.command == "reconcile":
            result = reconcile(args.pt4_snapshot, args.fpdb_snapshot, args.bridge, args.output_dir)
        elif args.command == "compare":
            return compare(args.pt4_csv, args.fpdb_csv, args.output, args.format, args.metrics)
        elif args.command == "investigate":
            result = investigate(args.residual_csv, args.output)
        elif args.command == "regression":
            result = regression(args.snapshot, [field.strip() for field in args.fields.split(",") if field.strip()], args.output)
        elif args.command == "run":
            if bool(args.import_source) != bool(args.disposable_import_dir):
                raise ValueError("--import-source and --disposable-import-dir must be supplied together")
            result = run_snapshot(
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
        else:  # pragma: no cover - argparse enforces command choices
            parser.error("unknown command")
    except AuditPipelineError as exc:
        parser.exit(2, f"error: {exc}\n")
    except Exception as exc:
        # Exceptions from import/config libraries can include full paths or
        # input filenames.  Keep the user-facing failure non-identifying.
        parser.exit(2, f"error: {type(exc).__name__}; no input path or identity emitted\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
