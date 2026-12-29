"""Capability and local identity checks for study navigation (#1730)."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.decision_identity import SourceDecisionId
from fpdb_3_legacy.study_navigation import (
    Destination,
    NavigationUnavailable,
    RouteTarget,
    Side,
    StudyRoute,
    resolve_route,
)


def route(**changes):
    return replace(
        StudyRoute(
            Destination.EXPLANATION,
            "study",
            "board",
            Side.HERO,
            {"street": "flop"},
            "fixture-profile",
            4,
            "target",
            "v1",
        ),
        **changes,
    )


def target(**changes):
    return replace(
        RouteTarget(
            "target",
            "v1",
            "fixture-profile",
            frozenset({"street"}),
            frozenset({Side.HERO, Side.FIELD, Side.BOTH}),
        ),
        **changes,
    )


def resolve(request, targets, **session):
    return resolve_route(
        request,
        {request.destination: lambda _request: targets},
        profile=session.get("profile", "fixture-profile"),
        generation=session.get("generation", 4),
    )


def test_missing_provider_and_missing_or_ambiguous_targets_are_refused():
    with pytest.raises(NavigationUnavailable, match="unavailable"):
        resolve_route(route(), {}, profile="fixture-profile", generation=4)
    for matches in ((), (target(), target())):
        with pytest.raises(NavigationUnavailable, match="missing or ambiguous"):
            resolve(route(), matches)


@pytest.mark.parametrize(
    ("route_request", "matches", "session", "message"),
    [
        (route(), (target(),), {"profile": "other"}, "another profile"),
        (route(), (target(),), {"generation": 5}, "changed"),
        (route(), (target(profile="other"),), {}, "another profile"),
        (route(), (target(version="v2"),), {}, "changed"),
        (route(), (target(id="other"),), {}, "changed"),
        (route(panel_id=""), (target(),), {}, "incomplete"),
        (route(), (target(sides=frozenset({Side.FIELD})),), {}, "population"),
        (route(context={"street": "flop", "position": "btn"}), (target(),), {}, "population"),
    ],
)
def test_invalid_requests_never_fall_back(route_request, matches, session, message):
    with pytest.raises(NavigationUnavailable, match=message):
        resolve(route_request, matches, **session)


def test_profile_and_generation_are_checked_before_calling_provider():
    def forbidden(_request):
        pytest.fail("a stale request must not reach a provider")

    for profile, generation in (("other", 4), ("fixture-profile", 5)):
        with pytest.raises(NavigationUnavailable):
            resolve_route(route(), {Destination.EXPLANATION: forbidden}, profile=profile, generation=generation)


@pytest.mark.parametrize("side", [Side.FIELD, Side.BOTH])
def test_private_hero_filters_are_not_applied_to_field(side):
    request = route(destination=Destination.MANUAL_COHORT, side=side, context={"private_tag": "fixture"})
    provider = target(accepted_context=frozenset({"private_tag"}), private_context=frozenset({"private_tag"}))
    with pytest.raises(NavigationUnavailable, match="Private Hero"):
        resolve(request, (provider,))
    assert resolve(replace(request, side=Side.HERO), (provider,)) == provider


def test_exact_decision_includes_site_and_source_action_zero():
    first = SourceDecisionId("site-a", "42", "NLHE", 2, "flop", 0)
    second = replace(first, source_action=1)
    other_site = replace(first, room="site-b")
    request = route(decision=first)
    assert resolve(request, (target(decision=first),)).decision == first
    for wrong in (None, second, other_site):
        with pytest.raises(NavigationUnavailable, match="decision"):
            resolve(request, (target(decision=wrong),))
    with pytest.raises(NavigationUnavailable, match="invalid"):
        resolve(route(decision=replace(first, source_action=-1)), (target(),))
    with pytest.raises(NavigationUnavailable, match="decision"):
        resolve(route(), (target(decision=first),))


def test_side_cannot_be_overridden_by_context():
    with pytest.raises(NavigationUnavailable, match="side selector"):
        resolve(route(context={"hero": True}), (target(accepted_context=frozenset({"hero"})),))


def test_cutoff_must_match_and_context_is_copied():
    context = {"street": ["flop"]}
    request = route(destination=Destination.HISTORICAL, context=context, cutoff="2026-01-01T10:00:00Z")
    context["street"].append("turn")
    request.context["street"].append("river")
    assert request.context["street"] == ["flop"]
    with pytest.raises(NavigationUnavailable, match="cutoff"):
        resolve(request, (target(cutoff="2026-01-02T10:00:00Z"),))
    assert resolve(request, (target(cutoff=request.cutoff),)).cutoff == request.cutoff
    with pytest.raises(NavigationUnavailable, match="cutoff"):
        resolve(route(), (target(cutoff=request.cutoff),))


def test_manual_and_automatic_routes_remain_distinct_and_read_only():
    manual = route(destination=Destination.MANUAL_COHORT)
    automatic = route(destination=Destination.AUTO_COLLECTION)
    assert "biased" in manual.cohort_warning
    assert "never promoted" in automatic.cohort_warning
    assert route(destination=Destination.SAVED_DASHBOARD).cohort_warning is None
    providers = {Destination.MANUAL_COHORT: lambda _request: (target(),)}
    with pytest.raises(NavigationUnavailable, match="unavailable"):
        resolve_route(automatic, providers, profile="fixture-profile", generation=4)
