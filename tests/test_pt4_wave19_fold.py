import os
from unittest.mock import MagicMock

import pytest

from tools.pt4_wave19_fold import compare_fold, native_fold_rows


def fixture():
    bridge = [
        {"pt4_hand_id": "1", "pt4_player_id": "2", "cohort_key_hmac": "a"},
        {"pt4_hand_id": "1", "pt4_player_id": "3", "cohort_key_hmac": "b"},
    ]
    fpdb = [
        {"cohort_key_hmac": "a", "fold_to_3bet_done": "1", "fold_to_3bet_opp": "1"},
        {"cohort_key_hmac": "b", "fold_to_3bet_done": "0", "fold_to_3bet_opp": "0"},
    ]
    return bridge, fpdb, {(1, 2): (1, 0), (1, 3): (None, None)}


def test_unknown_and_independent_counters():
    result = compare_fold(*fixture())
    assert result["event_matches"] == 1
    assert result["event_unknown"] == 1
    assert result["opportunity_mismatches"] == 1
    assert result["opportunity_unknown"] == 1
    assert result["native_events_without_opportunity"] == 1


def test_order_independent():
    bridge, fpdb, native = fixture()
    assert compare_fold(bridge, fpdb, native) == compare_fold(bridge[::-1], fpdb[::-1], native)


def test_duplicate_and_missing_rejected():
    bridge, fpdb, native = fixture()
    with pytest.raises(ValueError):
        compare_fold(bridge + bridge[:1], fpdb, native)
    with pytest.raises(ValueError):
        compare_fold(bridge, fpdb, {(1, 2): (1, 0)})


def test_native_rows_require_read_only(monkeypatch):
    monkeypatch.setattr("tools.pt4_wave19_fold.live_extract._gate", lambda conn: ("off", "on"))
    conn = MagicMock()
    with pytest.raises(ValueError, match="read-only"):
        native_fold_rows(conn, [1], [(1, 2)])
    conn.cursor.assert_not_called()


def test_private_output_is_required_before_extraction(monkeypatch, tmp_path):
    from tools.pt4_wave19_fold import run

    monkeypatch.setattr("tools.pt4_wave19_fold._private_output_supported", lambda: False)
    with pytest.raises(ValueError, match="private output"):
        run(tmp_path / "output", None, None, None)
    assert not (tmp_path / "output").exists()


def test_verified_manifest_uses_the_hashed_bytes(tmp_path):
    import hashlib

    from tools.pt4_wave19_fold import verified_manifest

    path = tmp_path / "manifest.json"
    payload = b'{"value": "original"}'
    path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    verified = verified_manifest(path, digest)
    path.write_text('{"value": "changed"}')
    assert verified == {"value": "original"}
    with pytest.raises(ValueError, match="fingerprint"):
        verified_manifest(path, digest)


def test_native_rows_require_exact_schema_and_population(monkeypatch):
    monkeypatch.setattr("tools.pt4_wave19_fold.live_extract._gate", lambda conn: ("on", "on"))
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    columns = [
        ("id_hand", "integer"),
        ("id_player", "integer"),
        ("enum_p_3bet_action", "character"),
        ("flg_p_3bet_def_opp", "boolean"),
    ]
    cursor.fetchall.side_effect = [columns, [(1, 2, "F", True), (1, 3, None, False), (1, 4, "C", None)]]
    assert native_fold_rows(conn, [1], [(1, 2), (1, 3), (1, 4)]) == {
        (1, 2): (1, 1),
        (1, 3): (None, 0),
        (1, 4): (0, None),
    }
    assert cursor.execute.call_args.args[1] == ([1],)
    cursor.fetchall.side_effect = [columns, [(1, 2, "F", True), (1, 2, "F", True)]]
    with pytest.raises(ValueError, match="duplicate"):
        native_fold_rows(conn, [1], [(1, 2)])
    cursor.fetchall.side_effect = [columns[:-1]]
    with pytest.raises(ValueError, match="schema"):
        native_fold_rows(conn, [1], [(1, 2)])
    cursor.fetchall.side_effect = [columns, [(1, 2, "F", True)]]
    with pytest.raises(ValueError, match="population"):
        native_fold_rows(conn, [1], [(1, 2), (1, 3)])
    cursor.fetchall.side_effect = [columns, [(True, 2, "F", True)]]
    with pytest.raises(ValueError, match="identity"):
        native_fold_rows(conn, [1], [(1, 2)])


def test_diagnostics_preserve_direction_unknown_and_blinds():
    from tools.pt4_wave19_fold import fold_diagnostics

    bridge, fpdb, native = fixture()
    bridge[0]["player_anon"], bridge[1]["player_anon"] = "p1", "p2"
    fpdb[0]["position"], fpdb[1]["position"] = "S", "B"
    pt4 = [{"cohort_key_hmac": "a", "position": "9"}, {"cohort_key_hmac": "b", "position": "8"}]
    result, differences = fold_diagnostics(bridge, fpdb, pt4, native)
    assert result["by_position"]["SB"]["event"] == {"BOTH": 1}
    assert result["by_position"]["SB"]["opportunity"] == {"FPDB_ONLY": 1}
    assert result["by_position"]["BB"]["event"] == {"UNKNOWN": 1}
    assert result["by_player"]["p2"]["player_hand_rows"] == 1
    assert result["difference_classification"] == {
        "opportunity_FPDB_ONLY": 1,
        "event_UNKNOWN": 1,
        "opportunity_UNKNOWN": 1,
    }
    assert all(row["cause"] == "UNRESOLVED" for row in differences)
    assert fold_diagnostics(bridge[::-1], fpdb[::-1], pt4[::-1], native) == (result, differences)


def test_diagnostics_reject_duplicate_position_rows():
    from tools.pt4_wave19_fold import fold_diagnostics

    bridge, fpdb, native = fixture()
    with pytest.raises(ValueError, match="identity"):
        fold_diagnostics(bridge, fpdb, [{"cohort_key_hmac": "a"}] * 2, native)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission guarantees")
def test_private_differences_are_exclusive_and_restricted(tmp_path):
    import os
    import stat

    from tools.pt4_wave19_fold import write_private_differences

    write_private_differences(tmp_path, {"p1": {}}, [{"direction": "FPDB_ONLY"}])
    path = tmp_path / "fold-differences-private.json"
    assert stat.S_IMODE(os.stat(path).st_mode) & 0o077 == 0
    with pytest.raises(FileExistsError):
        write_private_differences(tmp_path, {}, [])


@pytest.mark.parametrize(
    ("native", "fpdb", "direction"),
    [
        (1, 0, "PT4_ONLY"),
        (0, 1, "FPDB_ONLY"),
        (1, 1, "BOTH"),
        (0, 0, "NEITHER"),
        (None, 0, "UNKNOWN"),
        (1, None, "UNKNOWN"),
    ],
)
def test_difference_direction(native, fpdb, direction):
    from tools.pt4_wave19_fold import difference_direction

    assert difference_direction(native, fpdb) == direction
