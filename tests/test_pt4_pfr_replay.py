import pytest

from tools.pt4_pfr_replay import METRICS, compare_exports


def row(hand="1", player="A", **changes):
    return {
        "site_name": "Example",
        "siteHandNo": hand,
        "player_name": player,
        "position": "B",
        **dict.fromkeys(METRICS, "0"),
        **changes,
    }


def compare(a, b):
    return compare_exports(a, b, pseudonym_key=b"x" * 32)


def test_changes_are_identity_bound_and_do_not_expose_names():
    result = compare([row(pfr_opp="1")], [row()])
    assert result["raw_flag_change_counts"]["pfr_opp"] == 1
    change = result["pfr_opportunity_changes"][0]
    assert change["pfr_opportunity_before"] is True
    assert change["pfr_opportunity_after"] is False
    assert change["native_status"] == "UNAVAILABLE"
    assert "player_name" not in change


def test_null_is_not_zero():
    result = compare([row(pfr_opp="")], [row()])
    assert result["pfr_opportunity_changes"][0]["pfr_opportunity_before"] is None


def test_reject_ambiguous_and_different_populations():
    with pytest.raises(ValueError):
        compare([row(), row()], [row()])
    with pytest.raises(ValueError):
        compare([row()], [row(hand="2")])
    with pytest.raises(ValueError):
        compare([row(pfr_opp="maybe")], [row()])


def test_all_metrics_checked():
    result = compare([row()], [row(vpip_done="1", threebet_opp="1")])
    assert result["raw_flag_change_counts"]["vpip_done"] == 1
    assert result["raw_flag_change_counts"]["threebet_opp"] == 1
    assert result["pfr_opportunity_changes"] == []


def test_case_and_unicode_differences_are_not_silently_joined():
    with pytest.raises(ValueError):
        compare([row(player="A")], [row(player="a")])
    with pytest.raises(ValueError):
        compare([row(player="é")], [row(player="e\u0301")])
    with pytest.raises(ValueError):
        compare([row(hand="1 ")], [row(hand="1")])


def test_position_summary_preserves_blinds_nulls_and_exact_rates():
    before = [
        row(hand="1", position="B", pfr_done="1", pfr_opp="1"),
        row(hand="2", position="S", pfr_done="0", pfr_opp=""),
    ]
    after = [
        row(hand="1", position="B", pfr_done="1", pfr_opp="1"),
        row(hand="2", position="S", pfr_done="0", pfr_opp="0"),
    ]
    summary = compare(before, after)["by_position"]
    assert summary["B"]["metrics"]["pfr"]["before"]["exact_rate"] == "1"
    assert summary["S"]["metrics"]["pfr"]["before"]["opportunities"] is None
    assert summary["S"]["metrics"]["pfr"]["raw_changed_rows"] == 1
    assert summary["overall"]["metrics"]["pfr"]["before"]["exact_rate"] is None


def test_position_changes_are_not_silently_grouped():
    with pytest.raises(ValueError, match="position"):
        compare([row(position="B")], [row(position="S")])


def test_equal_rates_do_not_hide_swapped_opportunities():
    before = [row(hand="1", pfr_opp="1"), row(hand="2", pfr_opp="0")]
    after = [row(hand="1", pfr_opp="0"), row(hand="2", pfr_opp="1")]
    result = compare(before, after)["by_position"]["overall"]["metrics"]["pfr"]
    assert result["before"]["exact_rate"] == result["after"]["exact_rate"]
    assert result["raw_changed_rows"] == 2
