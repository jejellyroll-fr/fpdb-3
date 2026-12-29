"""Manual review routes remain local, narrow and capability checked."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_hand_ids
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.research_drilldown import SIDE_FIELD, SIDE_HERO, drill_counts
from fpdb_3_legacy.research_study_dashboard import COMPARISON_FIELD, COMPARISON_HERO, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.study_navigation import Destination, NavigationUnavailable, Side, StudyRoute, resolve_route
from fpdb_3_legacy.study_review_provider import ManualTagProvider, review_dashboard
from tests import test_analytics_review_filters


@pytest.fixture
def golden_db(tmp_path):
    yield from test_analytics_review_filters.db.__wrapped__(tmp_path)


class Tags:
    def __init__(self):
        self.tags = [SimpleNamespace(id=1, name="Study")]

    def list_tags(self):
        return self.tags


def setup_route(study="srp_pfr_ip_flop"):
    selection = StudyExplorerModel().open_study(study, context_filters={"hero": True}, remember=False)
    model = StudyDashboardModel(selection)
    tags = Tags()
    provider = ManualTagProvider(tags, "profile")
    choice = provider.choices()[0]
    panel = model.state.active_panel
    route = StudyRoute(Destination.MANUAL_COHORT, study, panel, Side.HERO, model.panel(panel).query.filters,
                       "profile", 1, choice.id, choice.version)
    return model, tags, provider, route


def resolve(route, provider):
    return resolve_route(route, {Destination.MANUAL_COHORT: provider}, profile="profile", generation=1)


@pytest.mark.parametrize("study", ["srp_pfr_ip_flop", "plo_srp_pfr_ip_flop"])
def test_fork_preserves_exact_context_and_never_switches_to_field(study):
    original, _, provider, route = setup_route(study)
    target = resolve(route, provider)
    fork = review_dashboard(original, route, target, "Study")
    assert original.state.comparison == COMPARISON_HERO and not original.state.cross_filters
    assert fork.panel(route.panel_id).query.filters == {**dict(route.context), "hand_tag_any": [1]}
    assert fork.state.comparison == COMPARISON_HERO
    context = fork.drill_context()
    assert context.allowed_sides == (SIDE_HERO,)
    from fpdb_3_legacy.GuiDrillDown import SourceHandsPane

    assert all(target.side == SIDE_HERO for target in SourceHandsPane._targets_for(context, None))
    with pytest.raises(ValueError, match="unavailable"):
        context.side_query(SIDE_FIELD)
    with pytest.raises(ValueError, match="Clear the manual"):
        fork.set_comparison(COMPARISON_FIELD)
    fork.remove_cross_filter("hand_tag_any")
    fork.set_comparison(COMPARISON_FIELD)
    assert not original.state.cross_filters


def test_locked_cohort_never_counts_field(monkeypatch):
    import fpdb_3_legacy.research_drilldown as drill

    original, _, provider, route = setup_route()
    fork = review_dashboard(original, route, resolve(route, provider), "Study")
    seen = []

    def count(_db, context, side, *, numerator_only=False):
        seen.append((side, numerator_only))
        context.side_query(side, numerator_only=numerator_only)
        return 3

    monkeypatch.setattr(drill, "count_side", count)
    counts = drill_counts(object(), fork.drill_context())
    assert seen == [(SIDE_HERO, False), (SIDE_HERO, True)]
    assert counts.field_population == counts.field_numerator == 0


def test_removed_renamed_wrong_profile_or_changed_context_are_refused():
    model, tags, provider, route = setup_route()
    target = resolve(route, provider)
    for changed in (replace(route, side=Side.FIELD), replace(route, profile="other"),
                    replace(route, generation=2)):
        with pytest.raises(NavigationUnavailable):
            resolve(changed, provider)
    with pytest.raises(NavigationUnavailable, match="filters have changed"):
        review_dashboard(model, replace(route, context={"street": "river"}), target, "Study")
    tags.tags = [SimpleNamespace(id=1, name="Renamed")]
    with pytest.raises(NavigationUnavailable, match="changed"):
        resolve(route, provider)
    tags.tags = []
    with pytest.raises(NavigationUnavailable, match="missing"):
        resolve(route, provider)
    tags.tags = [SimpleNamespace(id=1, name="Study")] * 2
    with pytest.raises(NavigationUnavailable, match="ambiguous"):
        resolve(route, provider)


def test_real_bookmark_provider_narrows_exact_decisions(golden_db):  # noqa: F811 - pytest fixture
    db = golden_db
    repo = HandBookmarkRepository(db)
    all_hero = Query(metric="opportunities", filters={"hero": True})
    hands = run_hand_ids(db, all_hero)
    assert hands
    hand = hands[0]
    repo.mark(hand)
    repo.assign_tag(hand, "Review fixture")
    provider = ManualTagProvider(repo, "profile")
    choice = next(choice for choice in provider.choices() if choice.name == "Review fixture")
    query = replace(all_hero, filters={**all_hero.filters, "hand_tag_any": [int(choice.id)]})
    expected = [decision for decision in run_decision_ids(db, all_hero) if decision[0] == hand]
    assert expected and run_decision_ids(db, query) == expected
    repo.delete_tag("Review fixture")
    route = StudyRoute(Destination.MANUAL_COHORT, "study", "panel", Side.HERO, {}, "profile", 1,
                       choice.id, choice.version)
    with pytest.raises(NavigationUnavailable):
        resolve(route, provider)
