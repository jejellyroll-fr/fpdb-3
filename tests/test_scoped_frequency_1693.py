"""Study comparison preserves its selected population and return context."""

from dataclasses import replace
from decimal import Decimal as D

import pytest

from fpdb_3_legacy.research_matched_frequency import FieldDecision, ObservedDecision
from fpdb_3_legacy.research_preflop_opportunities import BU_UNOPENED
from fpdb_3_legacy.research_scoped_frequency import ComparisonScope, scoped_frequency
from tests.test_matched_frequency_1693 import FOLD, RAISE, context, reference


def setup_comparison(monkeypatch, *, matches=True):
    from fpdb_3_legacy import research_scoped_frequency as scoped

    scope = ComparisonScope(BU_UNOPENED, {"game": ["omahahi"]})
    observed = tuple(ObservedDecision(context(i), action) for i, action in enumerate((RAISE, RAISE, FOLD)))
    replies = (reference(0, "0.2"), reference(1, "0.8")) if matches else ()
    monkeypatch.setattr(scoped, "references_from_advisor", lambda *args, **kwargs: (observed, replies))
    document = {"selection": {"spots": [BU_UNOPENED], "filters": {"game": ["omahahi"]}},
                "decisions": [{"spot": BU_UNOPENED}] * 3}
    field = [FieldDecision(10, 0, scope.token, False, FOLD),
             FieldDecision(10, 1, scope.token, False, RAISE),
             FieldDecision(11, 0, scope.token, True, RAISE)]
    return scope, document, field


def compare(scope, document, field, back):
    return scoped_frequency(scope, document, {"content_hash": "manifest"}, {}, target="Raise",
                            generation="generation", context_id="context", rules_for=lambda _: None,
                            rake_for=lambda _: None, field_rows=field, return_context=back)


def test_scoped_comparison_keeps_field_and_return_when_no_matches(monkeypatch):
    scope, document, field = setup_comparison(monkeypatch)
    back = {"study": "original", "selection": ["BU"]}
    result = compare(scope, document, field, back)
    assert result.return_context is back
    assert (result.field.count, result.field.opportunities, result.field.excluded_hero) == (1, 2, 1)
    assert result.comparison.observed_rate == D(2) / 3
    assert result.comparison.matched_rate == 1
    assert result.comparison.expected_rate == D("0.5")
    assert result.comparison.delta == D("0.5")
    assert result.comparison.rows[2].reason == "missing_reference"
    setup_comparison(monkeypatch, matches=False)
    empty = compare(scope, document, field, back)
    assert empty.return_context is back and empty.field == result.field
    assert empty.comparison.observed_rate == result.comparison.observed_rate
    assert empty.comparison.delta is None


def test_reject_other_scopes_and_keep_missing_field_distinct(monkeypatch):
    scope, document, field = setup_comparison(monkeypatch)
    assert compare(scope, document, None, None).field is None
    assert compare(scope, document, [], None).field.opportunities == 0
    with pytest.raises(ValueError, match="field population"):
        compare(scope, document, [replace(field[0], public_scope="other")], None)
    document["selection"]["filters"]["game"] = ["holdem"]
    with pytest.raises(ValueError, match="selected scope"):
        compare(scope, document, field, None)


def test_scope_is_a_snapshot():
    filters = {"game": ["omahahi"]}
    scope = ComparisonScope(BU_UNOPENED, filters)
    token = scope.token
    filters["game"].append("holdem")
    scope.filters["game"].append("holdem")
    assert scope.token == token
    with pytest.raises(ValueError, match="unsupported"):
        _ = ComparisonScope("unknown", {}).token
