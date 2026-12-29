"""A missing HUD counter must not be displayed as a measured zero."""

import pytest

from fpdb_3_legacy import stats_preflop as hud
from fpdb_3_legacy.Stats import do_stat


@pytest.mark.parametrize(
    ("formatter", "opportunity", "done"),
    [
        (hud.vpip, "vpip_opp", "vpip"),
        (hud.pfr, "pfr_opp", "pfr"),
        (hud.rfi_total, "rfi_opp_0", "rfi_0"),
        (hud.steal, "steal_opp", "steal"),
        (hud.three_B, "tb_opp_0", "tb_0"),
        (hud.four_B, "fb_opp_0", "fb_0"),
        (hud.squeeze, "sqz_opp_0", "sqz_0"),
        (hud.open_limp, "open_limp_opp", "open_limp"),
    ],
)
def test_preflop_display_distinguishes_missing_zero_and_measured_frequency(formatter, opportunity, done):
    def display(counters):
        return formatter({1: counters}, 1)

    assert display({opportunity: 4, done: 0})[1] == "0.0"
    assert display({opportunity: 4, done: 0})[4] == "(0/4)"
    assert display({opportunity: 4, done: 1})[1] == "25.0"
    assert display({opportunity: 0, done: 0})[1] == "-"
    assert display({opportunity: 0})[1] == "-"
    assert display({opportunity: 0, done: 1})[1] == "NA"
    assert display({opportunity: 4})[1] == "NA"
    assert display({opportunity: 4, done: None})[1] == "NA"
    assert display({done: 0})[1] == "NA"


@pytest.mark.parametrize(
    ("counters", "expected"),
    [
        ({"vpip_opp": 0, "vpip": 0}, "-"),
        ({"vpip_opp": 4}, "NA"),
        ({"vpip_opp": 4, "vpip": 0}, "0.00"),
        ({"vpip_opp": 4, "vpip": 1}, "25.00"),
    ],
)
def test_decimal_override_preserves_unavailable_display(counters, expected):
    assert do_stat({1: counters}, player=1, stat="vpip_2")[1] == expected


@pytest.mark.parametrize(
    ("formatter", "opportunity", "done"),
    [(hud.vpip, "vpip_opp", "vpip"), (hud.three_B, "tb_opp_0", "tb_0")],
)
@pytest.mark.parametrize(
    ("opportunities", "actions"),
    [(1, 2), (2, -1), (-1, 0), (1.5, 1), (2, 0.5), (float("inf"), 1), (1, float("nan"))],
)
def test_impossible_counts_are_unavailable(formatter, opportunity, done, opportunities, actions):
    assert formatter({1: {opportunity: opportunities, done: actions}}, 1)[1] == "NA"
