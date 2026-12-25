from types import SimpleNamespace

import pytest

from tools.pt4_wave18_native_capture import compare_pfr


def test_native_pfr_exact_identity_and_unknown_rejection():
    bridge = [{"pt4_hand_id": "1", "pt4_player_id": "2", "cohort_key_hmac": "x"}]
    fpdb = [{"cohort_key_hmac": "x", "street0Aggr": "0", "street0AggrChance": "0"}]
    native = {(1, 2): SimpleNamespace(events=0, opportunities=1)}
    result = compare_pfr(bridge, fpdb, native, bridge, expected_corrections=1)
    assert result["native_opportunity_mismatches"] == 1
    assert result["corrections_native_opportunity_matches_after"] == 0
    assert result["legal_certification"] is False
    with pytest.raises(ValueError):
        compare_pfr(bridge * 2, fpdb, native, bridge)
    with pytest.raises(ValueError):
        compare_pfr(bridge, [{**fpdb[0], "street0Aggr": ""}], native, bridge)
    with pytest.raises(ValueError):
        compare_pfr(bridge, fpdb, {}, bridge, expected_corrections=1)
    with pytest.raises(ValueError):
        compare_pfr(bridge, fpdb, native, [])


def test_provenance_requires_nonempty_matching_read_only_evidence():
    from tools.pt4_wave18_native_capture import _same_provenance

    manifest = dict.fromkeys(
        (
            "source_fingerprint",
            "history_fingerprint",
            "reference_fingerprint",
            "schema_fingerprint",
            "definition_fingerprint",
            "pt4_version",
            "request",
        ),
        "example",
    )
    manifest.update(transaction_read_only="on", default_transaction_read_only="on")
    assert _same_provenance(manifest, manifest)
    assert not _same_provenance({}, {})
    assert not _same_provenance(manifest, {**manifest, "transaction_read_only": "off"})
    assert not _same_provenance(manifest, {**manifest, "source_fingerprint": ""})


def test_private_diagnostics_are_exclusive_and_only_include_differences(tmp_path):
    import json

    from tools.pt4_wave18_native_capture import _private_diagnostics_supported, _write_private_differences

    (tmp_path / "private").mkdir()
    bridge = [{"pt4_hand_id": "1", "pt4_player_id": "2", "cohort_key_hmac": "x"}]
    fpdb = [{"cohort_key_hmac": "x", "street0Aggr": "0", "street0AggrChance": "0"}]
    native = {(1, 2): SimpleNamespace(events=0, opportunities=1)}
    if not _private_diagnostics_supported():
        with pytest.raises(NotImplementedError):
            _write_private_differences(tmp_path, bridge, fpdb, native)
        assert not list((tmp_path / "private").iterdir())
        return
    _write_private_differences(tmp_path, bridge, fpdb, native)
    path = tmp_path / "private/pfr-native-differences-private.json"
    assert len(json.loads(path.read_text())) == 1
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        _write_private_differences(tmp_path, bridge, fpdb, native)


def test_private_diagnostics_fail_closed_without_owner_only_permissions(tmp_path, monkeypatch):
    from tools import pt4_wave18_native_capture as capture

    monkeypatch.setattr(capture, "_private_diagnostics_supported", lambda: False)
    with pytest.raises(NotImplementedError):
        capture._write_private_differences(tmp_path, [], [], {})
    assert not list(tmp_path.iterdir())
