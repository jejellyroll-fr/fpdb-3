"""Matched navigation preserves the selected scope and validates its owner."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.research_matched_frequency import ObservedDecision, compare_matched_frequency
from fpdb_3_legacy.research_preflop_opportunities import BU_UNOPENED
from fpdb_3_legacy.research_scoped_frequency import ComparisonScope, ScopedFrequency
from fpdb_3_legacy.study_matched_provider import PreparedMatchedProvider
from fpdb_3_legacy.study_navigation import Destination, NavigationUnavailable, resolve_route
from tests.test_matched_frequency_1693 import FOLD, RAISE, context, reference


def prepared(filters, *, profile="profile", replay=lambda _: True):
    observed = [ObservedDecision(context(i), action) for i, action in enumerate((RAISE, RAISE, FOLD))]
    comparison = compare_matched_frequency(observed, [reference(0, "0.2"), reference(1, "0.8")],
                                           manifest_digest="manifest", generation="generation", target="Raise")
    result = ScopedFrequency(ComparisonScope(BU_UNOPENED, filters), "Raise", comparison, None, None)
    return PreparedMatchedProvider(result, study_id="study", panel_id="panel", profile=profile,
                                   version="reference-1", replay=replay)


def test_route_rejects_broader_or_foreign_selections_and_preserves_return():
    provider = prepared({"game": "omahahi", "position": "BU"})
    route = provider.route("study", "panel", {"game": "omahahi", "position": "BU"}, 4)
    resolve_route(route, {Destination.MATCHED: provider}, profile="profile", generation=4)
    for changed in (replace(route, context={"game": "omahahi"}), replace(route, panel_id="other"),
                    replace(route, target_version="old")):
        with pytest.raises(NavigationUnavailable):
            resolve_route(changed, {Destination.MATCHED: provider}, profile="profile", generation=4)
    with pytest.raises(NavigationUnavailable):
        resolve_route(route, {Destination.MATCHED: provider}, profile="other", generation=4)
    with pytest.raises(NavigationUnavailable):
        resolve_route(route, {Destination.MATCHED: provider}, profile="profile", generation=5)
    original = {"filters": ["BU"], "denominator": 3}
    result = provider.open(route, original)
    original["filters"].append("BB")
    assert result.return_context == {"filters": ["BU"], "denominator": 3}
    assert result.comparison.delta == 0.5


def test_replay_rejects_foreign_decision():
    seen = []
    provider = prepared({}, replay=lambda ctx: seen.append(ctx) or True)
    selected = provider.result.comparison.rows[0].observed.context
    assert provider.replay(selected)
    assert not provider.replay(replace(selected, action_index=999))
    assert seen == [selected]


@pytest.mark.parametrize("name", ["hero", "player", "players", "player_id", "identity",
                                  "favorite", "review_status", "hand_tag_any", "hand_tag_all"])
def test_private_filters_cannot_restrict_public_comparisons(name):
    with pytest.raises(ValueError, match="public population"):
        prepared({name: "Hero"})
