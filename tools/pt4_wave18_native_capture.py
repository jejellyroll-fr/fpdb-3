"""Bounded, read-only PFR comparison using the guarded top-20 extraction.

The native projection is captured in memory during the same extraction.
Only aggregate results are emitted. Private mapping and run directories must
remain local. This does not certify decision legality or PT4 definitions.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import io
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch


def _csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def _one(root: Path, pattern: str) -> Path:
    matches = list(root.rglob(pattern))
    if len(matches) != 1:
        raise ValueError("ambiguous private input")
    return matches[0]


def _flag(value: str) -> int:
    if value not in ("0", "1"):
        raise ValueError("unknown flag")
    return int(value)


def compare_pfr(bridge, fpdb, counters, corrections, *, expected_corrections=10):
    """Compare exact identities, retaining all differences in aggregate."""
    source = {}
    keyed = {}
    for row in bridge:
        key = (int(row["pt4_hand_id"]), int(row["pt4_player_id"]))
        token = row["cohort_key_hmac"]
        if key in source or token in keyed or not token:
            raise ValueError("duplicate identity")
        source[key] = token
        keyed[token] = key
    fp = {}
    for row in fpdb:
        token = row["cohort_key_hmac"]
        if token not in keyed or keyed[token] in fp:
            raise ValueError("unmatched or duplicate FPDB identity")
        fp[keyed[token]] = (_flag(row["street0Aggr"]), _flag(row["street0AggrChance"]))
    if set(source) != set(fp) or set(source) != set(counters):
        raise ValueError("cohort mismatch")
    targets = {(int(r["pt4_hand_id"]), int(r["pt4_player_id"])) for r in corrections}
    if len(targets) != expected_corrections or len(targets) != len(corrections) or not targets <= set(source):
        raise ValueError("correction mapping mismatch")
    if any(fp[k][1] != 0 for k in targets):
        raise ValueError("correction does not match expected after state")
    native = {key: (value.events, value.opportunities) for key, value in counters.items()}
    if any(v not in (0, 1) for pair in native.values() for v in pair):
        raise ValueError("non-boolean native projection")
    return {
        "player_hand_rows": len(source),
        "native_event_mismatches": sum(native[k][0] != fp[k][0] for k in source),
        "native_opportunity_mismatches": sum(native[k][1] != fp[k][1] for k in source),
        "mapped_corrections": len(targets),
        "corrections_after_zero_opportunity": sum(fp[k][1] == 0 for k in targets),
        "corrections_native_opportunity_matches_after": sum(native[k][1] == fp[k][1] for k in targets),
        "corrections_native_event_matches_after": sum(native[k][0] == fp[k][0] for k in targets),
        "legal_certification": False,
    }


def _check_private_evidence(args):
    baseline = _one(args.baseline_run, "live-extraction-manifest.json")
    for path, digest in ((args.corrections, args.corrections_sha256), (baseline, args.baseline_manifest_sha256)):
        if len(digest) != 64 or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("private evidence fingerprint mismatch")
    if len(_csv(args.corrections)) != 10:
        raise ValueError("expected ten reviewed corrections")
    return baseline


def _same_provenance(before, after):
    fields = (
        "source_fingerprint",
        "history_fingerprint",
        "reference_fingerprint",
        "schema_fingerprint",
        "definition_fingerprint",
        "pt4_version",
        "request",
    )
    return all(before.get(k) and before[k] == after.get(k) for k in fields) and all(
        manifest.get(k) == "on"
        for manifest in (before, after)
        for k in ("transaction_read_only", "default_transaction_read_only")
    )


def _private_diagnostics_supported():
    # Windows chmod does not enforce owner-only access. Require an ACL
    # implementation before allowing identity-bearing diagnostic files there.
    return os.name == "posix"


def _write_private_differences(output, bridge, fpdb, counters):
    """Persist only mismatching rows in the new private run directory."""
    if not _private_diagnostics_supported():
        raise NotImplementedError("owner-only private diagnostics unavailable")
    keyed = {r["cohort_key_hmac"]: r for r in fpdb}
    differences = []
    for row in bridge:
        key = (int(row["pt4_hand_id"]), int(row["pt4_player_id"]))
        fp = keyed[row["cohort_key_hmac"]]
        actual = (_flag(fp["street0Aggr"]), _flag(fp["street0AggrChance"]))
        native = counters[key]
        observed = (native.events, native.opportunities)
        if actual != observed:
            differences.append(
                {
                    "pt4_hand_id": key[0],
                    "pt4_player_id": key[1],
                    "fpdb_event": actual[0],
                    "fpdb_opportunity": actual[1],
                    "native_event": observed[0],
                    "native_opportunity": observed[1],
                }
            )
    private = output / "private"
    if private.is_symlink() or not private.is_dir():
        raise ValueError("private output unavailable")
    path = private / "pfr-native-differences-private.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(differences, stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-run", type=Path, required=True)
    parser.add_argument("--corrections", type=Path, required=True)
    parser.add_argument("--corrections-sha256", required=True)
    parser.add_argument("--baseline-manifest-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--private-diagnostics", action="store_true")
    args = parser.parse_args()
    if args.private_diagnostics and not _private_diagnostics_supported():
        print(json.dumps({"exit_code": 5, "status": "PRIVATE_DIAGNOSTICS_UNAVAILABLE"}))
        return 5
    if not sys.stdin.isatty():
        print(json.dumps({"exit_code": 5, "status": "INTERACTIVE_TTY_REQUIRED"}))
        return 5
    from fpdb_3_legacy.pt4_adapter import live_extract
    from tools import pt4_top20_live

    original = live_extract.extract_live_bundle
    capture = {}

    def extract(*pos, **kw):
        result = original(*pos, **kw)
        capture["projection"] = result.native_player_projection
        return result

    try:
        baseline_manifest = _check_private_evidence(args)
        with patch.object(live_extract, "extract_live_bundle", side_effect=extract):
            with contextlib.redirect_stdout(io.StringIO()):
                code = pt4_top20_live.main(["--output-dir", str(args.output_dir)])
        if code:
            print(json.dumps({"exit_code": code, "status": "LIVE_EXTRACTION_FAILED"}))
            return code
        projection = capture["projection"]
        if not projection.projection_complete or projection.transaction_read_only != "on":
            raise ValueError("unverified projection")
        if projection.default_transaction_read_only != "on":
            raise ValueError("unverified connection")
        before = json.loads(baseline_manifest.read_text())
        after = json.loads(_one(args.output_dir, "live-extraction-manifest.json").read_text())
        if not _same_provenance(before, after):
            print(json.dumps({"exit_code": 7, "status": "BASELINE_PROVENANCE_MISMATCH"}))
            return 7
        bridge = _csv(_one(args.output_dir, "live-identity-bridge-private.csv"))
        fpdb = _csv(_one(args.output_dir, "fpdb-live-keyed-private.csv"))
        counters = projection.player_hand_counters["pfr"]
        result = compare_pfr(bridge, fpdb, counters, _csv(args.corrections))
        if args.private_diagnostics:
            _write_private_differences(args.output_dir, bridge, fpdb, counters)
        result.update(
            exit_code=0,
            status="NATIVE_PFR_COMPARISON_COMPLETE",
            read_only_verified=True,
            correction_mapping="PINNED_LOCAL_REPLAY_CROSSWALK",
        )
    except Exception:
        result = {"exit_code": 6, "status": "NATIVE_PFR_COMPARISON_FAILED_NO_DETAILS"}
    print(json.dumps(result, sort_keys=True))
    return result["exit_code"]


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
