"""Linked Study filters use the same imported NLHE and PLO4 populations."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.analytics_query import run_hand_ids, run_query
from fpdb_3_legacy.research_drilldown import run_side_drill
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from tests.helpers import analytics_golden as holdem
from tests.helpers import plo_golden as plo


@pytest.mark.parametrize("study,game", [("srp_pfr_oop_flop", "holdem"), ("plo_srp_pfr_ip_flop", "omahahi")])
def test_linked_board_filter_matches_panel_and_drill_populations(importer, fresh_db, tmp_path, study, game):
    holdem.queue_files(importer, [*holdem.golden_files(), *plo.plo_files()])
    assert importer.runImport()[0] > 0
    explorer = StudyExplorerModel(state_path=tmp_path / "history.json")
    selection = explorer.open_study(study, context_filters={"game": game}, remember=False)
    dashboard = StudyDashboardModel(selection)
    before = dashboard.fingerprint()
    context = dashboard.drill_context("overview")
    populations = {
        side: set(run_hand_ids(fresh_db, context.side_query(side))) for side in ("hero", "field")
    }
    assert any(populations.values())
    side_with_hands = next(side for side, hands in populations.items() if hands)
    grouped = run_query(fresh_db, replace(context.side_query(side_with_hands), group_by=("board_pairing",)))
    labels = [row.group["board_pairing"] for row in grouped.rows if row.group["board_pairing"] is not None]
    assert labels
    label = labels[0]
    dashboard.add_cross_filter("board_pairing", label)
    assert dashboard.fingerprint() != before
    for panel_id in dashboard.panel_ids():
        query = dashboard.panel_query(panel_id)
        assert query.filters["game"] == game and query.filters["board_pairing"] == label
    filtered = dashboard.drill_context("overview")
    assert filtered.sides_agree()
    filtered_populations = {}
    for side in ("hero", "field"):
        query = filtered.side_query(side)
        expected = set(run_hand_ids(fresh_db, query))
        filtered_populations[side] = expected
        assert expected <= populations[side]
        page = run_side_drill(fresh_db, filtered, side, limit=200)
        assert set(page.hand_ids) == expected
    assert any(filtered_populations.values())
    other_label = "paired" if label != "paired" else "unpaired"
    dashboard.add_cross_filter("board_pairing", other_label)
    other_context = dashboard.drill_context("overview")
    for side in ("hero", "field"):
        other = set(run_hand_ids(fresh_db, other_context.side_query(side)))
        assert other <= populations[side] and not other & filtered_populations[side]
        assert set(run_side_drill(fresh_db, other_context, side, limit=200).hand_ids) == other
    dashboard.remove_cross_filter("board_pairing")
    assert dashboard.fingerprint() == before
    for side in ("hero", "field"):
        assert set(run_hand_ids(fresh_db, dashboard.drill_context("overview").side_query(side))) == populations[side]
