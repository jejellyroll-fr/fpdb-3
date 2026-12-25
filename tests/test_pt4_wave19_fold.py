import pytest

from tools.pt4_wave19_fold import compare_fold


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
