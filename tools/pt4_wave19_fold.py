"""Bounded native Fold to PF 3Bet comparison with private disposable replay."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from unittest.mock import patch

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fpdb_3_legacy.pt4_adapter import live_extract
from fpdb_3_legacy.pt4_adapter.connection import Pt4Config, connect_pt4
from fpdb_3_legacy.pt4_adapter.native_statistics import PT4_4191_VERSION
from tools.pt4_fold_threebet_support import resolve_definition
from tools.pt4_top20_live import _read_csv


def native_fold_rows(conn, selected, reference):
    """Read fixed physical leaves in the verified extraction snapshot."""
    tx, default = live_extract._gate(conn)
    if tx.lower() != "on" or default.lower() != "on":
        raise ValueError("read-only gate unavailable")
    expected = {(int(row[0]), int(row[1])) for row in reference}
    if not expected or len(expected) != len(reference) or len(selected) > 100_000:
        raise ValueError("invalid reference population")
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'cash_hand_player_statistics' "
            "AND column_name = ANY(%s)",
            (["id_hand", "id_player", "enum_p_3bet_action", "flg_p_3bet_def_opp"],),
        )
        columns = dict(cursor.fetchall())
        if columns != {
            "id_hand": "integer",
            "id_player": "integer",
            "enum_p_3bet_action": "character",
            "flg_p_3bet_def_opp": "boolean",
        }:
            raise ValueError("unsupported native schema")
        cursor.execute(
            "SELECT id_hand, id_player, enum_p_3bet_action, flg_p_3bet_def_opp "
            "FROM public.cash_hand_player_statistics WHERE id_hand = ANY(%s) ORDER BY id_hand, id_player",
            (list(selected),),
        )
        records = cursor.fetchall()
    result = {}
    for hand, player, action, opportunity in records:
        key = (hand, player)
        if (
            not isinstance(hand, int)
            or isinstance(hand, bool)
            or not isinstance(player, int)
            or isinstance(player, bool)
            or key in result
        ):
            raise ValueError("invalid or duplicate native identity")
        if action is not None and (not isinstance(action, str) or len(action) > 1):
            raise ValueError("invalid native action")
        if opportunity is not None and not isinstance(opportunity, bool):
            raise ValueError("invalid native opportunity")
        result[key] = (
            None if action is None else int(action == "F"),
            None if opportunity is None else int(opportunity),
        )
    if set(result) != expected:
        raise ValueError("native population mismatch")
    return result


def _private_output_supported():
    return os.name == "posix"


def verified_manifest(path, digest):
    """Parse exactly the bytes whose fingerprint was verified."""
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError("baseline fingerprint mismatch")
    manifest = json.loads(payload)
    if not isinstance(manifest, dict):
        raise ValueError("invalid baseline manifest")
    return manifest


def run(output, config, request, baseline):
    """Replay the bounded cohort privately and compare its native counters."""
    from tools.pt4_audit_pipeline import import_disposable
    from tools.pt4_fresh_export import (
        _ensure_private_dir,
        build_live_identity_bridge,
        export_fresh_fpdb,
        materialize_pt4_histories,
    )
    from tools.pt4_live_pipeline import rebuild_disposable_hudcache
    from tools.pt4_wave18_native_capture import _one, _same_provenance

    if not _private_output_supported():
        raise ValueError("private output unavailable")
    definition = live_extract._installed_definition_path()
    if definition is None:
        raise ValueError("stock definition unavailable")
    resolve_definition(definition.read_bytes())
    _, version = live_extract._installed_pt4_definitions()
    if version != PT4_4191_VERSION:
        raise ValueError("unsupported installed version")
    if output.exists() or output.is_symlink():
        raise ValueError("output must be new")
    output.mkdir(mode=0o700)
    private = output / "private"
    private.mkdir(mode=0o700)
    _ensure_private_dir(output, "fold output")
    _ensure_private_dir(private, "fold private data")
    original = live_extract._fetch_population
    capture = {}

    def observe(conn, *args, **kwargs):
        result = original(conn, *args, **kwargs)
        capture["rows"] = native_fold_rows(conn, result[0], result[2])
        return result

    with (
        patch.object(live_extract, "_fetch_population", side_effect=observe),
        patch.object(live_extract, "connect_pt4", side_effect=lambda config: connect_pt4(config, connect_timeout=10)),
    ):
        extraction = live_extract.extract_live_bundle(config, request, private / "pt4")
    before = baseline
    after = json.loads(_one(private, "live-extraction-manifest.json").read_text())
    if not _same_provenance(before, after):
        raise ValueError("baseline provenance mismatch")
    key = secrets.token_bytes(32)
    index = private / "source-index.csv"
    materialize_pt4_histories(
        Path(extraction.histories_path), private / "histories", index_path=index, pseudonym_key=key
    )
    imported = import_disposable(private / "histories", private / "fresh", "auto", "shuffle", request.seed)
    if imported["persisted_hands"] != extraction.selected_hand_count or imported["foreign_key_violations"]:
        raise ValueError("fresh import mismatch")
    database = private / "fresh/fpdb.sqlite3"
    first = export_fresh_fpdb(database, private / "before", expected_hands=extraction.selected_hand_count)
    rebuild_disposable_hudcache(database)
    second = export_fresh_fpdb(database, private / "after", expected_hands=extraction.selected_hand_count)
    if (
        first["handsplayers_sha256"] != second["handsplayers_sha256"]
        or second["handsplayers_rows"] != extraction.pt4_player_row_count
    ):
        raise ValueError("cache or cohort mismatch")
    bridge = private / "bridge"
    build_live_identity_bridge(
        Path(extraction.reference_rows_path),
        private / "after" / second["player_export_path"],
        index,
        bridge,
        pseudonym_key=key,
    )
    result = compare_bridge(bridge, private, capture["rows"])
    result.update(
        exit_code=0,
        status="NATIVE_FOLD_COMPARISON_COMPLETE",
        read_only_verified=True,
        provenance_verified=True,
        semantic_certification=False,
        selected_hand_count=extraction.selected_hand_count,
    )
    return result


def compare_bridge(bridge, private, native):
    bridge_rows = _read_csv(bridge / "live-identity-bridge-private.csv")
    fpdb_rows = _read_csv(bridge / "fpdb-live-keyed-private.csv")
    pt4_rows = _read_csv(bridge / "pt4-live-keyed-private.csv")
    result = compare_fold(bridge_rows, fpdb_rows, native)
    diagnostics, differences = fold_diagnostics(bridge_rows, fpdb_rows, pt4_rows, native)
    write_private_differences(private, diagnostics.pop("by_player"), differences)
    result["by_position"] = diagnostics["by_position"]
    result["difference_classification"] = diagnostics["difference_classification"]
    return result


def compare_fold(bridge, fpdb, native):
    """Compare counters without turning missing values into zero."""
    fp = {}
    for row in fpdb:
        token = row["cohort_key_hmac"]
        if not token or token in fp:
            raise ValueError("invalid FPDB identity")
        fp[token] = row
    observed, tokens = set(), set()
    result = {
        "player_hand_rows": 0,
        "event_matches": 0,
        "event_mismatches": 0,
        "event_unknown": 0,
        "opportunity_matches": 0,
        "opportunity_mismatches": 0,
        "opportunity_unknown": 0,
        "native_events": 0,
        "native_opportunities": 0,
        "fpdb_events": 0,
        "fpdb_opportunities": 0,
        "native_events_without_opportunity": 0,
    }
    for row in bridge:
        key = (int(row["pt4_hand_id"]), int(row["pt4_player_id"]))
        token = row["cohort_key_hmac"]
        if key in observed or token in tokens or key not in native or token not in fp:
            raise ValueError("unmatched or duplicate identity")
        observed.add(key)
        tokens.add(token)
        values = (fp[token]["fold_to_3bet_done"], fp[token]["fold_to_3bet_opp"])
        if any(value not in ("", "0", "1") for value in values):
            raise ValueError("invalid FPDB counter")
        for index, name in enumerate(("event", "opportunity")):
            value = None if values[index] == "" else int(values[index])
            actual = native[key][index]
            plural = "events" if index == 0 else "opportunities"
            if actual is not None:
                result["native_" + plural] += actual
            if value is not None:
                result["fpdb_" + plural] += value
            suffix = "unknown" if actual is None or value is None else "matches" if actual == value else "mismatches"
            result[name + "_" + suffix] += 1
        result["native_events_without_opportunity"] += int(native[key] == (1, 0))
        result["player_hand_rows"] += 1
    if not observed or observed != set(native) or tokens != set(fp):
        raise ValueError("incomplete comparison")
    return result


def write_private_differences(private, players, differences):
    """Write only to a new file within the already verified private directory."""
    fd = os.open(private / "fold-differences-private.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump({"by_player": players, "differences": differences}, stream, sort_keys=True)


def difference_direction(actual, value):
    if actual is None or value is None:
        return "UNKNOWN"
    if actual == value:
        return "BOTH" if actual else "NEITHER"
    return "PT4_ONLY" if actual else "FPDB_ONLY"


def index_diagnostic_rows(rows):
    result = {}
    for row in rows:
        token = row["cohort_key_hmac"]
        if not token or token in result:
            raise ValueError("invalid diagnostic identity")
        result[token] = row
    return result


def fold_diagnostics(bridge, fpdb, pt4, native):
    """Classify observed counter differences at player-hand grain.

    The native leaves do not identify individual betting decisions. Classification
    here describes the direction of a difference and leaves its cause unresolved.
    """
    from tools.pt4_top20_live import _position

    # Reuse the strict identity and counter validation before producing diagnostics.
    compare_fold(bridge, fpdb, native)

    fp, native_rows = index_diagnostic_rows(fpdb), index_diagnostic_rows(pt4)
    if set(fp) != set(native_rows):
        raise ValueError("incomplete diagnostic positions")
    positions, players, classes, differences = {}, {}, {}, []
    for row in sorted(bridge, key=lambda item: item["cohort_key_hmac"]):
        token = row["cohort_key_hmac"]
        key = (int(row["pt4_hand_id"]), int(row["pt4_player_id"]))
        position = _position(native_rows[token].get("position", ""), fp[token].get("position", ""))
        player = row["player_anon"]
        if not player:
            raise ValueError("missing anonymous player")
        for group, label in ((positions, position), (players, player)):
            bucket = group.setdefault(label, {"player_hand_rows": 0, "event": {}, "opportunity": {}})
            bucket["player_hand_rows"] += 1
        for index, field in enumerate(("fold_to_3bet_done", "fold_to_3bet_opp")):
            metric = ("event", "opportunity")[index]
            raw = fp[token][field]
            actual = native[key][index]
            value = None if raw == "" else int(raw)
            direction = difference_direction(actual, value)
            for bucket in (positions[position], players[player]):
                counts = bucket[metric]
                counts[direction] = counts.get(direction, 0) + 1
            if direction not in ("BOTH", "NEITHER"):
                category = metric + "_" + direction
                classes[category] = classes.get(category, 0) + 1
                differences.append(
                    {
                        "cohort_key_hmac": token,
                        "player_anon": player,
                        "position": position,
                        "metric": metric,
                        "direction": direction,
                        "native": actual,
                        "fpdb": value,
                        "cause": "UNRESOLVED",
                    }
                )
    return {"by_position": positions, "by_player": players, "difference_classification": classes}, differences


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--baseline-manifest", type=Path, required=True)
    parser.add_argument("--baseline-sha256", required=True)
    args = parser.parse_args(argv)
    if not sys.stdin.isatty():
        print(json.dumps({"exit_code": 5, "status": "INTERACTIVE_TTY_REQUIRED"}))
        return 5
    try:
        baseline = verified_manifest(args.baseline_manifest, args.baseline_sha256)
        password = getpass.getpass("PokerTracker 4 PostgreSQL password: ")
        if not password:
            raise ValueError("password not supplied")
        config = Pt4Config(
            host=os.environ.get("PT4_HOST", "localhost"),
            port=int(os.environ.get("PT4_PORT", "5432")),
            user=os.environ.get("PT4_USER", "postgres"),
            password=password,
            database=os.environ.get("PT4_DATABASE", "PT4 DB"),
        )
        request = live_extract.LiveExtractRequest(limit=1182, seed=20261222, metrics=("vpip", "pfr", "3bet"))
        os.umask(0o077)
        with (
            open(os.devnull, "w", encoding="utf-8") as sink,
            contextlib.redirect_stdout(sink),
            contextlib.redirect_stderr(sink),
        ):
            result = run(args.output_dir, config, request, baseline)
    except Exception:
        result = {"exit_code": 6, "status": "NATIVE_FOLD_COMPARISON_FAILED_NO_DETAILS"}
    print(json.dumps(result, sort_keys=True))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
