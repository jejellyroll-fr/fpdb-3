from fpdb_3_legacy.ring_stats.dashboard_metrics import bb_per_100


def test_unknown_blinds_do_not_dilute_the_rate():
    columns = ["dashboard_bb_sum", "dashboard_bb_hands"]
    assert bb_per_100([(2, 10), (None, 0)], columns) == 20
    assert bb_per_100([(None, 0)], columns) is None
    assert bb_per_100([(0, 10)], columns) == 0


def test_incomplete_aggregate_is_unavailable():
    assert bb_per_100([(2, None)], ["dashboard_bb_sum", "dashboard_bb_hands"]) is None
    assert bb_per_100([(2, 10)], ["other", "columns"]) is None
