"""Regression tests for editing an applied Study Explorer context."""

import pytest

from fpdb_3_legacy.research_study_context import ContextDraft, ContextEditor, ContextError


@pytest.mark.parametrize("value", ["oops", "NaN", "inf", "-inf", "1,234", "1.234", "1,2.3", "1e3", "-1"])
def test_invalid_numbers_never_replace_applied(value):
    editor = ContextEditor()
    editor.apply(ContextDraft(stake_min="0", stake_max="2"))
    before = editor.applied
    with pytest.raises(ContextError):
        editor.apply(ContextDraft(stake_min=value))
    assert editor.applied == before


@pytest.mark.parametrize("value,expected", [("", None), ("0", 0), ("1,5", 1.5), ("1.5", 1.5), ("0.125", .125)])
def test_localized_bounds(value, expected):
    assert ContextDraft(stake_min=value).validate().filters().get("stake_bb") == (
        None if expected is None else [expected, None]
    )


def test_inclusive_ranges_dates_and_side():
    applied = ContextDraft(hero=False, player=" Alice ", table_size=6, stake_min="0", stake_max="150",
                           date_from="2024-02-29", date_to="2024-03-01").validate()
    assert applied.filters() == {"max_seats": [6, 6], "hero": False, "player": "Alice", "stake_bb": [0, 150],
                                 "date_from": "2024-02-29", "date_to": "2024-03-01 23:59:59"}
    assert ContextDraft(stake_max="0").validate().filters()["stake_bb"] == [None, 0]


@pytest.mark.parametrize("draft", [ContextDraft(stake_min="2", stake_max="1"),
    ContextDraft(date_from="2023-02-29"), ContextDraft(date_from="2024-03-02", date_to="2024-03-01"),
    ContextDraft(date_to="2024-2-29"), ContextDraft(table_size=0)])
def test_invalid_ranges_and_dates(draft):
    with pytest.raises(ContextError):
        draft.validate()


def test_cancel_remove_reset_keep_fixed_constraints():
    editor = ContextEditor()
    editor.apply(ContextDraft(hero=False, stake_min="1", date_from="2024-02-29"))
    editor.draft.stake_min = "bad"
    editor.cancel()
    assert editor.draft.stake_min == "1"
    editor.remove("stake_bb")
    assert editor.applied.filters() == {"hero": False, "date_from": "2024-02-29"}
    editor.reset()
    assert editor.applied.filters() == {}
    with pytest.raises(ContextError):
        ContextDraft(table_size=9).validate(locked_table_size=6)
    assert ContextDraft().validate(locked_table_size=6).filters()["max_seats"] == [6, 6]


def test_named_hero_conflict_is_explicit():
    with pytest.raises(ContextError):
        ContextDraft(hero=False, player="Hero").validate(known_hero_name="Hero")
    assert ContextDraft(hero=False, player="Villain").validate(known_hero_name="Hero").filters()["hero"] is False
