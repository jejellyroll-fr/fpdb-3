"""Run a private live cash import and produce an anonymous top-player report."""

from __future__ import annotations

import argparse
import contextlib
import csv
import getpass
import json
import os
import secrets
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.pt4_differential_audit import MetricSpec, compare_player_hand_rows
from tools.pt4_top20_report import build_top20_report, render_top20_dashboard

METRICS = {"vpip": "vpip", "pfr": "pfr", "3bet": "three_bet"}
SPECS = {
    "vpip": MetricSpec("native_vpip_events", "street0VPI", "native_vpip_opportunities", "street0VPIChance"),
    "pfr": MetricSpec("native_pfr_events", "street0Aggr", "native_pfr_opportunities", "street0AggrChance"),
    "three_bet": MetricSpec(
        "native_three_bet_events",
        "street0_3BDone",
        "native_three_bet_opportunities",
        "street0_3BChance",
    ),
}


class Top20RunError(Exception):
    """An allowlisted stage failed. Exception details stay private."""

    def __init__(self, stage: str):
        self.stage = stage
        super().__init__(stage)


@contextlib.contextmanager
def _stage(name: str):
    try:
        yield
    except Exception:
        raise Top20RunError(name) from None


def _position(pt4: str, fpdb: str) -> str:
    """Use only matching position codes. Numbered seats are relative to the button."""
    expected = {**{str(n): str(n) for n in range(8)}, "8": "B", "9": "S"}
    if expected.get(pt4) != fpdb:
        return "UNMAPPED"
    return {"8": "BB", "9": "SB", "0": "BTN"}.get(pt4, f"BTN-{pt4}")


def _index(rows: Sequence[Mapping[str, str]], field: str) -> dict[str, Mapping[str, str]]:
    indexed = {}
    for row in rows:
        key = row.get(field, "")
        if not key or key in indexed:
            raise ValueError("private bridge contains missing or duplicate keys")
        indexed[key] = row
    return indexed


def assemble_top20(  # noqa: C901
    bridge_rows: Sequence[Mapping[str, str]],
    pt4_rows: Sequence[Mapping[str, str]],
    fpdb_rows: Sequence[Mapping[str, str]],
    projection: Any,
) -> dict[str, Any]:
    """Bind native counters to the verified fresh bridge before comparing any rows."""
    if (
        not projection
        or not projection.projection_complete
        or (projection.transaction_read_only != "on" or projection.default_transaction_read_only != "on")
    ):
        raise ValueError("native projection is incomplete or read-only gates are unverified")
    bridge = _index(bridge_rows, "cohort_key_hmac")
    pt4 = _index(pt4_rows, "cohort_key_hmac")
    fpdb = _index(fpdb_rows, "cohort_key_hmac")
    if not bridge or set(bridge) != set(pt4) or set(bridge) != set(fpdb):
        raise ValueError("private bridge populations differ")
    expected = {(int(row["pt4_hand_id"]), int(row["pt4_player_id"])) for row in bridge.values()}
    if len(expected) != len(bridge) or set(projection.player_hand_counters) != set(METRICS):
        raise ValueError("native projection identities or metrics differ")
    if any(set(counters) != expected for counters in projection.player_hand_counters.values()):
        raise ValueError("native projection does not match the bridge")

    cohort: list[tuple[str, str]] = []
    positions: dict[tuple[str, str], str] = {}
    rank_keys: dict[str, tuple[str, int]] = {}
    hand_rank_keys: dict[str, int] = {}
    native_rows, fresh_rows = [], []
    seen_pairs = set()
    for key, row in bridge.items():
        pair = (row["hand_anon"], row["player_anon"])
        source = (int(row["pt4_hand_id"]), int(row["pt4_player_id"]))
        rank_key = (row["site_key"], source[1])
        if not all(pair) or pair in seen_pairs or not rank_key[0]:
            raise ValueError("anonymous bridge identities are invalid")
        if pair[1] in rank_keys and rank_keys[pair[1]] != rank_key:
            raise ValueError("player identity is ambiguous across sites")
        seen_pairs.add(pair)
        rank_keys[pair[1]] = rank_key
        if pair[0] in hand_rank_keys and hand_rank_keys[pair[0]] != source[0]:
            raise ValueError("anonymous hand identity is ambiguous")
        hand_rank_keys[pair[0]] = source[0]
        cohort.append(pair)
        positions[pair] = _position(pt4[key].get("position", ""), fpdb[key].get("position", ""))
        native = {"hand_anon": pair[0], "player_anon": pair[1]}
        for source_metric, metric in METRICS.items():
            counter = projection.player_hand_counters[source_metric][source]
            native[f"native_{metric}_events"] = counter.events
            native[f"native_{metric}_opportunities"] = counter.opportunities
        native_rows.append(native)
        fresh_rows.append({**fpdb[key], "hand_anon": pair[0], "player_anon": pair[1]})
    if len(set(rank_keys.values())) != len(rank_keys):
        raise ValueError("private player ranking keys are ambiguous")
    comparisons, findings = compare_player_hand_rows(native_rows, fresh_rows, SPECS)
    if findings or len(comparisons) != len(cohort) * len(SPECS):
        raise ValueError("player-hand comparison coverage is incomplete")
    # Raw differences are observable, but their semantics require decision review.
    comparisons = [
        replace(row, statistical_discrepancy=None, verdict="UNVERIFIED")
        if row.semantic_compatibility == "UNVERIFIED"
        else row
        for row in comparisons
    ]
    report = build_top20_report(cohort, comparisons, positions, rank_keys=rank_keys, hand_rank_keys=hand_rank_keys)
    report["position_mapping"] = {
        "matched_code_rows": sum(position != "UNMAPPED" for position in positions.values()),
        "unmapped_rows": sum(position == "UNMAPPED" for position in positions.values()),
        "numbered_positions": "FPDB offsets from button, matched against PT4 codes",
    }
    report["certification_status"] = "DECISION_REVIEW_REQUIRED"
    return report


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def _cohort_metadata(extraction: Any, request: Any) -> dict[str, Any]:
    """Record the source and filters needed to identify a repeatable private run."""
    return {
        "mode": "live_pt4_fresh_fpdb_cash",
        "requested_hand_limit": request.limit,
        "seed": request.seed,
        "selected_hands": extraction.selected_hand_count,
        "selected_player_hands": extraction.pt4_player_row_count,
        "pt4_version": extraction.pt4_version,
        "definition_fingerprint": extraction.definition_fingerprint,
        "schema_fingerprint": extraction.schema_fingerprint,
        "source_fingerprint": extraction.source_fingerprint,
        "sites": list(request.sites),
        "date_from": request.date_from,
        "date_to": request.date_to,
        "variant": request.variant,
        "stakes": request.stakes,
        "kinds": list(request.kinds),
        "position_mapping": "FPDB offsets from button, matched against PT4 codes",
    }


def run_top20_live(output: Path, config: Any, request: Any) -> dict[str, Any]:
    """Extract once, import into a new SQLite database, and compare the same cohort."""
    from fpdb_3_legacy.pt4_adapter.live_extract import extract_live_bundle
    from tools.pt4_audit_pipeline import import_disposable
    from tools.pt4_fresh_export import (
        _ensure_private_dir,
        build_live_identity_bridge,
        export_fresh_fpdb,
        materialize_pt4_histories,
    )
    from tools.pt4_live_pipeline import rebuild_disposable_hudcache

    with _stage("OUTPUT_PRECHECK"):
        request.validate()
        if output.exists() or output.is_symlink():
            raise ValueError("output directory must be new")
        output.mkdir(mode=0o700)
        _ensure_private_dir(output, "top-20 output")
        private = output / "private"
        private.mkdir(mode=0o700)
        _ensure_private_dir(private, "top-20 private data")
    key = secrets.token_bytes(32)
    with _stage("NATIVE_EXTRACTION"):
        extraction = extract_live_bundle(config, request, private / "pt4", include_native_player_projections=True)
        projection = extraction.native_player_projection
        if not projection or not projection.projection_complete or extraction.source_mode != "live_pt4":
            raise ValueError("native projection is incomplete")
        if projection.transaction_read_only != "on" or projection.default_transaction_read_only != "on":
            raise ValueError("read-only gates are unverified")
    source_index = private / "source-index.csv"
    with _stage("HISTORY_MATERIALIZATION"):
        materialize_pt4_histories(
            Path(extraction.histories_path), private / "histories", index_path=source_index, pseudonym_key=key
        )
    with _stage("FRESH_IMPORT"):
        imported = import_disposable(private / "histories", private / "fresh", "auto", "shuffle", request.seed)
        if imported["persisted_hands"] != extraction.selected_hand_count or imported["foreign_key_violations"]:
            raise ValueError("fresh import does not match the selected cohort")
    database = private / "fresh/fpdb.sqlite3"
    with _stage("FRESH_EXPORT_AND_CACHE"):
        before = export_fresh_fpdb(database, private / "before", expected_hands=extraction.selected_hand_count)
        rebuild_disposable_hudcache(database)
        after = export_fresh_fpdb(database, private / "after", expected_hands=extraction.selected_hand_count)
        if (
            before["handsplayers_sha256"] != after["handsplayers_sha256"]
            or after["handsplayers_rows"] != extraction.pt4_player_row_count
        ):
            raise ValueError("fresh export or cache rebuild changed the selected population")
    bridge_dir = private / "bridge"
    with _stage("IDENTITY_BRIDGE"):
        build_live_identity_bridge(
            Path(extraction.reference_rows_path),
            private / "after" / after["player_export_path"],
            source_index,
            bridge_dir,
            pseudonym_key=key,
        )
    with _stage("PLAYER_COMPARISON"):
        report = assemble_top20(
            _read_csv(bridge_dir / "live-identity-bridge-private.csv"),
            _read_csv(bridge_dir / "pt4-live-keyed-private.csv"),
            _read_csv(bridge_dir / "fpdb-live-keyed-private.csv"),
            projection,
        )
    with _stage("REPORT_WRITE"):
        report["cohort"] = _cohort_metadata(extraction, request)
        (output / "top20-report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (output / "pt4-fpdb-top20-dashboard.html").write_text(render_top20_dashboard(report), encoding="utf-8")
    return {
        "status": "TOP20_COMPARISON_REQUIRES_DECISION_REVIEW",
        "exit_code": 0,
        "selected_hand_count": extraction.selected_hand_count,
        "selected_player_hand_count": extraction.pt4_player_row_count,
        "selected_player_count": report["selected_player_count"],
        "position_mapping": report["position_mapping"],
        "read_only_verified": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=1182)
    parser.add_argument("--sites", default="PokerStars,Winamax,iPoker")
    parser.add_argument("--seed", type=int, default=20261222)
    args = parser.parse_args(argv)
    from fpdb_3_legacy.pt4_adapter.connection import Pt4Config
    from fpdb_3_legacy.pt4_adapter.live_extract import LiveExtractRequest

    request = LiveExtractRequest(
        limit=args.limit,
        sites=tuple(s.strip() for s in args.sites.split(",") if s.strip()),
        seed=args.seed,
        metrics=tuple(METRICS),
    )
    try:
        request.validate()
        if not sys.stdin.isatty():
            print(json.dumps({"exit_code": 5, "status": "INTERACTIVE_TTY_REQUIRED"}))
            return 5
        password = getpass.getpass("PokerTracker 4 PostgreSQL password: ")
        if not password:
            print(json.dumps({"exit_code": 5, "status": "PASSWORD_NOT_SUPPLIED"}))
            return 5
        config = Pt4Config(
            host=os.environ.get("PT4_HOST", "localhost"),
            port=int(os.environ.get("PT4_PORT", "5432")),
            user=os.environ.get("PT4_USER", "postgres"),
            password=password,
            database=os.environ.get("PT4_DATABASE", "PT4 DB"),
        )
        os.umask(0o077)
        with (
            open(os.devnull, "w", encoding="utf-8") as sink,
            contextlib.redirect_stdout(sink),
            contextlib.redirect_stderr(sink),
        ):
            status = run_top20_live(args.output_dir.expanduser().absolute(), config, request)
    except Top20RunError as exc:
        status = {"exit_code": 6, "status": "TOP20_COMPARISON_FAILED_NO_DETAILS_EMITTED", "failure_stage": exc.stage}
    except Exception:
        status = {"exit_code": 6, "status": "TOP20_COMPARISON_FAILED_NO_DETAILS_EMITTED"}
    print(json.dumps(status, sort_keys=True))
    return status["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
