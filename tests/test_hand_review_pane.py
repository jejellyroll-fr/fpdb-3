"""The Replayer's review pane and the session review counts (#973, #977)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from fpdb_3_legacy.hand_review_counts import SessionReview, session_reviews
from tests.bookmark_db import open_bookmark_db
from tests.test_hand_bookmarks import _hand_ids


def test_session_counts_are_exact_distinct_hands(db) -> None:
    a, b, c, d = _hand_ids(db)[:4]
    repo = HandBookmarkRepository(db)
    for hand in (a, b, c):
        repo.mark(hand)
    repo.set_review_status(b, REVIEW_REVIEWED)
    repo.assign_tag(a, "bluff")
    repo.assign_tag(a, "river")  # two tags: still one favorite

    reviews = session_reviews(repo, [(a, b, d), (c, c, a), ()])

    assert reviews == [
        SessionReview(favorites=(a, b), to_review=(a,)),
        SessionReview(favorites=(c, a), to_review=(c, a)),
        SessionReview(),
    ]


def test_reviewing_never_removes_the_favorite(db) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    repo.set_review_status(hand, REVIEW_REVIEWED)
    (review,) = session_reviews(repo, [(hand,)])
    assert review.favorites == (hand,) and review.to_review == ()


@pytest.fixture
def db(tmp_path: Path):
    yield from open_bookmark_db(tmp_path)


@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def pane(request, db):
    request.getfixturevalue("qapp")  # the widget needs the application, which it never touches directly
    from fpdb_3_legacy.hand_review_pane import HandReviewPane

    widget = HandReviewPane(HandBookmarkRepository(db))
    widget.show()
    yield widget
    widget.close()


@pytest.mark.qt
def test_an_unstored_hand_explains_why_it_cannot_be_annotated(pane) -> None:
    pane.set_hand(None, "not stored")
    assert not pane.favorite.isEnabled()
    assert pane.message.text() == "not stored"


@pytest.mark.qt
def test_favorite_note_and_status_persist_and_survive_reopening(pane, db) -> None:
    hand = _hand_ids(db)[0]
    pane.set_hand(hand)
    assert not pane.note.isEnabled()

    pane.favorite.click()
    assert HandBookmarkRepository(db).is_marked(hand)
    assert pane.note.isEnabled()

    pane.note.setPlainText("héros « bluff » ♠")
    pane.reviewed.setChecked(True)
    assert pane.dirty and pane.save_button.isEnabled()
    assert pane.save()
    assert not pane.dirty

    pane.set_hand(None)
    pane.set_hand(hand)  # close and reopen
    bookmark = HandBookmarkRepository(db).get(hand)
    assert bookmark is not None and bookmark.note == "héros « bluff » ♠"
    assert bookmark.review_status == REVIEW_REVIEWED
    assert pane.note.toPlainText() == "héros « bluff » ♠" and pane.reviewed.isChecked()


@pytest.mark.qt
def test_a_draft_never_lands_on_the_next_hand(pane, db) -> None:
    first, second = _hand_ids(db)[:2]
    repo = HandBookmarkRepository(db)
    repo.mark(first)
    repo.mark(second)
    pane.set_hand(first)
    pane.note.setPlainText("for the first")

    assert pane.settle()  # saved to the hand it was typed for
    pane.set_hand(second)

    assert repo.get(first).note == "for the first"  # type: ignore[union-attr]
    assert repo.get(second).note == ""  # type: ignore[union-attr]
    assert pane.note.toPlainText() == ""


@pytest.mark.qt
def test_a_failed_save_keeps_the_draft_and_asks_before_leaving(pane, db, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    hand = _hand_ids(db)[0]
    HandBookmarkRepository(db).mark(hand)
    pane.set_hand(hand)
    pane.note.setPlainText("precious")

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(HandBookmarkRepository, "set_note_and_status", broken)
    answers = iter([QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: next(answers))

    assert not pane.settle()  # the user stays: the hand and the draft are kept
    assert pane.note.toPlainText() == "precious" and pane.dirty
    assert pane.settle()  # the user discards it
    assert not pane.dirty and pane.note.toPlainText() == "", "a discarded draft is really gone"


@pytest.mark.qt
def test_unmarking_a_hand_with_a_note_asks_first(pane, db, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    repo.set_note(hand, "keep me")
    pane.set_hand(hand)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.No)

    pane.favorite.click()

    assert repo.is_marked(hand) and pane.favorite.isChecked()


@pytest.mark.qt
def test_unmarking_asks_about_an_unsaved_note_and_keeps_the_draft(pane, db, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)  # no stored note, no tags: only the draft is at stake
    pane.set_hand(hand)
    pane.note.setPlainText("typed, not saved")
    asked: list[bool] = []

    def decline(*_args, **_kwargs):
        asked.append(True)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)

    pane.favorite.click()

    assert asked, "the unsaved note must be part of the confirmation"
    assert repo.is_marked(hand) and pane.favorite.isChecked()
    assert pane.note.toPlainText() == "typed, not saved", "declining keeps the draft"


@pytest.mark.qt
def test_unmarking_a_plain_favorite_does_not_ask(pane, db, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    pane.set_hand(hand)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: pytest.fail("nothing to lose: no question"))

    pane.favorite.click()

    assert not repo.is_marked(hand)


@pytest.mark.qt
def test_the_note_is_out_of_sight_until_asked_for_and_the_signal_reports_saves(pane, db) -> None:
    hand = _hand_ids(db)[0]
    seen: list[int] = []
    pane.annotations_changed.connect(seen.append)
    pane.set_hand(hand)
    pane.favorite.click()
    assert seen == [hand]
    assert not pane.note_popup.isVisible()
    pane.note_button.click()
    assert pane.note_popup.isVisible()


@pytest.mark.qt
def test_the_controls_are_one_line_of_small_icons(pane, db) -> None:
    """#977: a discreet cluster, not a form with full-width rows."""
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    for tag in repo.list_tags():
        repo.assign_tag(hand, tag.name)  # more tags than the control draws
    pane.set_hand(hand)
    pane.adjustSize()

    controls = (pane.favorite, pane.tags_picker, pane.note_button, pane.reviewed)
    assert {control.y() for control in controls} == {0}
    assert all(24 <= control.height() <= 32 for control in controls)
    assert pane.sizeHint().height() <= 32 and pane.sizeHint().width() <= 260
    assert all(control.toolTip() and control.accessibleName() for control in controls)


@pytest.mark.qt
@pytest.mark.parametrize("rule", ["", "QToolButton { height: 36px; margin: 3px; }"], ids=["bare", "theme"])
def test_the_frame_of_every_icon_is_whole_whatever_the_theme_gives_a_tool_button(pane, rule) -> None:
    """A theme's height overruled the widget's and cut the bottom of each frame."""
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    host = QWidget()
    QVBoxLayout(host).addWidget(pane)
    host.setStyleSheet(rule)
    host.show()

    for control in (pane.favorite, pane.tags_picker, pane.note_button, pane.reviewed):
        image = control.grab().toImage()
        middle = image.width() // 4
        top, bottom = image.pixelColor(middle, 0), image.pixelColor(middle, image.height() - 1)
        assert control.height() == 28
        assert top == bottom, "the frame is drawn at the top and at the bottom"
        assert top != image.pixelColor(middle, 3), "and it is a frame, not the background"
    pane.setParent(None)


@pytest.mark.qt
def test_leaving_the_note_editor_saves_the_note(pane, db) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    pane.set_hand(hand)
    seen: list[bool] = []
    pane.busy_changed.connect(seen.append)

    pane.note_button.click()
    assert seen == [True], "playback waits: what is typed is about the hand on screen"
    pane.note.setPlainText("typed")
    assert pane.dirty and pane.save_button.isEnabled()
    pane.note_popup.close()  # Escape and a click outside both end here

    assert repo.get(hand).note == "typed"  # type: ignore[union-attr]
    assert seen == [True, False] and not pane.dirty
    assert "typed" not in pane.note_button.toolTip(), "a private note is never shown on the window"


@pytest.mark.qt
def test_a_note_that_cannot_be_saved_stays_a_draft_and_says_so(pane, db, monkeypatch) -> None:
    hand = _hand_ids(db)[0]
    HandBookmarkRepository(db).mark(hand)
    pane.set_hand(hand)
    events: list[str] = []
    pane.busy_changed.connect(lambda busy: events.append(f"busy={busy}"))
    pane.stay_paused.connect(lambda: events.append("stay"))

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(HandBookmarkRepository, "set_note_and_status", broken)
    pane.note_button.click()
    pane.note.setPlainText("precious")
    pane.note_popup.close()

    assert pane.dirty and pane.note.toPlainText() == "precious"
    assert not pane.message.isHidden() and pane.message.text()
    assert events == ["busy=True", "stay", "busy=False"]


@pytest.mark.qt
def test_the_review_tick_is_saved_by_its_click(pane, db, monkeypatch) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    pane.set_hand(hand)

    pane.reviewed.click()
    assert repo.get(hand).review_status == REVIEW_REVIEWED  # type: ignore[union-attr]

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(HandBookmarkRepository, "set_note_and_status", broken)
    pane.reviewed.click()
    assert pane.reviewed.isChecked(), "the tick shows what is stored"
    assert not pane.message.isHidden()


@pytest.mark.qt
def test_a_new_tag_is_created_on_the_hand_and_the_field_is_ready_again(pane, db) -> None:
    hand = _hand_ids(db)[0]
    pane.set_hand(hand)
    field = pane.tags_picker.view().new_tag
    field.setText("river spot")

    field.returnPressed.emit()

    bookmark = HandBookmarkRepository(db).get(hand)
    assert bookmark is not None and bookmark.tags == ("river spot",)
    assert field.text() == ""


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_the_replayer_stays_on_the_hand_when_the_draft_cannot_be_settled() -> None:
    from types import SimpleNamespace

    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter  # __new__ is implicitly static
    replayer.handlist = [11, 12]
    replayer.handidx = 0
    replayer.review_pane = SimpleNamespace(settle=lambda: False)  # type: ignore[assignment]

    replayer.play_hand(1)

    assert replayer.handidx == 0


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_the_replayer_settles_the_draft_even_when_the_same_index_is_reloaded() -> None:
    """A second double-click on the hand on screen, or a replaced list, reloads the pane: settle first."""
    from types import SimpleNamespace

    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    settled: list[bool] = []

    def settle() -> bool:
        settled.append(True)
        return False  # the draft cannot be settled: the replayer must stay put

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter  # __new__ is implicitly static
    replayer.handlist = [11, 12]
    replayer.handidx = 1
    replayer.review_pane = SimpleNamespace(settle=settle)  # type: ignore[assignment]

    replayer.play_hand(1)  # the index already shown

    assert settled == [True]
    assert replayer.handidx == 1


@pytest.mark.qt
def test_a_failed_unmark_read_keeps_the_draft(pane, db, monkeypatch) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    pane.set_hand(hand)
    pane.note.setPlainText("typed, not saved")

    def broken(*_args, **_kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(pane.repo, "get", broken)
    pane.favorite.click()

    assert pane.note.toPlainText() == "typed, not saved"
    assert pane.dirty
    assert pane.favorite.isChecked(), "the box goes back to the stored state"


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_autoplay_stays_paused_when_the_draft_cannot_be_settled() -> None:
    from types import SimpleNamespace

    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter  # __new__ is implicitly static
    replayer.handlist = [11, 12]
    replayer.handidx = 0
    replayer.playing = True
    paused: list[bool] = []
    replayer.play_clicked = lambda _state: paused.append(True) or setattr(replayer, "playing", False)  # type: ignore[method-assign,func-returns-value]
    replayer.review_pane = SimpleNamespace(settle=lambda: False, dirty=True)  # type: ignore[assignment]

    replayer.play_hand(1)

    assert paused == [True]
    assert not replayer.playing
    assert replayer.handidx == 0


@pytest.mark.qt
def test_a_failed_favorite_change_shows_why(pane, db, monkeypatch) -> None:
    hand = _hand_ids(db)[0]
    pane.set_hand(hand)  # loads normally: the message label is hidden

    def broken(*_args, **_kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(pane.repo, "mark", broken)
    pane.favorite.click()

    assert not pane.message.isHidden() and pane.message.text()
    assert not pane.favorite.isChecked()


@pytest.mark.qt
def test_the_unmark_confirmation_holds_playback_while_it_is_open(pane, db, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    repo.set_note(hand, "keep me")
    pane.set_hand(hand)
    seen: list[bool] = []
    pane.busy_changed.connect(seen.append)
    during: list[list[bool]] = []

    def decline(*_a, **_k):
        during.append(list(seen))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    pane.favorite.click()

    assert during == [[True]] and seen == [True, False]


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_the_replayer_pauses_for_a_review_dialog_and_resumes_after() -> None:
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter  # __new__ is implicitly static
    replayer.playing = True
    toggles: list[bool] = []

    def toggle(_state) -> None:
        replayer.playing = not replayer.playing
        toggles.append(replayer.playing)

    replayer.play_clicked = toggle  # type: ignore[method-assign]

    replayer._review_dialog_busy(True)  # pylint: disable=protected-access
    assert not replayer.playing
    replayer._review_dialog_busy(False)  # pylint: disable=protected-access
    assert replayer.playing and toggles == [False, True]

    replayer._review_dialog_busy(True)  # pylint: disable=protected-access
    replayer._keep_playback_paused()  # pylint: disable=protected-access
    replayer._review_dialog_busy(False)  # pylint: disable=protected-access
    assert not replayer.playing, "a kept draft leaves playback paused"


@pytest.mark.qt
def test_a_tag_is_applied_at_once_and_the_unsaved_note_is_kept(pane, db) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    pane.set_hand(hand)
    pane.note.setPlainText("typed but not saved")
    seen: list[int] = []
    pane.annotations_changed.connect(seen.append)
    tag = repo.create_tag("thin value")

    pane._tag_toggled(tag.id, True)  # pylint: disable=protected-access

    bookmark = repo.get(hand)
    assert bookmark is not None and bookmark.tags == ("thin value",)
    assert pane.note.toPlainText() == "typed but not saved", "a tag write is no reason to reload the draft"
    assert pane.dirty and seen == [hand]
    assert pane.tags_picker.assigned() == (tag.id,)
    assert "thin value" in pane.tags_picker.toolTip()


@pytest.mark.qt
def test_tagging_a_stored_hand_that_is_not_a_favorite_marks_it(pane, db) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    pane.set_hand(hand)
    assert pane.tags_picker.isEnabled(), "a stored hand can be tagged without marking it first"
    assert not pane.note.isEnabled(), "the note still needs a favorite"
    tag = repo.create_tag("thin value")

    pane._tag_toggled(tag.id, True)  # pylint: disable=protected-access

    assert repo.is_marked(hand)
    assert pane.favorite.isChecked() and pane.note.isEnabled()
    assert pane.tags_picker.assigned() == (tag.id,)


@pytest.mark.qt
def test_clearing_the_tags_keeps_the_favorite_and_the_note(pane, db) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    repo.set_note(hand, "keep me")
    repo.assign_tag(hand, "thin value")
    pane.set_hand(hand)

    pane.clear_tags()

    bookmark = repo.get(hand)
    assert bookmark is not None and (bookmark.tags, bookmark.note) == ((), "keep me")
    assert repo.is_marked(hand)
    assert pane.tags_picker.assigned() == ()
    assert not pane.tags_picker.view().clear_button.isEnabled(), "nothing left to clear"


@pytest.mark.qt
def test_a_failed_tag_write_is_reported_and_the_list_goes_back(pane, db, monkeypatch) -> None:
    hand = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    pane.set_hand(hand)
    tag = repo.create_tag("thin value")

    def broken(*_args, **_kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(HandBookmarkRepository, "set_tag_ids", broken)
    pane._tag_toggled(tag.id, True)  # pylint: disable=protected-access

    assert not pane.message.isHidden() and pane.message.text()
    assert pane.tags_picker.assigned() == (), "the picker shows what is stored, not what was attempted"


@pytest.mark.qt
def test_an_unstored_hand_offers_no_tag_controls_and_says_why(pane) -> None:
    pane.set_hand(None, "not stored")

    assert not pane.tags_picker.isEnabled()
    controls = (pane.favorite, pane.tags_picker, pane.note_button, pane.reviewed)
    assert not any(control.isEnabled() for control in controls)
    assert {control.toolTip() for control in controls} == {"not stored"}, "a disabled control explains itself"
    assert pane.message.isHidden(), "a hand that is not stored is not a failure"
    assert pane.message.text() == "not stored"


@pytest.mark.qt
def test_the_open_tag_picker_holds_playback_until_it_closes(pane, db) -> None:
    hand = _hand_ids(db)[0]
    HandBookmarkRepository(db).mark(hand)
    pane.set_hand(hand)
    seen: list[bool] = []
    pane.busy_changed.connect(seen.append)

    pane.tags_picker.popupOpenChanged.emit(True)
    assert seen == [True], "a hand must not change under an open list: a toggle names the hand it showed"

    pane.tags_picker.popupOpenChanged.emit(False)
    assert seen == [True, False]


@pytest.mark.qt
def test_the_picker_and_the_manager_it_opens_release_playback_once(pane, db, monkeypatch) -> None:
    hand = _hand_ids(db)[0]
    HandBookmarkRepository(db).mark(hand)
    pane.set_hand(hand)
    seen: list[bool] = []
    pane.busy_changed.connect(seen.append)
    monkeypatch.setattr("fpdb_3_legacy.hand_review_pane.TagManagerDialog.exec", lambda _self: 0)

    pane.tags_picker.popupOpenChanged.emit(True)
    pane.manage_tags()
    assert seen == [True], "the catalogue dialog closing behind the list must not resume playback"

    pane.tags_picker.popupOpenChanged.emit(False)
    assert seen == [True, False]


@pytest.mark.qt
def test_the_tag_manager_holds_playback_and_stays_paused_when_the_draft_cannot_be_saved(pane, db, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    hand = _hand_ids(db)[0]
    HandBookmarkRepository(db).mark(hand)
    pane.set_hand(hand)
    pane.note.setPlainText("typed")

    def broken(*_args, **_kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(pane.repo, "set_note_and_status", broken)
    events: list[str] = []
    pane.busy_changed.connect(lambda busy: events.append(f"busy={busy}"))
    pane.stay_paused.connect(lambda: events.append("stay"))

    def keep(*_a, **_k):
        events.append("asked")
        return QMessageBox.StandardButton.No

    def no_dialog(*_a, **_k) -> None:
        events.append("opened")
        raise AssertionError("the catalogue must not open while the draft is unsaved")

    monkeypatch.setattr(QMessageBox, "question", keep)
    monkeypatch.setattr("fpdb_3_legacy.hand_review_pane.TagManagerDialog.exec", no_dialog)
    pane.manage_tags()

    assert events == ["busy=True", "asked", "stay", "busy=False"]
    assert pane.note.toPlainText() == "typed"
