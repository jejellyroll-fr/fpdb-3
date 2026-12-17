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

The tags are applied in place, from the same picker the bookmark dialog and the
Hand Viewer use (#1083): a toggle adds or removes that one tag through
:class:`~fpdb_3_legacy.hand_review_actions.HandReviewService`, and a draft note is
never reloaded behind the user's back. Marking a hand that is not a favorite yet
is the one side effect of the first tag, which is how a tag can reach a stored
hand with no preliminary dialog.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hand_annotation_model import HandTag
from fpdb_3_legacy.hand_bookmark_dialogs import TagManagerDialog, confirm_favorite_removal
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
from fpdb_3_legacy.tag_presentation import visual
from fpdb_3_legacy.tag_widgets import ASSIGN, TagChipRow, TagPicker, theme_colors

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
        self._button_style = ""
        self._styling = False
        self._apply_button_style()
        self.repo = repo
        self.hand_id: int | None = None
        self._bookmark: HandBookmark | None = None
        self._catalog: tuple[HandTag, ...] = ()
        self._editable = True
        self._loading = False
        self._holds: set[str] = set()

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

    def _apply_button_style(self) -> None:
        """Draw the pane's buttons with a pair the theme guarantees reads (#945, #1083).

        The application stylesheet drew them with the accent colour on a light button:
        measured 2.2:1 in light_blue, below the 4.5:1 WCAG AA asks. The roles used here
        are the ones ``ThemeManager`` holds to that ratio in every built-in theme, and
        no colour is written by hand.
        """
        if self._styling:
            return
        self._styling = True
        colors = theme_colors()
        sheet = (
            f"QPushButton {{ background: {colors['surface_panel']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; border-radius: 4px; padding: 2px 8px; }}"
            f"QPushButton:disabled {{ color: {colors['muted_text']}; }}"
            f"QPushButton:hover, QPushButton:focus {{ border-color: {colors['accent']}; }}"
            f"QPushButton:checked, QPushButton:pressed {{ background: {colors['accent']};"
            f" color: {colors['highlighted_text']}; }}"
        )
        try:
            if sheet != self._button_style:
                self._button_style = sheet
                self.setStyleSheet(sheet)
        finally:
            self._styling = False

    def changeEvent(self, event: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Follow a theme change: the buttons' colours are read from the active palette.

        Only a palette change counts, never the style change its own stylesheet causes:
        re-applying from that one re-enters this method for ever.
        """
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_button_style()

    def _build_body(self, body: QVBoxLayout) -> None:
        self.message = QLabel("")
        self.message.setObjectName("reviewMessage")
        self.message.setWordWrap(True)
        body.addWidget(self.message)

        self.favorite = QCheckBox(_("Favorite"))
        self.favorite.setAccessibleName(_("Favorite hand"))
        self.favorite.clicked.connect(self._favorite_clicked)
        body.addWidget(self.favorite)

        # The tags of this hand, and the one picker every surface now uses (#1083).
        # Nothing here opens a modal dialog: a toggle is applied as it is made, and
        # the two controls below say what they do instead of naming a dialog.
        self.tags_view = TagChipRow(empty_text=_("No tags yet"))
        self.tags_view.setObjectName("reviewTags")
        body.addWidget(self.tags_view)

        # The row above shows the tags; this one control applies, clears and manages
        # them (#1083). It is one widget on purpose: a pane this narrow cannot hold the
        # row plus two buttons beside it, and a control pushed out of its parent is
        # worse than a control that folds into a popup.
        self.tags_picker = TagPicker(mode=ASSIGN, label=_("Tags"))
        self.tags_picker.setAccessibleName(_("Tags of this hand"))
        self.tags_picker.setToolTip(
            _("Apply a tag to this hand, or clear one from it. Tagging a hand also makes it a favorite.")
        )
        self.tags_picker.tagToggled.connect(self._tag_toggled)
        self.tags_picker.clearRequested.connect(self.clear_tags)
        self.tags_picker.manageRequested.connect(self.manage_tags)
        self.tags_picker.createRequested.connect(self._create_tag)
        # While its list is open the hand must not change under it: a toggle applies to
        # the hand the picker was opened for, not to whichever one autoplay moved to.
        self.tags_picker.popupOpenChanged.connect(self._picker_open_changed)
        body.addWidget(self.tags_picker)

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
        if not visible:
            # Folded away: the list can no longer belong to a hand on screen.
            self._dismiss_picker()
        self.body.setVisible(visible)

    def hideEvent(self, event: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """The pane going away takes its popup with it, hold released (#1083)."""
        self._dismiss_picker()
        super().hideEvent(event)

    def _fail(self, text: str) -> None:
        self.message.setText(text)
        self.message.setVisible(True)

    @contextmanager
    def _dialog_open(self) -> Iterator[None]:
        """Announce a modal dialog: its answer must still apply to the hand that opened it."""
        with self._hold("dialog"):
            yield

    @contextmanager
    def _hold(self, token: str) -> Iterator[None]:
        """Keep playback paused while ``token`` is held, and for as long as any hold lasts.

        Two holds overlap here -- the tag picker's list and the catalogue dialog it
        opens -- and the replayer resumes on the last False it sees. Announcing each
        True and each False separately would let the list closing behind the dialog
        resume playback under it (#1083).
        """
        self._set_hold(token, True)
        try:
            yield
        finally:
            self._set_hold(token, False)

    def _set_hold(self, token: str, held: bool) -> None:
        """Take or release one named hold, announcing only the transitions that matter."""
        before = bool(self._holds)
        if held:
            self._holds.add(token)
        else:
            self._holds.discard(token)
        after = bool(self._holds)
        if before != after:
            self.busy_changed.emit(after)

    def _picker_open_changed(self, is_open: bool) -> None:
        """Hold playback while the tag list is on screen: a toggle must reach the hand it showed."""
        self._set_hold("picker", is_open)

    def _dismiss_picker(self) -> None:
        """Close the tag list and whatever it holds, before the hand it belongs to changes.

        Every path that can take the picker away from its hand ends here: the list is
        closed and the hold it took is released, so playback resumes on the hand that
        is actually on screen (#1083).
        """
        picker = getattr(self, "tags_picker", None)
        if picker is not None:
            picker.close_popup()

    # -- showing a hand ---------------------------------------------------

    def set_hand(self, hand_id: int | None, unavailable: str = "") -> None:
        """Point the pane at ``hand_id`` (None: nothing to annotate, say why in ``unavailable``).

        The caller settles a pending draft first (:meth:`settle`); anything still
        unsaved here belongs to the previous hand and is dropped, never applied
        to this one. The tag list is closed first: it was opened for the hand on
        screen, and its hold must not outlive that hand.
        """
        self._dismiss_picker()
        self.hand_id = hand_id
        self._bookmark = None
        if hand_id is None or self.repo is None:
            self.hand_id = None
            self._show(None, unavailable or _("This hand is not stored, so it cannot be annotated."))
            return
        self.refresh()

    def refresh(self) -> None:
        """Re-read the stored bookmark of the current hand, and the tag catalogue.

        Two bounded reads, never one per tag and never while drawing: the pane
        holds the catalogue it was given and renders from it until the next read
        (#1083).
        """
        if self.hand_id is None or self.repo is None:
            return
        try:
            self._bookmark = self.repo.get(self.hand_id)
            self._catalog = tuple(self.repo.list_tags())
        except Exception:  # noqa: BLE001 - shown; the pane stays inert rather than guessing
            log.exception("Could not read the bookmark of hand %s", self.hand_id)
            self._bookmark = None
            self._catalog = ()
            self._show(None, _("The review data could not be read."), editable=False)
            return
        self._show(self._bookmark, "")

    def _show(self, bookmark: HandBookmark | None, message: str, *, editable: bool = True) -> None:
        self._editable = editable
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
            for widget in (self.note, self.reviewed):
                widget.setEnabled(marked)
            # The picker stays usable on any stored hand: its first tag is what makes
            # the hand a favorite, which is how a tag reaches an unmarked hand with no
            # preliminary dialog (#1083).
            self._render_tags(usable)
        finally:
            self._loading = False
        self._draft_changed()

    def _render_tags(self, stored: bool) -> None:
        """Draw the tags of the hand from what was read, and say when there is nothing to edit."""
        hand_tags = self._tags_of_current_hand()
        self.tags_view.set_tags([visual(tag) for tag in hand_tags])
        self.tags_picker.set_catalog(self._catalog, [tag.id for tag in hand_tags])
        self.tags_picker.setEnabled(stored)

    def _tags_of_current_hand(self) -> tuple[HandTag, ...]:
        """The tags this hand carries, resolved from the catalogue the pane already holds."""
        if self._bookmark is None:
            return ()
        by_name = {tag.name: tag for tag in self._catalog}
        return tuple(by_name[name] for name in self._bookmark.tags if name in by_name)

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

    def _tag_toggled(self, tag_id: int, checked: bool) -> None:
        """Apply or remove one tag at once, from the picker (#1083)."""
        if self.repo is None or self.hand_id is None:
            return
        hand_id = self.hand_id
        service = HandReviewService(self.repo)
        try:
            if checked:
                service.assign_tag(hand_id, tag_id)
            else:
                service.unassign_tag(hand_id, tag_id)
        except Exception as exc:  # noqa: BLE001 - shown; the tags stay as they were
            log.exception("Could not change the tags of hand %s", hand_id)
            self._fail(str(exc) if isinstance(exc, BookmarkError) else _("The tag was not saved."))
            self._refresh_tags()
            return
        self._refresh_tags()
        self.annotations_changed.emit(hand_id)

    def clear_tags(self) -> None:
        """Remove every tag of this hand, keeping the favorite, its note and its status."""
        if self.repo is None or self.hand_id is None:
            return
        hand_id = self.hand_id
        try:
            HandReviewService(self.repo).clear_tags(hand_id)
        except Exception as exc:  # noqa: BLE001 - shown; the tags stay as they were
            log.exception("Could not clear the tags of hand %s", hand_id)
            self._fail(str(exc) if isinstance(exc, BookmarkError) else _("The tags were not saved."))
            self._refresh_tags()
            return
        self._refresh_tags()
        self.annotations_changed.emit(hand_id)

    def _create_tag(self, name: str) -> None:
        """Create a tag and put it on this hand in one action, without leaving the pane."""
        if self.repo is None or self.hand_id is None:
            return
        hand_id = self.hand_id
        try:
            tag = self.repo.create_tag(name)
            HandReviewService(self.repo).assign_tag(hand_id, tag.id)
        except Exception as exc:  # noqa: BLE001 - shown; nothing was tagged
            log.exception("Could not create the tag %r", name)
            self._fail(str(exc) if isinstance(exc, BookmarkError) else _("The tag was not created."))
            self._refresh_tags()
            return
        # The catalogue gained a definition: re-read it, but never the note draft.
        self._refresh_tags(invalidate=True)
        self.annotations_changed.emit(hand_id)

    def manage_tags(self) -> None:
        """Open the tag catalogue; deleting a tag is the one action here that asks first."""
        if self.repo is None:
            return
        with self._dialog_open():
            if not self.settle():
                self.stay_paused.emit()
                return
            hand_id = self.hand_id
            TagManagerDialog(self.repo, self).exec()
        if hand_id is None:
            return
        self.refresh()
        self.annotations_changed.emit(hand_id)

    def _refresh_tags(self, *, invalidate: bool = False) -> None:
        """Re-read the tags of this hand without reloading the note or the status.

        A tag write never touches the draft, and reloading the whole hand would
        replace a note the user typed but has not saved. Only what a tag change
        can alter is re-read: the favorite state, the tag links, and -- when a
        definition was created -- the catalogue itself.
        """
        if self.repo is None or self.hand_id is None:
            return
        try:
            bookmark = self.repo.get(self.hand_id)
            # Re-read the catalogue only when it cannot name what the hand now carries:
            # a tag created in another window must show, and a steady pane pays no query.
            carried = set(bookmark.tags) if bookmark is not None else set()
            known = {tag.name for tag in self._catalog}
            if invalidate or not known or not carried <= known:
                self._catalog = tuple(self.repo.list_tags())
        except Exception:  # noqa: BLE001 - shown; the pane stays inert rather than guessing
            log.exception("Could not read the bookmark of hand %s", self.hand_id)
            self._fail(_("The review data could not be read."))
            return
        had_focus = self.tags_picker.hasFocus()
        self._loading = True
        try:
            self._bookmark = bookmark
            self.favorite.setChecked(bookmark is not None)
            # The first tag marks the hand: the note and the status become editable
            # with it, and the draft that was typed here is still in the widgets.
            for widget in (self.note, self.reviewed):
                widget.setEnabled(bookmark is not None and self._editable)
            self._render_tags(self._editable and self.hand_id is not None)
        finally:
            self._loading = False
        if had_focus:
            self.tags_picker.setFocus()
        self._draft_changed()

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
