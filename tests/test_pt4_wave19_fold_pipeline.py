"""Offline integration checks for the guarded Fold comparison orchestration."""

import json
import os
from types import SimpleNamespace

import pytest

from tools import pt4_wave19_fold as fold

pytestmark = pytest.mark.skipif(os.name != "posix", reason="live replay requires private POSIX output")


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    from tools import pt4_audit_pipeline, pt4_fresh_export, pt4_live_pipeline

    fields = (
        "source_fingerprint",
        "history_fingerprint",
        "reference_fingerprint",
        "schema_fingerprint",
        "definition_fingerprint",
        "pt4_version",
        "request",
    )
    manifest = {key: "synthetic" for key in fields}
    manifest.update(transaction_read_only="on", default_transaction_read_only="on")
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(manifest))
    definition = tmp_path / "definition"
    definition.write_bytes(b"synthetic")
    monkeypatch.setattr(fold.live_extract, "_installed_definition_path", lambda: definition)
    monkeypatch.setattr(fold.live_extract, "_installed_pt4_definitions", lambda: ("hash", fold.PT4_4191_VERSION))
    monkeypatch.setattr(fold, "resolve_definition", lambda payload: None)
    calls = []
    connection = object()
    reference = [(1, 2), (1, 3)]

    def population(conn):
        assert conn is connection
        return ([1], [], reference, (), {}, {})

    def native(conn, selected, rows):
        assert conn is connection and selected == [1] and rows == reference
        calls.append("native")
        return {(1, 2): (1, 1), (1, 3): (None, 0)}

    def extract(_config, _request, output):
        output.mkdir()
        fold.live_extract._fetch_population(connection)
        (output / "live-extraction-manifest.json").write_text(json.dumps(manifest))
        return SimpleNamespace(
            histories_path=output / "histories.csv",
            reference_rows_path=output / "reference.csv",
            selected_hand_count=1,
            pt4_player_row_count=2,
        )

    def materialize(*args, **kwargs):
        calls.append("materialize")

    def import_disposable(*args):
        calls.append("import")
        return {"persisted_hands": 1, "foreign_key_violations": 0}

    def export(_database, _output, *, expected_hands):
        assert expected_hands == 1
        calls.append("export")
        return {"handsplayers_sha256": "same", "handsplayers_rows": 2, "player_export_path": "rows.csv"}

    def bridge(_reference_path, _export_path, _index, output, *, pseudonym_key):
        assert isinstance(pseudonym_key, bytes)
        calls.append("bridge")
        output.mkdir()
        (output / "live-identity-bridge-private.csv").write_text(
            "pt4_hand_id,pt4_player_id,cohort_key_hmac,player_anon\n1,2,a,p1\n1,3,b,p2\n"
        )
        (output / "fpdb-live-keyed-private.csv").write_text(
            "cohort_key_hmac,fold_to_3bet_done,fold_to_3bet_opp,position\na,1,1,S\nb,0,0,B\n"
        )
        (output / "pt4-live-keyed-private.csv").write_text("cohort_key_hmac,position\na,9\nb,8\n")

    monkeypatch.setattr(fold.live_extract, "_fetch_population", population)
    monkeypatch.setattr(fold.live_extract, "extract_live_bundle", extract)
    monkeypatch.setattr(fold, "native_fold_rows", native)
    monkeypatch.setattr(pt4_fresh_export, "materialize_pt4_histories", materialize)
    monkeypatch.setattr(pt4_audit_pipeline, "import_disposable", import_disposable)
    monkeypatch.setattr(pt4_fresh_export, "export_fresh_fpdb", export)
    monkeypatch.setattr(pt4_live_pipeline, "rebuild_disposable_hudcache", lambda _path: calls.append("cache"))
    monkeypatch.setattr(pt4_fresh_export, "build_live_identity_bridge", bridge)
    return SimpleNamespace(baseline=baseline, manifest=manifest, calls=calls, output=tmp_path / "run")


def test_pipeline_binds_snapshot_and_keeps_unknown(pipeline):
    result = fold.run(pipeline.output, object(), SimpleNamespace(seed=42), pipeline.manifest)
    assert pipeline.calls == ["native", "materialize", "import", "export", "cache", "export", "bridge"]
    assert result["player_hand_rows"] == 2
    assert result["event_matches"] == 1 and result["event_unknown"] == 1
    assert result["opportunity_matches"] == 2
    assert result["by_position"]["SB"]["event"] == {"BOTH": 1}
    assert result["by_position"]["BB"]["event"] == {"UNKNOWN": 1}
    assert (pipeline.output / "private/fold-differences-private.json").is_file()
    assert result["provenance_verified"] and not result["semantic_certification"]


def test_pipeline_rejects_provenance_change_before_import(pipeline):
    changed = dict(pipeline.manifest, history_fingerprint="changed")
    with pytest.raises(ValueError, match="provenance"):
        fold.run(pipeline.output, object(), SimpleNamespace(seed=42), changed)
    assert pipeline.calls == ["native"]
