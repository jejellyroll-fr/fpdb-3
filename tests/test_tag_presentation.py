"""What a tag says and how it reads on screen, without Qt (#1083).

The three surfaces that used to describe a tag three different ways now share
this vocabulary, so these tests hold the words, the groups, the summaries and the
colour arithmetic that stand behind them.
"""

from __future__ import annotations

import pytest

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.filter_presentation import MANY, NONE, ONE
from fpdb_3_legacy.hand_annotation_model import TAG_ICON_KEYS, TAG_ORIGIN_PRESET, TAG_ORIGIN_USER, HandTag
from fpdb_3_legacy.tag_presentation import (
    ICON_MESSAGES,
    assignment_summary,
    group_label,
    icon_name,
    inline_tags,
    mark_color,
    review_label,
    tags_text,
    visual,
    visuals,
)

PALETTE = {"base": "#1b2026", "surface_panel": "#30363c", "window": "#30363c", "accent": "#b64fd8"}


def _tag(**kwargs: object) -> HandTag:
    fields: dict[str, object] = {"id": 1, "name": "Bluff", "color": "#7c3aed", "description": None}
    fields.update(kwargs)
    return HandTag(**fields)  # type: ignore[arg-type]


def test_a_tag_is_shown_with_the_icon_its_key_names() -> None:
    assert visual(_tag(icon_key="lightning")).icon == "lightning"


def test_a_tag_with_no_icon_or_an_unknown_one_is_shown_with_the_generic_one() -> None:
    assert visual(_tag(icon_key=None)).icon == "tag"
    assert visual(_tag(icon_key="not-a-key")).icon == "tag", "a key this build cannot draw is not drawn"


def test_every_bounded_icon_key_has_words_that_are_not_the_key() -> None:
    assert icon_name("warning") == "Warning"
    assert icon_name("circle-question") == "Question"
    assert icon_name("not-a-key") == "Tag", "an unknown key is spoken as the generic tag"
    assert set(ICON_MESSAGES) == set(TAG_ICON_KEYS), "the renderer can draw exactly the keys it can name"


def test_a_tag_is_announced_by_its_name_and_never_by_its_colour() -> None:
    shown = visual(_tag(name="Bluff", icon_key="lightning"))

    assert shown.accessible == "Bluff, Quick"
    assert shown.accessible.startswith(shown.name)


def test_a_tooltip_names_the_icon_the_group_and_the_description() -> None:
    shown = visual(_tag(name="Mistake", icon_key="warning", description="  river call  ", origin=TAG_ORIGIN_PRESET))

    assert shown.tooltip.splitlines() == ["Mistake \u2014 Warning", "river call", "Default tags"]


def test_a_tooltip_without_a_description_still_says_where_the_tag_comes_from() -> None:
    assert visual(_tag(name="Mine", description="   ", origin=TAG_ORIGIN_USER)).tooltip.splitlines() == [
        "Mine \u2014 Tag",
        "Your tags",
    ]


def test_the_two_groups_are_named_and_an_unknown_origin_reads_as_a_personal_tag() -> None:
    assert group_label(TAG_ORIGIN_PRESET) == "Default tags"
    assert group_label(TAG_ORIGIN_USER) == "Your tags"
    assert group_label("imported") == "Your tags"


def test_a_review_status_is_named_and_an_unknown_one_reads_as_to_review() -> None:
    assert review_label("reviewed") == "Reviewed"
    assert review_label("unreviewed") == "To review"
    assert review_label("elsewhere") == "To review"


def test_a_catalogue_keeps_the_order_the_repository_read() -> None:
    tags = [_tag(id=3, name="b"), _tag(id=1, name="a")]

    assert [shown.name for shown in visuals(tags)] == ["b", "a"]


def test_an_empty_assignment_says_none() -> None:
    summary = assignment_summary([])

    assert (summary.kind, summary.text) == (NONE, "None")
    assert summary.named("Tags") == "Tags: None"


def test_one_assigned_tag_names_it_and_several_count_them() -> None:
    one = assignment_summary(["Bluff"])
    many = assignment_summary(["Bluff", "Study"])

    assert (one.kind, one.text) == (ONE, "Bluff")
    assert many.kind == MANY and many.text == "2 selected"
    assert many.detail.splitlines() == ["Bluff", "Study"]
    assert many.named("Tags of this hand") == "Tags of this hand: 2 selected"


def test_blank_names_never_become_an_assigned_tag() -> None:
    assert assignment_summary(["", ""]).kind == NONE


def test_a_compact_row_spells_out_a_few_and_folds_the_rest() -> None:
    assert inline_tags(["a", "b", "c"]) == (("a", "b"), 1)
    assert inline_tags(["a", "b"]) == (("a", "b"), 0)
    assert inline_tags([]) == ((), 0)


def test_a_row_with_no_room_folds_every_tag_and_says_how_many() -> None:
    assert inline_tags(["a", "b"], 0) == ((), 2)
    assert inline_tags(["a"], -3) == ((), 1)


def test_tags_text_names_every_tag_on_one_line() -> None:
    assert tags_text(["Bluff", "", "Study"]) == "Bluff, Study"


def test_a_readable_accent_is_kept_as_it_is() -> None:
    assert mark_color("#7c3aed", ["#f8fafc"], "#b64fd8") == "#7c3aed"


def test_a_faint_accent_keeps_its_hue_and_is_moved_until_it_reads() -> None:
    shade = mark_color("#fff1a8", ["#f8fafc"], "#b64fd8")

    assert shade != "#fff1a8"
    assert color_contrast.contrast_ratio(shade, "#f8fafc") >= color_contrast.GRAPHIC_MIN


def test_an_accent_reads_on_every_surface_it_was_given() -> None:
    shade = mark_color("#0891b2", ["#1b2026", "#30363c", "#edf2f7"], "#b64fd8")

    for surface in ("#1b2026", "#30363c", "#edf2f7"):
        assert color_contrast.contrast_ratio(shade, surface) >= color_contrast.GRAPHIC_MIN


def test_a_tag_without_an_accent_borrows_the_theme_one() -> None:
    assert mark_color(None, ["#1b2026"], "#b64fd8") == color_contrast.readable_on(
        "#b64fd8", ["#1b2026"], color_contrast.GRAPHIC_MIN
    )


@pytest.mark.parametrize("broken", ["pink", "#12345", "", "#zzzzzz"])
def test_a_colour_the_catalogue_would_refuse_falls_back_to_the_theme_accent(broken: str) -> None:
    assert mark_color(broken, ["#1b2026"], "#b64fd8") == color_contrast.readable_on(
        "#b64fd8", ["#1b2026"], color_contrast.GRAPHIC_MIN
    )


def test_no_background_at_all_still_answers_a_colour() -> None:
    assert mark_color("#7c3aed", [], "#b64fd8").startswith("#")
