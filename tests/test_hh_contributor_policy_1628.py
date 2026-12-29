"""Contributor privacy choices and local preview annotations (#1628)."""

import pytest

from fpdb_3_legacy.hh_contributor_policy import (
    Category,
    ContributorPolicy,
    PolicyError,
    PreviewSpan,
    PreviewWriter,
    Treatment,
    contributor_policy,
    eligible_choices,
)

PROFILE = "pokerstars_tournament_en"


def test_required_and_retained_rules_are_explained():
    rules = {rule.category: rule for rule in ContributorPolicy(PROFILE).rules()}
    assert rules[Category.HERO].treatment == Treatment.REQUIRED
    assert rules[Category.CHAT].treatment == Treatment.REQUIRED
    assert rules[Category.STAKES].treatment == Treatment.RETAINED
    assert all(rule.explanation for rule in rules.values())
    assert eligible_choices(PROFILE) == (Category.TIME,)


@pytest.mark.parametrize("category", ["names", "hero", "hand_ids", "tournament_ids", "table_ids", "metadata", "chat"])
def test_required_masks_cannot_be_disabled_by_worker_or_preferences(category):
    with pytest.raises(PolicyError, match="required protection"):
        contributor_policy(PROFILE, {category: False})


@pytest.mark.parametrize(
    "profile,choices,shift",
    [
        ("fixture", {}, None),
        ("unknown", {}, None),
        (PROFILE, {"unknown": True}, None),
        (PROFILE, {"cards": True}, None),
        (PROFILE, {"names": 1}, None),
        (PROFILE, {"time": True}, None),
        (PROFILE, {"time": False}, 3600),
        (PROFILE, {}, True),
        (PROFILE, [], None),
    ],
)
def test_invalid_requests_fail_closed(profile, choices, shift):
    with pytest.raises(PolicyError):
        contributor_policy(profile, choices, time_shift_seconds=shift)


def test_supported_time_shift_is_explicit():
    policy = contributor_policy(PROFILE, {"names": True, "time": True, "prizes": False}, time_shift_seconds=-3600)
    assert policy.time_shift_seconds == -3600
    assert contributor_policy(PROFILE).time_shift_seconds is None


def test_preview_tracks_normalized_qt_offsets_and_removed_lines():
    writer = PreviewWriter()
    writer.unchanged("🙂\r")
    writer.unchanged("\n")
    writer.masked(Category.NAMES, "Hero")
    writer.unchanged(" : ")
    writer.masked(Category.NAMES, "É2")
    writer.removed_line(Category.CHAT)
    preview = writer.finish()
    assert preview.text == "🙂\nHero : É2"
    assert preview.spans == (PreviewSpan(Category.NAMES, 3, 7), PreviewSpan(Category.NAMES, 10, 12))
    assert dict(preview.counts) == {Category.NAMES: 2, Category.CHAT: 1}
    assert dict(preview.removed_lines) == {Category.CHAT: 1}
    assert "Hero" not in repr(preview)


def test_preview_rejects_unrecognized_or_retained_categories():
    writer = PreviewWriter()
    with pytest.raises(PolicyError):
        writer.masked("private name", "x")
    with pytest.raises(PolicyError):
        writer.removed_line(Category.CARDS)


@pytest.mark.qt
def test_preview_spans_match_qtextcursor(qapp):
    from PySide6.QtGui import QTextCursor, QTextDocument

    writer = PreviewWriter()
    writer.unchanged("🙂\r\n")
    writer.masked(Category.NAMES, "Héro")
    preview = writer.finish()
    document = QTextDocument()
    document.setPlainText(preview.text)
    span = preview.spans[0]
    cursor = QTextCursor(document)
    cursor.setPosition(span.start)
    cursor.setPosition(span.end, QTextCursor.MoveMode.KeepAnchor)
    assert cursor.selectedText() == "Héro"
