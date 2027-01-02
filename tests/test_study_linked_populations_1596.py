"""Verify linked Study filters against imported synthetic decisions."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.analytics_query import run_decision_ids, run_hand_ids, run_query
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.research_drilldown import run_side_drill
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_dashboard import COMPARISON_HERO_VS_FIELD, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from tests.helpers import analytics_golden as holdem
from tests.helpers import plo_golden as plo


def opening_hand(number, plo, hero_opens, amount):
    game = "Omaha Pot Limit" if plo else "Hold'em No Limit"
    cards = "As Kc Qd Jh" if plo else "As Kc"
    button = "Aster" if hero_opens else "Beryl"
    other = "Beryl" if hero_opens else "Aster"
    seat = 1 if hero_opens else 2
    return f"""PokerStars Hand #{number}: {game} ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 6-max Seat #{seat} is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
{button}: posts small blind $0.05
{other}: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [{cards}]
{button}: raises ${amount - 0.10:.2f} to ${amount:.2f}
{other}: folds
Uncalled bet (${amount - 0.10:.2f}) returned to {button}
{button} collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0.00
Seat 1: Aster collected
Seat 2: Beryl collected
"""


@pytest.mark.parametrize("plo,study", [(False, "preflop_rfi"), (True, "plo_preflop_rfi")])
def test_sizing_cross_filter_drill_and_reset(tmp_path, importer, fresh_db, plo, study):
    path = tmp_path / "synthetic.txt"
    path.write_text("\n".join((opening_hand(991001, plo, True, 0.20),
                               opening_hand(991002, plo, False, 0.30))), encoding="utf-8")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
    assert importer.addImportFile(str(path), source_declaration=declaration)
    assert importer.runImport()[0] == 2
    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    dashboard = StudyDashboardModel(explorer.open_study(study, remember=False), min_sample=0)
    dashboard.set_comparison(COMPARISON_HERO_VS_FIELD)
    original = dashboard.execute_cached(fresh_db, "sizing")
    assert original.hero.total_opportunities == original.field.total_opportunities == 1
    sizing = dashboard.panel_query("sizing")
    assert {row.group["sizing_bucket"]: row.opportunities for row in run_query(fresh_db, sizing).rows} == {
        "125-150": 1, "150+": 1,
    }

    dashboard.add_cross_filter("sizing_bucket", "125-150", "Selected size")
    for panel in dashboard.panel_ids():
        assert dashboard.panel_query(panel).filters["sizing_bucket"] == "125-150"
    narrowed = dashboard.execute_cached(fresh_db, "sizing")
    assert (narrowed.hero.total_opportunities, narrowed.field.total_opportunities) == (1, 0)
    drill = dashboard.drill_context("sizing")
    assert drill.sides_agree()
    hero_query, field_query = drill.side_query("hero"), drill.side_query("field")
    hero_ids = run_hand_ids(fresh_db, hero_query)
    assert len(hero_ids) == 1 and run_hand_ids(fresh_db, field_query) == []
    decisions = run_decision_ids(fresh_db, hero_query)
    assert [(player, action) for _, player, action in decisions] == [("Aster", 3)]
    assert run_decision_ids(fresh_db, field_query) == []
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo FROM Hands WHERE id=?", (hero_ids[0],))
    assert cursor.fetchone() == (991001,)
    cursor.close()
    dashboard.clear_cross_filters()
    assert dashboard.execute_cached(fresh_db, "sizing") == original
    assert all("sizing_bucket" not in dashboard.panel_query(panel).filters for panel in dashboard.panel_ids())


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
