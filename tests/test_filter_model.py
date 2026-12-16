"""Qt-free filter domain model (#951)."""

from __future__ import annotations

import pytest

from fpdb_3_legacy.filter_model import (
    FilterController,
    FilterState,
    LoadStatus,
    PeriodValue,
    RangeValue,
    Scope,
    Selection,
    capabilities_from_display,
    definitions_for,
    from_legacy,
    to_legacy,
)
from fpdb_3_legacy.filter_model.definitions import definition
from fpdb_3_legacy.filter_model.state import reconcile, validate

CASH_DISPLAY = {
    "Heroes": True,
    "Sites": True,
    "Games": True,
    "Limits": True,
    "Currencies": True,
    "Dates": True,
    "Seats": True,
    "UseType": "ring",
    "Groups": True,
}
TOUR_DISPLAY = {
    "Heroes": True,
    "Sites": True,
    "TourneyBuyin": True,
    "TourneyFormat": True,
    "Limits": True,
    "Dates": True,
    "UseType": "tour",
}


def ids(caps, scope=None):
    return [d.id for d in definitions_for(caps, scope)]


def test_cash_report_never_exposes_buyins_and_tournament_never_stakes() -> None:
    cash = capabilities_from_display("cash", CASH_DISPLAY | {"TourneyBuyin": True})
    tour = capabilities_from_display("tour", TOUR_DISPLAY)
    assert "buyin" not in ids(cash)
    assert "stakes" in ids(cash)
    assert "stakes" not in ids(tour)  # Limits flag set, but stakes are cash-only
    assert "buyin" in ids(tour)


def test_single_scope_report_has_no_scope_switch() -> None:
    assert not capabilities_from_display("cash", CASH_DISPLAY).scope_switchable
    both = capabilities_from_display("x", {"Heroes": True, "Tourney": True})
    assert both.scope_switchable and both.scopes == frozenset(Scope)


def test_display_options_are_separate_from_predicates() -> None:
    caps = capabilities_from_display("cash", CASH_DISPLAY)
    assert definition("group_by").display_option
    ctl = FilterController(caps)
    ctl.set_value("group_by", Selection.subset(["x"]))
    ctl.apply()
    assert ctl.active_filters() == ()


def test_selection_semantics() -> None:
    assert Selection.subset([]) == Selection.none()
    assert Selection.subset(["a", "a", "b"]).values == ("a", "b")
    opts = ["a", "b", "c"]
    assert Selection.all().resolve(opts) == ("a", "b", "c")
    assert Selection.none().resolve(opts) == ()
    assert Selection.subset(["c", "z"]).resolve(opts) == ("c",)


def test_reconcile_never_broadens() -> None:
    sel, lost = reconcile(Selection.subset(["a", "gone"]), ["a", "b"])
    assert sel == Selection.subset(["a"]) and lost == ("gone",)
    sel, lost = reconcile(Selection.subset(["gone"]), ["a", "b"])
    assert sel == Selection.none() and lost == ("gone",)
    assert reconcile(Selection.all(), ["a"]) == (Selection.all(), ())


def test_period_and_range_validation() -> None:
    period, seats = definition("period"), definition("seats")
    validate(period, PeriodValue("last7"))
    with pytest.raises(ValueError):
        validate(period, PeriodValue("custom", "2025-02-01", "2025-01-01"))
    with pytest.raises(ValueError):
        validate(period, PeriodValue("custom", "2025-01-01", None))
    with pytest.raises(ValueError):
        validate(period, PeriodValue("yesterday"))
    with pytest.raises(ValueError):
        validate(seats, RangeValue(6, 2))


def test_draft_apply_dirty_and_reset() -> None:
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    seen: list[int] = []
    ctl.subscribe(lambda: seen.append(1))
    assert not ctl.is_dirty
    ctl.set_value("currencies", Selection.subset(["EUR"]))
    assert ctl.is_dirty and ctl.active_filters() == ()  # chips show the applied population only
    ctl.apply()
    assert not ctl.is_dirty
    assert [(c.criterion, c.count) for c in ctl.active_filters()] == [("currencies", 1)]
    ctl.clear("currencies")
    assert ctl.is_dirty and len(ctl.active_filters()) == 1  # still the applied one
    ctl.set_value("currencies", Selection.subset(["EUR"]))
    assert not ctl.is_dirty  # back to what was applied
    ctl.reset()
    assert ctl.is_dirty and seen


def test_unknown_or_out_of_scope_criterion_is_refused() -> None:
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    with pytest.raises(KeyError):
        ctl.set_value("buyin", Selection.all())
    with pytest.raises(ValueError):
        ctl.set_value("currencies", ["EUR"])


def test_stale_response_is_detected() -> None:
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    first = ctl.apply()
    second = ctl.apply()
    assert not ctl.is_current(first) and ctl.is_current(second)


def test_scope_switch_only_where_supported_and_drops_inapplicable() -> None:
    single = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    with pytest.raises(ValueError):
        single.set_scope(Scope.TOURNAMENT)
    caps = capabilities_from_display(
        "both", {"Heroes": True, "Tourney": True, "Limits": True, "TourneyBuyin": True, "Dates": True}
    )
    ctl = FilterController(caps)
    assert ctl.scope is Scope.CASH
    ctl.set_value("stakes", Selection.subset(["nl:200"]))
    assert ctl.set_scope(Scope.TOURNAMENT) == ("stakes",)
    assert "buyin" in [d.id for d in ctl.definitions()]


def test_reconcile_options_reports_unavailable_and_keeps_the_requested_state() -> None:
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    ctl.set_value("currencies", Selection.subset(["EUR", "USD"]))
    ctl.apply()
    lost = ctl.reconcile_options({"currencies": ["EUR"]})
    assert lost == {"currencies": ("USD",)}
    assert ctl.value("currencies") == Selection.subset(["EUR"])
    assert ctl.value("currencies", requested=True) == Selection.subset(["EUR", "USD"])


def test_same_looking_values_in_different_currencies_stay_distinct() -> None:
    sel = Selection.subset(["EUR:nl:100", "USD:nl:100"])
    assert sel.resolve(["EUR:nl:100", "USD:nl:100", "USD:nl:200"]) == ("EUR:nl:100", "USD:nl:100")


class FakeLegacy:
    def __init__(self, **checked):
        self.checked = checked

    def getSites(self):
        return self.checked["sites"]

    def getGames(self):
        return self.checked["games"]

    def getLimits(self):
        return self.checked["limits"]

    def getCurrencies(self):
        return self.checked["currencies"]

    def getGroups(self):
        return []

    def getSeats(self):
        return {"from": 2, "to": 6}


def test_legacy_round_trip_parity() -> None:
    caps = capabilities_from_display("cash", CASH_DISPLAY)
    options = {
        "sites": ["PokerStars", "Winamax"],
        "games": ["holdem", "omahahi"],
        "stakes": ["nl:200", "pl:100"],
        "currencies": ["EUR", "USD"],
        "groups": [],
    }
    legacy = FakeLegacy(sites=["PokerStars", "Winamax"], games=["omahahi"], limits=[], currencies=["EUR"])
    state = from_legacy(legacy, caps, options)
    assert state.get("sites") == Selection.all()
    assert state.get("games") == Selection.subset(["omahahi"])
    assert state.get("stakes") == Selection.none()
    assert state.get("seats") == RangeValue(2, 6)
    back = to_legacy(state, caps, options)
    assert back["getSites"] == ["PokerStars", "Winamax"]
    assert back["getGames"] == ["omahahi"]
    assert back["getLimits"] == []
    assert back["getCurrencies"] == ["EUR"]
    assert back["getSeats"] == {"from": 2, "to": 6}


def test_state_is_hashable_and_order_independent() -> None:
    a = FilterState.of({"x": 1, "y": 2})
    b = FilterState.of({"y": 2, "x": 1})
    assert a == b and hash(a) == hash(b)


def _both_scopes() -> FilterController:
    caps = capabilities_from_display(
        "both", {"Heroes": True, "Tourney": True, "Limits": True, "TourneyBuyin": True, "Dates": True}
    )
    return FilterController(caps)


def test_requested_scope_is_tracked_apart_from_the_draft_scope() -> None:
    ctl = _both_scopes()
    ctl.set_value("stakes", Selection.subset(["nl:200"]))
    request = ctl.apply()
    ctl.set_scope(Scope.TOURNAMENT)
    assert ctl.is_dirty  # the queried population is still the cash one
    assert ctl.requested_scope is Scope.CASH and request.scope is Scope.CASH
    assert [c.criterion for c in ctl.active_filters()] == ["stakes"]
    assert ctl.value("stakes", requested=True) == Selection.subset(["nl:200"])
    assert ctl.apply().scope is Scope.TOURNAMENT
    assert not ctl.is_dirty and ctl.active_filters() == ()


def test_cards_value_is_frozen_against_later_edits() -> None:
    ctl = FilterController(capabilities_from_display("cash", {"Heroes": True, "Cards": True}))
    cards = {"AA": True, "KK": False}
    ctl.set_value("cards", cards)
    request = ctl.apply()
    cards["QQ"] = True
    ctl.value("cards")  # reading must not hand out something mutable
    assert not ctl.is_dirty
    assert dict(request.state.get("cards")) == {"AA": True, "KK": False}
    assert hash(request.state) is not None


def test_replace_draft_keeps_valid_values_and_reports_the_rest() -> None:
    controller = FilterController(capabilities_from_display("t", {"Dates": True, "Games": True, "UseType": "ring"}))
    state = FilterState.of(
        {
            "games": Selection.subset(["holdem"]),
            "period": PeriodValue("custom", "2026-05-02", "2026-05-01"),  # mid-edit: ends before it starts
            "buyin": Selection.subset(["x"]),  # not a criterion of this report
        },
    )
    rejected = controller.replace_draft(state)
    assert rejected == ("period",)
    assert controller.draft.get("games") == Selection.subset(["holdem"])
    assert controller.draft.get("buyin") is None
    assert controller.is_dirty
    calls: list[int] = []
    controller.subscribe(lambda: calls.append(1))
    controller.replace_draft(state)  # same again: nothing to announce
    assert not calls


def test_the_requested_and_displayed_populations_are_tracked_apart() -> None:
    """An apply is a request; only an answer makes a population the displayed one (#1087)."""
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    ctl.set_value("currencies", Selection.subset(["EUR"]))
    request = ctl.apply()
    assert ctl.requested is request and ctl.displayed is None
    assert ctl.status is LoadStatus.LOADING

    assert ctl.mark_displayed(request)
    assert ctl.displayed is request and ctl.is_displayed(request)
    assert ctl.status is LoadStatus.LOADED and ctl.failure == ""


def test_a_request_carries_its_hero_and_the_window_it_resolved() -> None:
    """The load is immutable: hero, scope and dates are frozen with the request (#1087)."""
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    request = ctl.apply(hero="alice on PokerStars", window=("2026-05-01 00:00:00", "2026-05-02 00:00:00"))
    assert request.hero == "alice on PokerStars"
    assert request.window == ("2026-05-01 00:00:00", "2026-05-02 00:00:00")
    assert request.scope is Scope.CASH
    # A later edit is not what the request asked for.
    ctl.set_value("currencies", Selection.subset(["EUR"]))
    assert "currencies" not in request.state.criteria()


def test_an_answer_for_a_superseded_request_is_refused() -> None:
    """A then B, with A late: A's answer describes a population nobody is looking at."""
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    first = ctl.apply()
    ctl.set_value("currencies", Selection.subset(["EUR"]))
    second = ctl.apply()

    assert not ctl.mark_displayed(first)
    assert ctl.displayed is None and ctl.status is LoadStatus.LOADING
    assert ctl.mark_displayed(second)
    assert ctl.displayed is second and not ctl.is_displayed(first)


def test_a_failed_load_keeps_the_previously_displayed_population() -> None:
    """A failure is not an empty result: the view, and the population it shows, stand."""
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    ctl.set_value("currencies", Selection.subset(["EUR"]))
    first = ctl.apply()
    ctl.mark_displayed(first)

    ctl.set_value("currencies", Selection.subset(["USD"]))
    second = ctl.apply()
    assert ctl.mark_failed(second, "the connection dropped")
    assert ctl.displayed is first and not ctl.is_displayed(second)
    assert ctl.status is LoadStatus.FAILED and ctl.failure == "the connection dropped"
    # The edit the failed load was for is still pending against what is on screen.
    assert ctl.differs_from_displayed(ctl.draft, ctl.scope)
    assert not ctl.is_dirty  # it was requested; it is only not shown


def test_a_cancelled_load_leaves_the_displayed_population_alone() -> None:
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    first = ctl.apply()
    ctl.mark_displayed(first)
    second = ctl.apply()
    assert ctl.mark_cancelled(second)
    assert ctl.displayed is first
    assert ctl.status is LoadStatus.CANCELLED


def test_an_empty_result_is_an_answer_about_its_population() -> None:
    """Nothing matched is a result: the requested population becomes the displayed one."""
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    ctl.set_value("currencies", Selection.none())
    request = ctl.apply()
    assert ctl.mark_displayed(request)
    assert ctl.displayed is request and ctl.status is LoadStatus.LOADED
    assert [(chip.criterion, chip.count) for chip in ctl.active_filters()] == [("currencies", 0)]


def test_a_report_showing_another_tabs_selection_forgets_its_own() -> None:
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    request = ctl.apply()
    ctl.mark_displayed(request)
    ctl.clear_displayed()
    assert ctl.displayed is None and not ctl.is_displayed(request)
    assert ctl.requested is request  # what was asked for is still what an answer would be for


def test_a_failure_of_an_older_request_cannot_change_the_status() -> None:
    ctl = FilterController(capabilities_from_display("cash", CASH_DISPLAY))
    first = ctl.apply()
    second = ctl.apply()
    ctl.mark_displayed(second)
    assert not ctl.mark_failed(first, "late")
    assert ctl.status is LoadStatus.LOADED
    assert not ctl.mark_cancelled(first)
    assert ctl.status is LoadStatus.LOADED
