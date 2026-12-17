"""What a compact selector says when it is closed (#1089). Qt-free."""

from __future__ import annotations

import pytest

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.filter_presentation import (
    ALL,
    MANY,
    NONE,
    ONE,
    combined,
    format_label,
    period_label,
    range_text,
    summarize,
)
from fpdb_3_legacy.tourney_format import FORMAT_ALL, FORMAT_FREEZEOUT, FORMAT_KNOCKOUT


def test_all_and_none_are_words_and_hold_the_whole_list() -> None:
    assert summarize(ALL, ["Omaha", "Razz"]).text == "All"
    assert summarize(NONE, []).text == "None"
    assert summarize(ALL, ["Omaha"]).kind == ALL


def test_a_subset_of_one_names_that_value() -> None:
    summary = summarize("subset", ["Omaha Hi"])

    assert summary.kind == ONE
    assert summary.text == "Omaha Hi"
    assert summary.detail == "Omaha Hi"


def test_a_subset_of_several_counts_them_and_keeps_the_list_as_the_detail() -> None:
    summary = summarize("subset", ["Omaha Hi", "Razz", "Stud"])

    assert summary.kind == MANY
    assert summary.many
    assert summary.text == "3 selected"
    assert summary.detail.splitlines() == ["Omaha Hi", "Razz", "Stud"]


def test_an_empty_subset_is_none_never_all() -> None:
    """A subset with nothing in it matches nothing, and must not read as unrestricted."""
    summary = summarize("subset", [])

    assert summary.kind == NONE
    assert summary.text == "None"


def test_the_accessible_line_names_the_criterion_and_its_value() -> None:
    summary = summarize("subset", ["Omaha Hi", "Razz"])

    assert summary.named("Games") == "Games: 2 selected"
    assert summary.named("") == "2 selected"


def test_combined_leaves_the_value_alone_without_a_name() -> None:
    assert combined("Games", "All") == "Games: All"
    assert combined("", "All") == "All"


def test_a_period_is_named_as_the_sidebar_names_it() -> None:
    assert period_label(dp.LAST_7_DAYS) != dp.LAST_7_DAYS
    assert period_label("not-a-preset") == "not-a-preset"  # shown by its id, never dropped


def test_a_format_without_a_value_is_all_tournaments() -> None:
    assert format_label(None) == format_label(FORMAT_ALL)
    assert format_label(FORMAT_KNOCKOUT) != format_label(FORMAT_FREEZEOUT)


def test_a_range_reads_as_one_value_a_span_or_nothing() -> None:
    assert range_text(2, 6) == "2\u20136"
    assert range_text(6, 6) == "6"
    assert range_text(None, None) == "Any"
    assert "8" in range_text(8, None)


@pytest.mark.parametrize("mode", [ALL, NONE, "subset"])
def test_no_state_of_a_selector_is_an_empty_line(mode: str) -> None:
    assert summarize(mode, ["A", "B"]).text
