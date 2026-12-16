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
def test_a_folded_pane_hides_its_body_and_the_signal_reports_saves(pane, db) -> None:
    hand = _hand_ids(db)[0]
    seen: list[int] = []
    pane.annotations_changed.connect(seen.append)
    assert not pane.body.isVisible()  # folded by default
    pane.toggle.click()
    assert pane.body.isVisible()
    pane.set_hand(hand)
    pane.favorite.click()
    assert seen == [hand]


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
def test_the_tags_editor_holds_playback_across_the_settlement_and_stays_paused(pane, db, monkeypatch) -> None:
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

    monkeypatch.setattr(QMessageBox, "question", keep)
    pane._edit_tags()  # pylint: disable=protected-access

    assert events == ["busy=True", "asked", "stay", "busy=False"]
    assert pane.note.toPlainText() == "typed"
