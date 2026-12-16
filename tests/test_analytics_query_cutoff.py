"""The strict before-time cutoff of the analytics compiler (#985).

A point-in-time population is "the hands that started *before* this instant".
Three properties make that a contract rather than a convention, and each of them
is a way the old HUD leaked the future:

* the bound is **strict** -- the hand at the instant, and every tie with it, is
  out, because a tie cannot be ordered;
* every compiled path applies it -- the count, the player money, the drill-down
  ids and the profit report -- so a numerator, its denominator and the hands
  behind them describe one population;
* no composition step can widen it -- ``Hands.id`` follows the order of import,
  so an id range is not a time bound and a cutoff query refuses one outright.

These tests compile only: no database is needed to know what a statement says,
which is also why the same assertions run for all three backends.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from fpdb_3_legacy import analytics_cache
from fpdb_3_legacy.analytics_profit import compile_profit_query, narrow_query
from fpdb_3_legacy.analytics_query import (
    PROVENANCE_START_TIME,
    Cutoff,
    Query,
    bound_value,
    compile_filters,
    compile_hand_ids,
    compile_query,
    cutoff_condition,
)

CUTOFF = datetime(2026, 5, 1, 12, 30, 0)
BOUND = "2026-05-01 12:30:00"

#: The three backends the engine compiles for, with their bind marker.
BACKENDS = (("sqlite", "?"), ("postgresql", "%s"), ("mysql", "%s"))


@pytest.mark.parametrize(("backend", "marker"), BACKENDS)
def test_the_bound_is_strict_on_every_backend(backend: str, marker: str) -> None:
    compiled = compile_query(Query(metric="opportunities", cutoff=Cutoff(CUTOFF)), marker, backend)

    assert f"H.startTime < {marker}" in compiled.sql
    assert f"H.startTime <= {marker}" not in compiled.sql
    # The bound is the first parameter of the statement, so the same query has
    # the same parameter order whichever backend answers it.
    assert compiled.params[0] == BOUND


def test_the_provenance_of_the_instant_is_recorded_not_guessed() -> None:
    assert Cutoff(CUTOFF).provenance == PROVENANCE_START_TIME
    with pytest.raises(ValueError, match="provenance"):
        cutoff_condition(Cutoff(CUTOFF, provenance="import_time"), "?")


def test_a_datetime_and_its_stored_form_bound_the_same_instant() -> None:
    assert bound_value(CUTOFF) == BOUND
    assert bound_value(BOUND) == BOUND


def test_a_local_instant_is_converted_to_the_stored_utc() -> None:
    """The stored column is naive UTC; a caller's zoned instant is not."""
    paris_afternoon = datetime(2026, 5, 1, 14, 30, 0, tzinfo=timezone(timedelta(hours=2)))

    assert bound_value(paris_afternoon) == BOUND


class TestTheReusablePredicate:
    """``hand_before`` is the filter form, and it is not ``date_to``."""

    def test_hand_before_is_strict_where_date_to_is_inclusive(self) -> None:
        strict, strict_params, strict_sources = compile_filters({"hand_before": CUTOFF}, "?", "sqlite")
        inclusive, inclusive_params, inclusive_sources = compile_filters({"date_to": CUTOFF}, "?", "sqlite")

        assert strict == ["H.startTime < ?"], strict
        assert "<=" in inclusive[0] and "<=" not in strict[0], inclusive
        # The strict bound is normalized to the stored form; ``date_to`` passes
        # its value through unchanged, which is the behaviour it always had.
        assert strict_params == [BOUND]
        assert inclusive_params == [CUTOFF]
        assert strict_sources == inclusive_sources == {"H"}

    def test_the_two_compose_without_widening(self) -> None:
        """A report may still ask for a day; the cutoff keeps the hard edge."""
        conditions, params, _sources = compile_filters(
            {"date_from": datetime(2026, 4, 1), "date_to": datetime(2026, 6, 1), "hand_before": CUTOFF},
            "?",
            "sqlite",
        )

        assert params[-1] == BOUND
        assert any(condition == "H.startTime < ?" for condition in conditions)


class TestEveryCompiledPath:
    """The population bound travels with the query, not with the caller."""

    def test_the_count_and_the_money_apply_the_same_bound(self) -> None:
        query = Query(metric="total_profit", cutoff=Cutoff(CUTOFF))
        compiled = compile_query(query, "%s", "postgresql")

        assert compiled.params[0] == BOUND
        assert compiled.player_sql is not None
        assert compiled.player_params[0] == BOUND
        assert "H.startTime < %s" in compiled.player_sql

    def test_the_drill_down_ids_respect_the_bound(self) -> None:
        compiled = compile_hand_ids(Query(metric="opportunities", cutoff=Cutoff(CUTOFF)), "?", "sqlite")

        assert "H.startTime < ?" in compiled.sql
        assert compiled.params == (BOUND,)

    def test_the_profit_report_is_bounded(self) -> None:
        compiled = compile_profit_query(Query(metric="total_profit", cutoff=Cutoff(CUTOFF)), "%s", "mysql")

        assert "H.startTime < %s" in compiled.sql
        assert compiled.params[0] == BOUND

    def test_a_narrowed_group_keeps_the_bound(self) -> None:
        """The drill-down of a group opens the hands that group counted."""
        wide = Query(metric="opportunities", filters={"street": "flop"}, cutoff=Cutoff(CUTOFF))

        narrowed = narrow_query(wide, {"street": "flop"})

        assert narrowed.cutoff == wide.cutoff
        assert "H.startTime < %s" in compile_query(narrowed, "%s", "mysql").sql

    def test_the_description_names_the_instant(self) -> None:
        compiled = compile_query(Query(metric="opportunities", cutoff=Cutoff(CUTOFF)), "?", "sqlite")

        assert BOUND in compiled.description
        assert "strictly before" in compiled.description


class TestNothingCanWidenIt:
    """What the bound protects against, one failure mode per test."""

    def test_an_import_order_bound_is_refused(self) -> None:
        """``hand_id_to`` is not a chronology: it is the order of import."""
        with pytest.raises(ValueError, match="order of import"):
            compile_query(Query(metric="opportunities", filters={"hand_id_to": 900}, cutoff=Cutoff(CUTOFF)))

    def test_a_replacing_composition_carries_the_bound(self) -> None:
        """``replace`` cannot drop a field, which is why the bound is one."""
        query = Query(metric="opportunities", cutoff=Cutoff(CUTOFF))

        composed = replace(query, filters={**query.filters, "date_to": datetime(2026, 6, 1)})

        assert composed.cutoff == query.cutoff
        compiled = compile_query(composed, "?", "sqlite")
        assert "H.startTime < ?" in compiled.sql
        assert "H.startTime <= ?" in compiled.sql
        assert compiled.params == (BOUND, datetime(2026, 6, 1))

    def test_a_widening_date_to_still_meets_the_bound(self) -> None:
        """A filter that says "later than the cutoff" cannot reach past it."""
        query = Query(metric="opportunities", filters={"date_from": datetime(2026, 6, 1)}, cutoff=Cutoff(CUTOFF))

        compiled = compile_query(query, "?", "sqlite")

        assert compiled.sql.count("H.startTime") == 2
        assert compiled.params == (BOUND, datetime(2026, 6, 1))


def test_an_unbounded_query_gains_no_condition() -> None:
    """The live paths keep the statements -- and the plans -- they had."""
    compiled = compile_query(Query(metric="opportunities"), "?", "sqlite")

    assert "H.startTime" not in compiled.sql
    assert compiled.params == ()


def test_an_instant_anchored_query_is_not_served_from_the_aggregate_cache() -> None:
    """A running total of a moving bound is not a point-in-time population."""
    assert analytics_cache.is_cacheable(Query(metric="opportunities")) is True
    assert analytics_cache.is_cacheable(Query(metric="opportunities", cutoff=Cutoff(CUTOFF))) is False
