"""Synthetic tests for offline PT4 audit orchestration; no database required."""

import csv
import json

import pytest

from tools.pt4_audit_pipeline import AuditPipelineError, assess_import_accounting, discover, main, reconcile, regression, run_snapshot


def _write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_discover_manifest_is_content_addressed_and_contains_no_paths(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "sensitive-player-name.txt").write_text("hand text", encoding="utf-8")
    (source / "ignored.bin").write_bytes(b"not a history")
    output = tmp_path / "manifest.json"

    result = discover(source, output, [".txt"])

    assert result["file_count"] == 1
    assert result["source_paths_emitted"] is False
    serialized = output.read_text(encoding="utf-8")
    assert "sensitive-player-name" not in serialized
    assert len(result["files"][0]["sha256"]) == 64


def test_reconcile_joins_hmac_to_unique_anonymous_keys(tmp_path):
    pt4 = tmp_path / "pt4.csv"
    fpdb = tmp_path / "fpdb.csv"
    bridge = tmp_path / "bridge.csv"
    _write_csv(pt4, [{"cohort_key_hmac": "k1", "flg_p_3bet": "1", "flg_p_3bet_opp": "1"}])
    _write_csv(
        fpdb,
        [{"cohort_key_hmac": "k1", "fpdb_3BDone": "1", "fpdb_3BChance": "1"}],
    )
    _write_csv(bridge, [{"cohort_key_hmac": "k1", "hand_anon": "h1", "player_anon": "p1"}])
    output = tmp_path / "reconciled"

    result = reconcile(pt4, fpdb, bridge, output)

    assert result["pt4_rows_with_bridge"] == result["fpdb_rows_with_bridge"] == 1
    with (output / "fpdb-reconciled.csv").open(encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["hand_anon"] == "h1"
    assert row["street0_3BDone"] == row["street0_3BChance"] == "1"


def test_reconcile_rejects_non_one_to_one_bridge(tmp_path):
    pt4 = tmp_path / "pt4.csv"
    fpdb = tmp_path / "fpdb.csv"
    bridge = tmp_path / "bridge.csv"
    _write_csv(pt4, [{"cohort_key_hmac": "k1", "flg_p_3bet": "1"}])
    _write_csv(fpdb, [{"hand_anon": "h1", "player_anon": "p1"}])
    _write_csv(
        bridge,
        [
            {"cohort_key_hmac": "k1", "hand_anon": "h1", "player_anon": "p1"},
            {"cohort_key_hmac": "k2", "hand_anon": "h1", "player_anon": "p1"},
        ],
    )

    try:
        reconcile(pt4, fpdb, bridge, tmp_path / "out")
    except ValueError as exc:
        assert "not one-to-one" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("duplicate anonymous identity was accepted")


def test_unknown_hmac_cannot_be_accepted_as_a_verified_comparison(tmp_path):
    pt4 = tmp_path / "pt4.csv"
    fpdb = tmp_path / "fpdb.csv"
    bridge = tmp_path / "bridge.csv"
    _write_csv(pt4, [{"cohort_key_hmac": "unknown", "flg_p_3bet": "1", "flg_p_3bet_opp": "1"}])
    _write_csv(fpdb, [{"cohort_key_hmac": "known", "fpdb_3BDone": "1", "fpdb_3BChance": "1"}])
    _write_csv(bridge, [{"cohort_key_hmac": "known", "hand_anon": "h1", "player_anon": "p1"}])

    with pytest.raises(AuditPipelineError, match="identity reconciliation is incomplete"):
        run_snapshot(pt4, fpdb, bridge, tmp_path / "run", "three_bet", "json")
    assert not (tmp_path / "run" / "comparison.json").exists()


def test_live_extraction_fails_closed_without_using_a_connection(tmp_path, capsys):
    snapshot = tmp_path / "snapshot.csv"
    snapshot.write_text("cohort_key_hmac\nk\n", encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(["extract", "--snapshot", str(snapshot), "--output-csv", str(tmp_path / "out.csv"), "--live"])
    assert error.value.code == 2
    assert "live PT4 extraction is blocked" in capsys.readouterr().err


def test_import_return_counters_cannot_override_persisted_table_counts():
    result = assess_import_accounting([0, 859, 0, 0, 0], input_files=859, persisted_hands=859)

    assert result["return_vs_persisted_mismatch"] is True
    assert result["counter_partition_mismatch"] is False


def test_run_snapshot_labels_old_snapshot_and_comparator_result(tmp_path):
    pt4 = tmp_path / "pt4.csv"
    fpdb = tmp_path / "fpdb.csv"
    bridge = tmp_path / "bridge.csv"
    _write_csv(
        pt4,
        [{"cohort_key_hmac": "k1", "flg_p_3bet": "1", "flg_p_3bet_opp": "1"}],
    )
    _write_csv(
        fpdb,
        [{"cohort_key_hmac": "k1", "fpdb_3BDone": "1", "fpdb_3BChance": "1"}],
    )
    _write_csv(bridge, [{"cohort_key_hmac": "k1", "hand_anon": "h1", "player_anon": "p1"}])
    output = tmp_path / "run"

    provenance = run_snapshot(pt4, fpdb, bridge, output, "three_bet", "json")

    assert provenance["mode"] == "offline_snapshot"
    assert provenance["live_pt4_query"] is False
    assert provenance["fresh_fpdb_import"] is False
    assert provenance["stages"]["extract"] == "preexisting-sanitized-snapshot"
    assert provenance["stages"]["import"].startswith("not_run")
    comparison = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
    assert comparison["comparisons"][0]["event_status"] == "VERIFIED_MATCH"
    assert comparison["comparisons"][0]["opportunity_status"] == "VERIFIED_MATCH"
    # The comparator's default semantic compatibility remains conservative;
    # row equality does not silently promote the global definition claim.
    assert comparison["comparisons"][0]["verdict"] == "PARTIALLY_COMPARABLE"


def test_regression_detects_counter_drift_without_emitting_keys(tmp_path):
    first, second, output = tmp_path / "first.csv", tmp_path / "second.csv", tmp_path / "report.json"
    _write_csv(first, [{"hand_anon": "h1", "player_anon": "p1", "counter": "1"}])
    _write_csv(second, [{"hand_anon": "h1", "player_anon": "p1", "counter": "0"}])

    report = regression([first, second], ["counter"], output)

    assert report["status"] == "drift"
    assert report["snapshots"][1]["changed_counter_rows_vs_first"] == 1
    assert report["identity_keys_emitted"] is False
    assert "h1" not in output.read_text(encoding="utf-8")
