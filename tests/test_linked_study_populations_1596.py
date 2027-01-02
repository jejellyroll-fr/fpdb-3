"""Linked study filters and drill-downs use the same synthetic hand population."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import run_decision_ids, run_hand_ids, run_query
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_study_dashboard import COMPARISON_HERO_VS_FIELD, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel


def synthetic_hand(number, game, size, hero):
    cards = "As Kc" if game == "holdem" else "As Kc Qd Jh"
    game_name = "Hold'em No Limit" if game == "holdem" else "Omaha Pot Limit"
    return f"""PokerStars Hand #{number}: {game_name} ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 6-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to {hero} [{cards}]
Aster: raises {size - 0.1:.2f} to {size:.2f}
Beryl: folds
Uncalled bet ({size - 0.1:.2f}) returned to Aster
Aster collected 0.20 from pot
*** SUMMARY ***
Total pot 0.20 | Rake 0.00
Seat 1: Aster collected (0.20)
Seat 2: Beryl folded before Flop
"""


def seed_study(importer, tmp_path, game):
    path = tmp_path / "synthetic.txt"
    path.write_text("\n".join(synthetic_hand(1001 + i, game, size, hero)
                              for i, (size, hero) in enumerate(((0.20, "Aster"), (0.30, "Beryl"),
                                                                (0.20, "Beryl"), (0.30, "Aster")))), encoding="utf-8")
    assert importer.addImportFile(str(path), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == 4


@pytest.mark.parametrize("game,study_id", [("holdem", "preflop_rfi"), ("omahahi", "plo_preflop_rfi")])
def test_linked_sizing_and_source_hands(importer, fresh_db, tmp_path, game, study_id):
    seed_study(importer, tmp_path, game)
    registry = study_explorer_registry()
    selection = StudyExplorerModel(registry, state_path=tmp_path / "history.json").open_study(study_id, remember=False)
    model = StudyDashboardModel(selection)
    model.set_comparison(COMPARISON_HERO_VS_FIELD)
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY siteHandNo")
        hand_ids = {number: hand_id for hand_id, number in cursor.fetchall()}
    finally:
        cursor.close()
    assert len(hand_ids) == 4
    original = model.fingerprint("overview")
    assert all("sizing_bucket" not in model.panel_query(panel).filters for panel in model.panel_ids())
    model.add_cross_filter("sizing_bucket", "125-150")
    assert model.fingerprint("overview") != original
    for panel in model.panel_ids():
        assert model.panel_query(panel).filters["sizing_bucket"] == "125-150"
    comparison = model.execute_panel(fresh_db, "overview")
    for side, hero, number in (("hero", True, 1001), ("field", False, 1003)):
        query = model.side_query("overview", hero)
        drill = model.drill_context("overview").side_query(side)
        assert drill.filters == query.filters
        ids = run_hand_ids(fresh_db, query)
        decisions = run_decision_ids(fresh_db, query)
        assert ids == [hand_ids[number]] and {row[0] for row in decisions} == set(ids)
        assert run_query(fresh_db, query).total_opportunities == len(decisions)
        assert run_hand_ids(fresh_db, drill) == ids
        result = comparison.hero if hero else comparison.field
        assert result.total_opportunities == len(decisions)
    model.add_cross_filter("sizing_bucket", "150+")
    assert run_hand_ids(fresh_db, model.side_query("overview", True)) == [hand_ids[1004]]
    assert run_hand_ids(fresh_db, model.side_query("overview", False)) == [hand_ids[1002]]
    model.clear_cross_filters()
    assert model.fingerprint("overview") == original
    assert all("sizing_bucket" not in model.panel_query(panel).filters for panel in model.panel_ids())
    assert run_hand_ids(fresh_db, model.side_query("overview", True)) == [hand_ids[1001], hand_ids[1004]]
    assert run_hand_ids(fresh_db, model.side_query("overview", False)) == [hand_ids[1002], hand_ids[1003]]


def test_stale_dashboard_results_cannot_replace_the_active_filter(tmp_path):
    from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard

    explorer = StudyExplorerModel(study_explorer_registry(), state_path=tmp_path / "history.json")
    model = StudyDashboardModel(explorer.open_study("preflop_rfi", remember=False))
    old = model.fingerprint("overview")
    model.add_cross_filter("sizing_bucket", "125-150")
    current = model.fingerprint("overview")
    rendered = []
    dashboard = SimpleNamespace(model=model, _serial=2, _results={}, _render_result=lambda *args: rendered.append(args))
    payload = ("result", None, None, None)
    GuiStudyDashboard._panel_done(dashboard, payload, 1, current)
    GuiStudyDashboard._panel_done(dashboard, payload, 2, old)
    GuiStudyDashboard._panel_failed(dashboard, "stale failure", 2, old)
    assert not dashboard._results and not rendered
    GuiStudyDashboard._panel_done(dashboard, payload, 2, current)
    assert dashboard._results == {current: payload}
    assert rendered == [("overview", "result")]
