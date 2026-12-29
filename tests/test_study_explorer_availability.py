"""Metadata and numeric evidence for Study Explorer availability (#1727)."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import QueryResult, QueryRow
from fpdb_3_legacy.hand_state_composition import Composition
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_availability import panel_coverage, panel_readiness
from fpdb_3_legacy.research_study_dashboard import DashboardComparison, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel


def frequency(count, actions=0):
    rows = [QueryRow({}, count, actions, None, "bp", 0)] if count else []
    return QueryResult(rows, SimpleNamespace(metric="frequency"))


def composition(total, classified):
    return Composition("made_hand", "Made hand", total, classified, total - classified, (), "partition")


def test_readiness_uses_compiled_metadata_without_querying():
    registry = builtin_studies()
    study = registry.get("srp_pfr_ip_flop")
    panel = study.panel("overview")
    ready = panel_readiness(panel)
    assert (ready.state, ready.minimum, ready.reason, ready.recovery) == ("pending", panel.min_sample, None, "open_panel")
    unsupported = replace(panel, unavailable_reason="Two hole cards required")
    assert panel_readiness(unsupported).state == "unsupported"
    assert panel_readiness(unsupported).reason == "Two hole cards required"
    assert panel_readiness(unsupported).recovery == "choose_panel"
    incompatible = panel_readiness(unsupported, "Study requires 6-max")
    assert (incompatible.state, incompatible.reason, incompatible.recovery) == (
        "incompatible", "Study requires 6-max", "change_context"
    )


def test_panel_threshold_is_used_until_explicitly_overridden(tmp_path, monkeypatch):
    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = explorer.open_study("srp_pfr_ip_flop", remember=False)
    panels = tuple(replace(panel, min_sample=37 if panel.id == "overview" else 81)
                   for panel in selection.study.panels)
    model = StudyDashboardModel(replace(selection, study=replace(selection.study, panels=panels)))
    assert model.panel_minimum("overview") == 37
    observed = []
    monkeypatch.setattr(model, "_execute_side", lambda db, panel, hero, minimum: observed.append(minimum))
    model.execute_panel(object(), "overview")
    assert observed == [37, 37]
    model.set_min_sample(12)
    assert model.panel_minimum("overview") == 12
    model.execute_panel(object(), "overview")
    assert observed[-2:] == [12, 12]


@pytest.mark.parametrize("count,state", [(0, "empty"), (149, "low"), (150, "available"), (151, "available")])
def test_threshold_and_zero_actions_are_distinct(count, state):
    side = panel_coverage(frequency(count), 150, comparison="field").sides[0]
    assert side.side == "field"
    assert side.unit == "decisions"
    assert side.sample.opportunities == count
    assert side.sample.state == state
    assert side.sample.zero_actions is (count > 0)
    assert side.classification == "unknown"


@pytest.mark.parametrize("hero,field", [(0, 0), (0, 151), (149, 150), (151, 0)])
def test_comparison_keeps_both_populations(hero, field):
    evidence = panel_coverage(DashboardComparison(frequency(hero), frequency(field, min(field, 3))), 150)
    assert evidence.state == "ready"
    assert [(side.side, side.sample.opportunities) for side in evidence.sides] == [("hero", hero), ("field", field)]
    assert evidence.sides[1].sample.actions == min(field, 3)


@pytest.mark.parametrize(
    "total,classified,classification,known_state",
    [(0, 0, "empty", "empty"), (200, 0, "none", "empty"), (200, 149, "partial", "low"),
     (200, 150, "partial", "available"), (150, 150, "complete", "available")],
)
def test_classification_is_separate_from_population(total, classified, classification, known_state):
    side = panel_coverage(composition(total, classified), 150).sides[0]
    assert side.sample.opportunities == total
    assert side.sample.classified == classified
    assert side.classification == classification
    assert side.classified_state == known_state


def test_missing_counts_and_distinct_hands_are_not_decisions():
    assert panel_coverage(None, 150).sides[0].sample.state == "unknown"
    drill = SimpleNamespace(total_matches=12, total_hands=5)
    side = panel_coverage(drill, 150).sides[0]
    assert (side.unit, side.sample.opportunities, side.distinct_hands) == ("decisions", 12, 5)
    hands = panel_coverage(SimpleNamespace(total_matches=5), 150).sides[0]
    assert (hands.unit, hands.sample.opportunities) == ("hands", 5)


@pytest.mark.parametrize("phase", ["loading", "error", "unavailable", "stale"])
def test_nonready_states_discard_counts(phase):
    evidence = panel_coverage(frequency(200), 150, phase=phase, reason="not current")
    assert (evidence.state, evidence.sides, evidence.reason) == (phase, (), "not current")


def test_late_generation_cannot_supply_evidence():
    stale = panel_coverage(frequency(200), 150, generation=4, current_generation=5)
    assert (stale.state, stale.sides) == ("stale", ())
    current = panel_coverage(frequency(200), 150, generation=5, current_generation=5)
    assert current.sides[0].sample.state == "available"


def test_french_coverage_translation_accepts_current_fields():
    import gettext
    import io
    from pathlib import Path

    from fpdb_3_legacy.i18n_compile import generate_mo, parse_po

    catalog = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(Path("locale/fpdb-fr_FR.po")))))
    message = "{classified}/{total} classified · {unknown} unclassified"
    assert catalog.gettext(message).format(classified=2, total=3, unknown=1)


def test_invalid_comparison_or_threshold_fails_closed():
    with pytest.raises(ValueError):
        panel_coverage(frequency(10), -1)
    with pytest.raises(ValueError):
        panel_coverage(frequency(10), comparison="hero_vs_field")
    with pytest.raises(ValueError):
        panel_coverage(frequency(10), comparison="unknown")
    with pytest.raises(ValueError):
        panel_coverage(frequency(10), phase="unknown")


@pytest.mark.parametrize(
    "game,state",
    [("omahahi", "pending"), ("5_omahahi", "unsupported"), (["omahahi", "5_omahahi"], "pending")],
)
def test_strength_eligibility_follows_effective_omaha_scope(tmp_path, monkeypatch, game, state):
    import fpdb_3_legacy.research_studies as studies
    import fpdb_3_legacy.research_study_dashboard as dashboard

    def unexpected_query(*_args, **_kwargs):
        pytest.fail("Panel navigation executed an analytic query")

    monkeypatch.setattr(studies, "run_query", unexpected_query)
    monkeypatch.setattr(dashboard, "run_query", unexpected_query)
    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = explorer.open_study("plo_srp_pfr_ip_flop", context_filters={"game": game}, remember=False)
    model = StudyDashboardModel(selection)
    readiness = panel_readiness(model.panel("strength"))
    assert readiness.state == state
    assert bool(readiness.reason) is (state == "unsupported")
    assert panel_readiness(model.panel("overview")).state == "pending"
    assert not (tmp_path / "history.json").exists()


def test_river_lines_remain_distinct_and_range_is_holdem_only(tmp_path):
    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    lines = []
    for study_id in ("plo_river_srp_btn_after_barrels", "plo_river_srp_btn_after_checkback"):
        selection = explorer.open_study(study_id, remember=False)
        model = StudyDashboardModel(selection)
        lines.append(model.panel("overview").query.filters["action_line"])
    assert lines == [
        "srp_btn_two_barrels_bb_checked",
        "srp_btn_flop_barrel_turn_checkback_bb_checked",
    ]
    holdem = builtin_studies().get("srp_pfr_ip_flop").panel("range")
    assert panel_readiness(holdem).state == "pending"
    assert panel_readiness(replace(holdem, unavailable_reason="Hold'em only")).state == "unsupported"
