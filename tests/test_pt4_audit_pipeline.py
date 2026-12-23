"""Synthetic tests for offline PT4 audit orchestration; no database required."""

import csv
import io
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tools.pt4_audit_pipeline import (
    AuditPipelineError,
    _run_import_files,
    assess_import_accounting,
    definitions,
    discover,
    doctor,
    extract_snapshot,
    investigate,
    main,
    reconcile,
    regression,
    run_snapshot,
)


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


def test_source_inventories_reject_symlinks_outside_the_corpus(tmp_path):
    from tools.pt4_audit_pipeline import source_inventory_digest

    source, outside = tmp_path / "source", tmp_path / "private.hh"
    source.mkdir()
    (source / "inside.hh").write_text("inside", encoding="utf-8")
    outside.write_text("outside", encoding="utf-8")
    (source / "linked.hh").symlink_to(outside)

    manifest = discover(source, tmp_path / "manifest.json", [".hh"])
    count, _digest = source_inventory_digest(source)

    assert manifest["file_count"] == count == 1


def test_discover_rejects_manifest_alias_before_overwriting_source_file(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    item = source / "one.txt"
    item.write_text("source history", encoding="utf-8")

    with pytest.raises(AuditPipelineError, match="manifest output must be separate"):
        discover(source, item, [".txt"])
    assert item.read_text(encoding="utf-8") == "source history"


def test_definitions_rejects_provenance_alias_before_overwriting_input(tmp_path):
    input_csv = tmp_path / "definitions.csv.provenance.json"
    original = "category,label,native_value_expression,referenced_pt4_columns\ncat,label,value,column\n"
    input_csv.write_text(original, encoding="utf-8")

    with pytest.raises(AuditPipelineError, match="definitions output must be separate"):
        definitions(input_csv, tmp_path / "definitions.csv")
    assert input_csv.read_text(encoding="utf-8") == original


def test_investigate_rejects_output_alias_before_overwriting_ledger(tmp_path):
    ledger = tmp_path / "ledger.csv"
    original = "root_cause,actual_action,independent_legal_opportunity\nshort all-in,fold,true\n"
    ledger.write_text(original, encoding="utf-8")

    with pytest.raises(AuditPipelineError, match="investigate output must be separate"):
        investigate(ledger, ledger)
    assert ledger.read_text(encoding="utf-8") == original


def test_disposable_import_disables_sync_and_closes_importer_on_error(tmp_path, monkeypatch):  # noqa: C901
    import sqlite3

    from tools.pt4_audit_pipeline import import_disposable

    source = tmp_path / "source"
    source.mkdir()
    (source / "one.txt").write_text("synthetic", encoding="utf-8")
    observed = {"closed": False}

    class FakeConfig:
        def __init__(self, file):
            self.file = file

        def get_db_parameters(self):
            return {"db-local-first": "1"}

        def get_server_db_parameters(self):
            return {"db-host": "private-host"}

    class FakeDatabase:
        def __init__(self, config):
            self.path = config.get_db_parameters()["db-databaseName"]

        def recreate_tables(self):
            with sqlite3.connect(self.path) as connection:
                connection.executescript(
                    "CREATE TABLE Hands (id INTEGER);"
                    "CREATE TABLE HandsPlayers (id INTEGER);"
                    "CREATE TABLE Files (id INTEGER);"
                )

    class FakeImporter:
        def __init__(self, **_kwargs):
            config = _kwargs["config"]
            assert config.get_db_parameters()["db-local-first"] == "0"
            assert config.get_server_db_parameters() == {}
            self._local_first_sync = None
            self.database = FakeDatabase(config)
            setattr(self, "setCallHud", self.set_call_hud)
            setattr(self, "addImportFile", self.add_import_file)
            setattr(self, "runImport", self.run_import)
            setattr(self, "close", self.close_importer)

        @staticmethod
        def set_call_hud(value):
            assert value is False

        @staticmethod
        def add_import_file(*_args):
            return None

        @staticmethod
        def run_import():
            fail_import()

        @staticmethod
        def close_importer():
            observed.update(closed=True)

        def set_progress_callbacks(self, start, update, end):
            assert all(callable(callback) for callback in (start, update, end))

    def fail_import():
        raise RuntimeError("synthetic importer failure")

    configuration_module = ModuleType("fpdb_3_legacy.Configuration")
    importer_module = ModuleType("fpdb_3_legacy.Importer")
    configuration_module.Config = FakeConfig
    importer_module.Importer = FakeImporter
    monkeypatch.setitem(sys.modules, "fpdb_3_legacy.Configuration", configuration_module)
    monkeypatch.setitem(sys.modules, "fpdb_3_legacy.Importer", importer_module)

    with pytest.raises(RuntimeError, match="synthetic importer failure"):
        import_disposable(source, tmp_path / "disposable", "auto", "original", 1)

    assert observed["closed"] is True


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


@pytest.mark.parametrize("filename", ["pt4-reconciled.csv", "fpdb-reconciled.csv", "reconcile-summary.json"])
def test_reconcile_rejects_output_aliases_before_overwriting_inputs(tmp_path, filename):
    output = tmp_path / "out"
    output.mkdir()
    pt4 = output / filename
    fpdb = tmp_path / "fpdb.csv"
    bridge = tmp_path / "bridge.csv"
    original = "cohort_key_hmac,flg_p_3bet\nk1,1\n"
    pt4.write_text(original, encoding="utf-8")
    _write_csv(fpdb, [{"hand_anon": "h1", "player_anon": "p1"}])
    _write_csv(bridge, [{"cohort_key_hmac": "k1", "hand_anon": "h1", "player_anon": "p1"}])

    with pytest.raises(AuditPipelineError, match="output must be separate"):
        reconcile(pt4, fpdb, bridge, output)
    assert pt4.read_text(encoding="utf-8") == original


def test_import_files_reports_rejected_inputs():
    class FakeImporter:
        def __init__(self):
            setattr(self, "addImportFile", self.add_import_file)
            setattr(self, "runImport", self.run_import)

        def add_import_file(self, path, _site):
            return Path(path).name == "accepted.txt"

        def run_import(self):
            return [0, 0, 0, 1, 0]

    counters, rejected = _run_import_files(FakeImporter(), [Path("accepted.txt"), Path("rejected.txt")], "auto")

    assert counters == [0, 0, 0, 1, 0]
    assert rejected == 1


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


@pytest.mark.parametrize("alias_kind", ["primary", "provenance"])
def test_extract_rejects_output_aliases_before_overwriting_snapshot(tmp_path, alias_kind):
    output = tmp_path / "snapshot.csv"
    snapshot = output if alias_kind == "primary" else output.with_suffix(".csv.provenance.json")
    snapshot.write_text("hand_anon,player_anon,counter\nh1,p1,1\n", encoding="utf-8")
    original = snapshot.read_bytes()

    with pytest.raises(AuditPipelineError, match="output must be separate"):
        extract_snapshot(snapshot, output)
    assert snapshot.read_bytes() == original


def test_import_return_counters_cannot_override_persisted_table_counts():
    result = assess_import_accounting([0, 859, 0, 0, 0], persisted_hands=859)

    assert result["return_vs_persisted_mismatch"] is True


def test_import_accounting_does_not_compare_hand_counts_to_file_counts():
    result = assess_import_accounting([2, 0, 0, 0, 0], persisted_hands=2)

    assert result["return_vs_persisted_mismatch"] is False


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


@pytest.mark.parametrize("output_format", ["csv", "markdown"])
def test_run_snapshot_records_join_counts_for_every_format(tmp_path, output_format):
    pt4, fpdb, bridge = (tmp_path / name for name in ("pt4.csv", "fpdb.csv", "bridge.csv"))
    _write_csv(pt4, [{"cohort_key_hmac": "k1", "flg_p_3bet": "1", "flg_p_3bet_opp": "1"}])
    _write_csv(fpdb, [{"cohort_key_hmac": "k1", "fpdb_3BDone": "1", "fpdb_3BChance": "1"}])
    _write_csv(bridge, [{"cohort_key_hmac": "k1", "hand_anon": "h1", "player_anon": "p1"}])
    output = tmp_path / "run"

    provenance = run_snapshot(pt4, fpdb, bridge, output, "three_bet", output_format)

    assert provenance["comparison_rows"] == 1
    assert provenance["join_finding_count"] == 0
    assert provenance["stages"]["compare"] == "completed"
    assert (output / f"comparison.{output_format}").is_file()


def test_run_snapshot_rejects_output_path_that_aliases_an_input(tmp_path):
    pt4, fpdb, bridge = (tmp_path / name for name in ("pt4.csv", "fpdb.csv", "bridge.csv"))
    _write_csv(pt4, [{"cohort_key_hmac": "k1", "flg_p_3bet": "1"}])
    _write_csv(fpdb, [{"cohort_key_hmac": "k1", "fpdb_3BDone": "1"}])
    _write_csv(bridge, [{"cohort_key_hmac": "k1", "hand_anon": "h1", "player_anon": "p1"}])
    output = tmp_path / "run"
    output.mkdir()
    expected = output / "pt4-snapshot.csv"
    pt4.replace(expected)
    before = expected.read_bytes()

    with pytest.raises(AuditPipelineError, match="output must be separate"):
        run_snapshot(expected, fpdb, bridge, output, "three_bet", "json")

    assert expected.read_bytes() == before


def test_run_snapshot_rejects_provenance_sidecar_that_aliases_an_input(tmp_path):
    output = tmp_path / "run"
    output.mkdir()
    pt4 = output / "pt4-snapshot.csv.provenance.json"
    fpdb, bridge = tmp_path / "fpdb.csv", tmp_path / "bridge.csv"
    _write_csv(pt4, [{"hand_anon": "h1", "player_anon": "p1"}])
    _write_csv(fpdb, [{"hand_anon": "h1", "player_anon": "p1"}])
    _write_csv(bridge, [{"cohort_key_hmac": "k1", "hand_anon": "h1", "player_anon": "p1"}])
    before = pt4.read_bytes()

    with pytest.raises(AuditPipelineError, match="output must be separate"):
        run_snapshot(pt4, fpdb, bridge, output, "three_bet", "json")

    assert pt4.read_bytes() == before


def test_direct_live_run_without_tty_fails_before_output_creation(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    output = tmp_path / "live-run"

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "run",
                "--live",
                "--output-dir",
                str(output),
                "--limit",
                "1",
                "--sites",
                "PokerStars",
                "--metrics",
                "vpip",
            ]
        )

    assert exc.value.code == 5
    assert "local interactive terminal" in capsys.readouterr().err
    assert not output.exists()


def test_doctor_reports_exact_missing_component_without_traceback(monkeypatch):
    def fake_import(module_name):
        if module_name == "tools.pt4_live_pipeline":
            raise ModuleNotFoundError("No module named 'tools'", name="tools")
        return object()

    monkeypatch.setattr("tools.pt4_audit_pipeline.importlib.import_module", fake_import)

    result = doctor(["tools.pt4_live_pipeline"])

    assert result["status"] == "blocked"
    assert result["modules"] == [
        {
            "module": "tools.pt4_live_pipeline",
            "status": "SCRIPT_MODULE_PATH_ERROR",
            "missing_module": "tools",
            "remediation": "Run from the FPDB-3 checkout root using `uv run python -m tools.pt4_audit_pipeline doctor`.",
        }
    ]


def test_regression_detects_counter_drift_without_emitting_keys(tmp_path):
    first, second, output = tmp_path / "first.csv", tmp_path / "second.csv", tmp_path / "report.json"
    _write_csv(first, [{"hand_anon": "h1", "player_anon": "p1", "counter": "1"}])
    _write_csv(second, [{"hand_anon": "h1", "player_anon": "p1", "counter": "0"}])

    report = regression([first, second], ["counter"], output)

    assert report["status"] == "drift"
    assert report["snapshots"][1]["changed_counter_rows_vs_first"] == 1
    assert report["identity_keys_emitted"] is False
    assert "h1" not in output.read_text(encoding="utf-8")


def test_regression_rejects_empty_counter_selection(tmp_path):
    first, second = tmp_path / "first.csv", tmp_path / "second.csv"
    _write_csv(first, [{"hand_anon": "h1", "player_anon": "p1", "counter": "1"}])
    _write_csv(second, [{"hand_anon": "h1", "player_anon": "p1", "counter": "2"}])

    with pytest.raises(AuditPipelineError, match="at least one counter field"):
        regression([first, second], ["", "  "], tmp_path / "report.json")


def test_regression_rejects_output_alias_before_overwriting_snapshot(tmp_path):
    first, second = tmp_path / "first.csv", tmp_path / "second.csv"
    _write_csv(first, [{"hand_anon": "h1", "player_anon": "p1", "counter": "1"}])
    _write_csv(second, [{"hand_anon": "h1", "player_anon": "p1", "counter": "1"}])
    original = first.read_bytes()

    with pytest.raises(AuditPipelineError, match="output must be separate"):
        regression([first, second], ["counter"], first)
    assert first.read_bytes() == original


def test_investigate_buckets_free_text_legal_opportunity_values(tmp_path):
    source, output = tmp_path / "ledger.csv", tmp_path / "summary.json"
    _write_csv(
        source,
        [
            {"root_cause": "misc", "actual_action": "raise", "independent_legal_opportunity": "True"},
            {"root_cause": "misc", "actual_action": "raise", "independent_legal_opportunity": "private note"},
        ],
    )

    result = investigate(source, output)

    assert result["independent_legal_counts"] == {"OTHER": 1, "TRUE": 1}
    assert "private note" not in output.read_text(encoding="utf-8")
