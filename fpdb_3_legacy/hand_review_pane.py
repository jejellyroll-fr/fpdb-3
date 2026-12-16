"""The Replayer's review pane: favorite, tags, note and review status of a hand (#973, #977).

A compact, collapsible pane over :class:`HandBookmarkRepository`. It never
touches how the hand is replayed.

Persistence is explicit. Marking, unmarking and the tags are saved at once; the
note and the Reviewed status are a draft kept until **Save**. The draft belongs
to the hand it was typed for: :meth:`set_hand` is the only place the target
changes, and a draft is saved or dropped (never carried over) before it does, so
an edit can neither land on the next hand nor be lost without being asked about.
A failed save keeps the draft and the current hand (:meth:`settle` returns False),
which the Replayer takes as "stay on this hand".
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hand_bookmark_dialogs import HandTagsDialog, confirm_favorite_removal
from fpdb_3_legacy.hand_bookmarks import (
    REVIEW_REVIEWED,
    REVIEW_UNREVIEWED,
    BookmarkError,
    HandBookmark,
    HandBookmarkRepository,
)
from fpdb_3_legacy.hand_review_actions import HandReviewService, StaleAnnotationState
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("db")


class HandReviewPane(QWidget):  # pylint: disable=too-many-instance-attributes  # a form: one attribute per control
    """Edit the annotations of the stored hand on screen."""

    #: A hand's bookmark changed (marked, unmarked, tagged, saved): its id.
    annotations_changed = Signal(int)
    # True while a dialog of the pane is open: whoever plays hands behind it must wait.
    busy_changed = Signal(bool)
    # The user kept a draft that could not be saved: playback must stay paused.
    stay_paused = Signal()

    def __init__(self, repo: HandBookmarkRepository | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("handReviewPane")
        self.repo = repo
        self.hand_id: int | None = None
        self._bookmark: HandBookmark | None = None
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        self.toggle = QPushButton(_("Review"))
        self.toggle.setCheckable(True)
        self.toggle.setChecked(False)
        self.toggle.setToolTip(_("Show or hide the review pane of this hand"))
        self.toggle.toggled.connect(self._set_body_visible)
        layout.addWidget(self.toggle)

        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(4)
        self.body.setVisible(False)  # folded until asked for: the table keeps its room
        layout.addWidget(self.body)

        self._build_body(body)
        self.set_hand(None, _("Open a stored hand to review it."))

    def _build_body(self, body: QVBoxLayout) -> None:
        self.message = QLabel("")
        self.message.setObjectName("reviewMessage")
        self.message.setWordWrap(True)
        body.addWidget(self.message)

        self.favorite = QCheckBox(_("Favorite"))
        self.favorite.setAccessibleName(_("Favorite hand"))
        self.favorite.clicked.connect(self._favorite_clicked)
        body.addWidget(self.favorite)

        tag_row = QHBoxLayout()
        self.tags_label = QLabel("")
        self.tags_label.setObjectName("reviewTags")
        self.tags_label.setWordWrap(True)
        self.tags_button = QPushButton(_("Tags..."))
        self.tags_button.clicked.connect(self._edit_tags)
        tag_row.addWidget(self.tags_label, 1)
        tag_row.addWidget(self.tags_button)
        body.addLayout(tag_row)

        self.note = QPlainTextEdit()
        self.note.setAccessibleName(_("Private note"))
        self.note.setPlaceholderText(_("Private note for this hand"))
        self.note.setMaximumHeight(110)
        self.note.textChanged.connect(self._draft_changed)
        body.addWidget(self.note)

        self.reviewed = QCheckBox(_("Reviewed"))
        self.reviewed.setToolTip(_("Independent of the tags: a reviewed hand stays a favorite"))
        self.reviewed.toggled.connect(self._draft_changed)
        body.addWidget(self.reviewed)

        self.save_button = QPushButton(_("Save"))
        self.save_button.clicked.connect(self.save)
        body.addWidget(self.save_button)

    # -- state ------------------------------------------------------------

    @property
    def dirty(self) -> bool:
        """The note or the status differs from what is stored."""
        if self._loading or self._bookmark is None:
            return False
        status = REVIEW_REVIEWED if self.reviewed.isChecked() else REVIEW_UNREVIEWED
        return self.note.toPlainText() != self._bookmark.note or status != self._bookmark.review_status

    def _set_body_visible(self, visible: bool) -> None:
        self.body.setVisible(visible)

    def _fail(self, text: str) -> None:
        self.message.setText(text)
        self.message.setVisible(True)

    @contextmanager
    def _dialog_open(self) -> Iterator[None]:
        """Announce a modal dialog: its answer must still apply to the hand that opened it."""
        self.busy_changed.emit(True)
        try:
            yield
        finally:
            self.busy_changed.emit(False)

    # -- showing a hand ---------------------------------------------------

    def set_hand(self, hand_id: int | None, unavailable: str = "") -> None:
        """Point the pane at ``hand_id`` (None: nothing to annotate, say why in ``unavailable``).

        The caller settles a pending draft first (:meth:`settle`); anything still
        unsaved here belongs to the previous hand and is dropped, never applied
        to this one.
        """
        self.hand_id = hand_id
        self._bookmark = None
        if hand_id is None or self.repo is None:
            self.hand_id = None
            self._show(None, unavailable or _("This hand is not stored, so it cannot be annotated."))
            return
        self.refresh()

    def refresh(self) -> None:
        """Re-read the stored bookmark of the current hand."""
        if self.hand_id is None or self.repo is None:
            return
        try:
            self._bookmark = self.repo.get(self.hand_id)
        except Exception:  # noqa: BLE001 - shown; the pane stays inert rather than guessing
            log.exception("Could not read the bookmark of hand %s", self.hand_id)
            self._bookmark = None
            self._show(None, _("The review data could not be read."), editable=False)
            return
        self._show(self._bookmark, "")

    def _show(self, bookmark: HandBookmark | None, message: str, *, editable: bool = True) -> None:
        self._loading = True
        try:
            usable = editable and self.hand_id is not None
            self.message.setText(message)
            self.message.setVisible(bool(message))
            self.favorite.setEnabled(usable)
            self.favorite.setChecked(bookmark is not None)
            marked = usable and bookmark is not None
            self.note.setPlainText(bookmark.note if bookmark else "")
            self.reviewed.setChecked(bool(bookmark and bookmark.review_status == REVIEW_REVIEWED))
            self.tags_label.setText(", ".join(bookmark.tags) if bookmark and bookmark.tags else "")
            for widget in (self.note, self.reviewed, self.tags_button):
                widget.setEnabled(marked)
        finally:
            self._loading = False
        self._draft_changed()

    def _draft_changed(self, *_args: object) -> None:
        self.save_button.setEnabled(self.dirty)

    # -- actions ----------------------------------------------------------

    def _favorite_clicked(self, checked: bool) -> None:
        if self.repo is None or self.hand_id is None:
            return
        hand_id = self.hand_id
        service = HandReviewService(self.repo)
        try:
            if checked:
                service.mark(hand_id)
            else:
                # The draft counts as a loss: it was typed for this hand and the
                # unmark would take with it the bookmark it would be saved into.
                removal = service.removal(hand_id, dirty_draft=self.dirty)
                if removal is not None and removal.destructive:
                    with self._dialog_open():
                        accepted = confirm_favorite_removal(self, removal)
                    if not accepted:
                        self.favorite.setChecked(True)
                        return
                if removal is not None:
                    service.remove(removal)
        except StaleAnnotationState:
            # Somebody else saved a note or a status while the question was open.
            # Nothing was deleted, and the box goes back to the stored truth.
            log.warning("The annotations of hand %s changed during the removal", hand_id)
            self.favorite.setChecked(not checked)
            self._fail(_("The annotations of this hand changed in another window; nothing was deleted."))
            return
        except Exception as exc:  # noqa: BLE001 - shown; nothing was changed
            log.exception("Could not change the favorite of hand %s", hand_id)
            # Not refresh(): it would replace the unsaved note. Only the box goes back.
            self.favorite.setChecked(not checked)
            self._fail(str(exc) if isinstance(exc, BookmarkError) else _("The change was not saved."))
            return
        self.refresh()
        self.annotations_changed.emit(hand_id)

    def _edit_tags(self) -> None:
        if self.repo is None or self.hand_id is None:
            return
        # One hold across the settlement question and the editor: a tick between
        # them would reload another hand behind both.
        with self._dialog_open():
            if not self.settle():
                self.stay_paused.emit()
                return
            hand_id = self.hand_id
            accepted = HandTagsDialog(self.repo, hand_id, self).exec()
        if accepted:
            self.refresh()
            self.annotations_changed.emit(hand_id)

    def save(self) -> bool:
        """Write the draft to the hand it was typed for; True when nothing is left unsaved."""
        if not self.dirty:
            return True
        if self.repo is None or self.hand_id is None:
            return True
        hand_id = self.hand_id
        note = self.note.toPlainText()
        status = REVIEW_REVIEWED if self.reviewed.isChecked() else REVIEW_UNREVIEWED
        try:
            # One statement: a note stored as reviewed without the status reads as a
            # review the user never gave (#1081).
            self.repo.set_note_and_status(hand_id, note, status)
        except Exception as exc:  # noqa: BLE001 - shown; the draft is kept
            log.exception("Could not save the review of hand %s", hand_id)
            self._fail(str(exc) if isinstance(exc, BookmarkError) else _("The review was not saved."))
            return False
        self.refresh()
        self.annotations_changed.emit(hand_id)
        return True

    def settle(self) -> bool:
        """Deal with a pending draft before the hand changes or the window closes.

        Saves it; if that fails the user chooses between discarding it and
        staying. Returns False when the caller must stay on this hand.
        """
        if not self.dirty:
            return True
        if self.save():
            return True
        answer = QMessageBox.question(
            self,
            _("Review not saved"),
            _("The note could not be saved. Discard it and leave this hand?"),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        # Discarded for real: back to the stored state, so nothing retries it later.
        self._show(self._bookmark, "")
        return True


def repository_for(db: Any) -> HandBookmarkRepository | None:
    """The bookmark repository over ``db``, or None when it cannot be built (the pane then stays inert)."""
    if db is None:
        return None
    try:
        return HandBookmarkRepository(db)
    except Exception:  # noqa: BLE001 - a replayer without a usable database still replays
        log.warning("Hand review is unavailable: no usable database", exc_info=True)
        return None


__all__ = ["HandReviewPane", "repository_for"]
