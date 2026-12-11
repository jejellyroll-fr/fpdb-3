"""Every limit type a ring game can be stored with, in the shared Limits filter (#972)."""

import pytest

from tests.helpers import stake_hands
from tests.qt.test_ring_stats_range import legacy_config, screen  # noqa: F401  # fixtures

pytestmark = pytest.mark.qt


@pytest.mark.parametrize("limit_type", ["al", "cn", "cp"])
def test_a_stake_of_this_type_is_counted_next_to_no_limit(importer, fresh_db, tmp_path, screen, limit_type) -> None:  # noqa: F811
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        # Other cards for the hero, so each hand has its own cell in the hand report.
        stake_hands.cash_hand(2, "pl", "0.05", "0.10").replace("Ah Kh", "Ah Qh"),
    )
    # No parser writes the Cap types today, so the pot-limit hand is relabelled.
    fresh_db.get_cursor().execute(
        "UPDATE Gametypes SET limitType = ? WHERE limitType = 'pl'",
        (limit_type,),
    )
    fresh_db.commit()

    widget = screen()
    assert widget.hands_tab.range_matrix.total_hands == 2
    assert sum(stat["n"] for stat in widget.hands_tab.holdem_hand_stats.values()) == 2

    widget.filters.cbLimits["2nl"].setChecked(False)
    widget.refreshStats(None)
    assert widget.hands_tab.range_matrix.total_hands == 1
    assert sum(stat["n"] for stat in widget.hands_tab.holdem_hand_stats.values()) == 1
