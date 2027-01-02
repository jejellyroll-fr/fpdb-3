"""Verify linked Study filters against imported synthetic decisions."""

import pytest

from fpdb_3_legacy.analytics_query import run_decision_ids, run_hand_ids, run_query
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_dashboard import COMPARISON_HERO_VS_FIELD, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel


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
