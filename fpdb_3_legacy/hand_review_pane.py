"""The Replayer's review controls: favorite, tags, note and review status of a hand (#973, #977).

Four small icons at the end of the street buttons' row, over
:class:`HandBookmarkRepository`. They take no row of their own, so the table keeps the
height it has without them, and they never touch how the hand is replayed. Whatever
needs room -- the tag list, the note -- opens over the window and goes away again.

The star, the tags and the review tick are saved by the click that changes them. The
note is written in a small editor that is saved when it closes. Until then it is a
draft, and the draft belongs to the hand it was typed for: :meth:`set_hand` is the only
place the target changes, and a draft is saved or dropped (never carried over) before
it does, so an edit can neither land on the next hand nor be lost without being asked
about. A failed save keeps the draft and the current hand (:meth:`settle` returns
False), which the Replayer takes as "stay on this hand"; a warning icon says why.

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

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QHideEvent, QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QToolTip,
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
from fpdb_3_legacy.review_marks import BUTTON_PX, FAVORITE, NOTE, REVIEWED, WARNING, MarkButton
from fpdb_3_legacy.tag_picker import popup_position
from fpdb_3_legacy.tag_widgets import ASSIGN, TagPicker, theme_colors

log = get_logger("db")


class _NotePopup(QFrame):
    """The note editor: a small window over the Replayer, gone as soon as it is left."""

    #: Fired when the editor goes away by any route: Save, Escape, a click outside.
    hidden = Signal()

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner, Qt.WindowType.Popup)
        self.setObjectName("notePopup")
        self.title = QLabel(_("Private note"))
        self.note = QPlainTextEdit()
        self.note.setAccessibleName(_("Private note"))
        self.note.setPlaceholderText(_("Private note for this hand"))
        self.note.setTabChangesFocus(True)
        self.note.setMinimumWidth(300)
        self.note.setFixedHeight(96)  # a few lines; a longer note scrolls
        self.save_button = QPushButton(_("Save"))
        self.save_button.setToolTip(_("The note is also saved when this editor closes"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(5)
        layout.addWidget(self.title)
        layout.addWidget(self.note, 1)
        layout.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignRight)

    def apply_style(self, colors: dict[str, str]) -> None:
        """Draw the editor in the roles the theme holds to a readable contrast (#945)."""
        self.setStyleSheet(
            f"QFrame#notePopup {{ background: {colors['surface_panel']}; border: 1px solid {colors['border']}; }}"
            f"QLabel {{ background: transparent; border: none; color: {colors['text']}; font-weight: 600; }}"
            f"QPlainTextEdit {{ background: {colors['input']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; border-radius: 3px; padding: 2px 4px; }}"
            f"QPlainTextEdit:focus {{ border-color: {colors['accent']}; }}"
            f"QPushButton {{ background: {colors['surface_panel']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; border-radius: 3px; padding: 3px 10px; min-width: 48px; }}"
            f"QPushButton:disabled {{ color: {colors['muted_text']}; }}"
            f"QPushButton:hover, QPushButton:focus {{ border-color: {colors['accent']}; }}"
        )

    def open_for(self, control: QWidget) -> None:
        """Show the editor beside ``control``, whole on the screen, ready to type in."""
        self.adjustSize()
        place = QRect(control.mapToGlobal(QPoint(0, 0)), control.size())
        self.move(popup_position(self.size(), place))
        self.show()
        self.note.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Escape leaves the editor."""
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Announce the end of the editor, however it ended."""
        super().hideEvent(event)
        self.hidden.emit()


class HandReviewPane(QWidget):  # pylint: disable=too-many-instance-attributes  # one attribute per control
    """Edit the annotations of the stored hand on screen, from four icons."""

    #: A hand's bookmark changed (marked, unmarked, tagged, saved): its id.
    annotations_changed = Signal(int)
    # True while a dialog of the pane is open: whoever plays hands behind it must wait.
    busy_changed = Signal(bool)
    # The user kept a draft that could not be saved: playback must stay paused.
    stay_paused = Signal()

    def __init__(self, repo: HandBookmarkRepository | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("handReviewPane")
        self._style = ""
        self._styling = False
        self.repo = repo
        self.hand_id: int | None = None
        self._bookmark: HandBookmark | None = None
        self._catalog: tuple[HandTag, ...] = ()
        self._editable = True
        self._loading = False
        self._unavailable = ""
        self._holds: set[str] = set()

        self._build_controls()
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._apply_style()
        self.set_hand(None, _("Open a stored hand to review it."))

    def _build_controls(self) -> None:
        """One icon per thing to say about the hand; the words are in the tooltips."""
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        # A failure has no line of its own to be written on: this icon appears for it,
        # carries its text, and goes away with it.
        self.message = MarkButton(WARNING)
        self.message.setObjectName("reviewMessage")
        self.message.clicked.connect(self._tell_message)
        row.addWidget(self.message)

        self.favorite = MarkButton(FAVORITE, checkable=True)
        self.favorite.clicked.connect(self._favorite_clicked)
        row.addWidget(self.favorite)

        # The tags of this hand: the icons of those it carries, on the one picker every
        # surface uses (#1083). A toggle is applied as it is made, with no dialog.
        self.tags_picker = TagPicker(mode=ASSIGN, label=_("Tags"), compact=True)
        self.tags_picker.setAccessibleName(_("Tags of this hand"))
        self.tags_picker.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.tags_picker.set_exact_height(BUTTON_PX)
        self.tags_picker.tagToggled.connect(self._tag_toggled)
        self.tags_picker.clearRequested.connect(self.clear_tags)
        self.tags_picker.manageRequested.connect(self.manage_tags)
        self.tags_picker.createRequested.connect(self._create_tag)
        # While its list is open the hand must not change under it: a toggle applies to
        # the hand the picker was opened for, not to whichever one autoplay moved to.
        self.tags_picker.popupOpenChanged.connect(self._picker_open_changed)
        row.addWidget(self.tags_picker)

        self.note_button = MarkButton(NOTE)
        self.note_button.clicked.connect(self.open_note)
        row.addWidget(self.note_button)
        self.note_popup = _NotePopup(self)
        self.note_popup.hidden.connect(self._note_closed)
        self.note = self.note_popup.note
        self.note.textChanged.connect(self._draft_changed)
        self.save_button = self.note_popup.save_button
        self.save_button.clicked.connect(self._save_clicked)

        self.reviewed = MarkButton(REVIEWED, checkable=True)
        self.reviewed.toggled.connect(self._draft_changed)
        self.reviewed.clicked.connect(self._reviewed_clicked)
        row.addWidget(self.reviewed)

    def _apply_style(self) -> None:
        """Draw the icons like the tag picker beside them, with pairs that read (#945, #1083).

        The roles used here are the ones ``ThemeManager`` holds to WCAG AA in every
        built-in theme, and no colour is written by hand.
        """
        if self._styling:
            return
        self._styling = True
        colors = theme_colors()
        marks = "QToolButton#reviewMark, QToolButton#reviewMessage"
        inner = BUTTON_PX - 2  # inside the 1 px frame
        sheet = (
            f"{marks} {{ background: {colors['surface_panel']}; border: 1px solid {colors['border']};"
            # The box is spelled out: the theme gives tool buttons a margin and a height.
            f" border-radius: 5px; margin: 0; padding: 0; width: {inner}px; min-width: {inner}px; max-width: {inner}px;"
            f" height: {inner}px; min-height: {inner}px; max-height: {inner}px; }}"
            f"QToolButton#reviewMark:hover, QToolButton#reviewMessage:hover {{ border-color: {colors['accent']}; }}"
            f"QToolButton#reviewMark:focus, QToolButton#reviewMessage:focus"
            f" {{ border: 2px solid {colors['accent']}; }}"
        )
        try:
            if sheet != self._style:
                self._style = sheet
                self.setStyleSheet(sheet)
                self.note_popup.apply_style(colors)
                for button in (self.message, self.favorite, self.note_button, self.reviewed):
                    button.redraw()
        finally:
            self._styling = False

    def changeEvent(self, event: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Follow a theme change: the icons' colours are read from the active palette.

        Only a palette change counts, never the style change its own stylesheet causes:
        re-applying from that one re-enters this method for ever.
        """
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_style()

    # -- state ------------------------------------------------------------

    @property
    def dirty(self) -> bool:
        """The note or the status differs from what is stored."""
        if self._loading or self._bookmark is None:
            return False
        status = REVIEW_REVIEWED if self.reviewed.isChecked() else REVIEW_UNREVIEWED
        return self.note.toPlainText() != self._bookmark.note or status != self._bookmark.review_status

    def hideEvent(self, event: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """The controls going away take what they opened with them, holds released (#1083)."""
        self._dismiss_popups()
        super().hideEvent(event)

    def _fail(self, text: str) -> None:
        """Show why something was not saved: an icon that stays, and its text at once."""
        self.message.setText(text)
        self.message.describe(text, text)
        self.message.setVisible(True)
        self._tell_message()

    def _tell_message(self) -> None:
        """Show the text of the failure beside its icon."""
        if self.message.isVisible():
            QToolTip.showText(self.message.mapToGlobal(QPoint(0, 0)), self.message.text(), self.message)

    def _clear_failure(self) -> None:
        """Another attempt is being made: what the last one said no longer holds."""
        self.message.setText("")
        self.message.setVisible(False)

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

    def _dismiss_popups(self) -> None:
        """Close the tag list and the note editor before the hand they belong to changes.

        Every path that can take them away from their hand ends here: they are closed and
        the holds they took are released, so playback resumes on the hand that is
        actually on screen (#1083). The caller has settled the draft already.
        """
        self.tags_picker.close_popup()
        if "note" in self._holds:
            # Released first: a close that still holds would save, which is for the user's own.
            self._set_hold("note", False)
            self.note_popup.close()

    # -- showing a hand ---------------------------------------------------

    def set_hand(self, hand_id: int | None, unavailable: str = "") -> None:
        """Point the pane at ``hand_id`` (None: nothing to annotate, say why in ``unavailable``).

        The caller settles a pending draft first (:meth:`settle`); anything still
        unsaved here belongs to the previous hand and is dropped, never applied
        to this one. The tag list and the note editor are closed first: they were
        opened for the hand on screen, and their holds must not outlive that hand.
        """
        self._dismiss_popups()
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
            # A hand that is not stored is no failure: the disabled icons say why.
            self._unavailable = message
            self.message.setText(message)
            self.message.describe(message, message)
            self.message.setVisible(bool(message) and self.hand_id is not None)
            self.favorite.setEnabled(usable)
            self.favorite.setChecked(bookmark is not None)
            marked = usable and bookmark is not None
            self.note.setPlainText(bookmark.note if bookmark else "")
            self.reviewed.setChecked(bool(bookmark and bookmark.review_status == REVIEW_REVIEWED))
            for widget in (self.note, self.note_button, self.reviewed):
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
        self.tags_picker.set_catalog(self._catalog, [tag.id for tag in hand_tags])
        self.tags_picker.setEnabled(stored)
        if not stored:
            self.tags_picker.setToolTip(self._unavailable)

    def _tags_of_current_hand(self) -> tuple[HandTag, ...]:
        """The tags this hand carries, resolved from the catalogue the pane already holds."""
        if self._bookmark is None:
            return ()
        by_name = {tag.name: tag for tag in self._catalog}
        return tuple(by_name[name] for name in self._bookmark.tags if name in by_name)

    def _draft_changed(self, *_args: object) -> None:
        self.save_button.setEnabled(self.dirty)
        self._describe_controls()

    def _describe_controls(self) -> None:
        """Say what each icon holds or does, or why it cannot be used.

        The note is only ever said to be there: its text stays in its editor.
        """
        marked = self._bookmark is not None
        written = bool(self.note.toPlainText())
        unsaved = (
            marked and not self._loading and self.note.toPlainText() != (self._bookmark.note if self._bookmark else "")
        )
        self.note_button.show_state(active=written, attention=unsaved)
        if self._unavailable:
            favorite = note = reviewed = self._unavailable
        else:
            favorite = _("Remove from favorites") if marked else _("Add to favorites")
            if not marked:
                note = reviewed = _("Add this hand to your favorites first")
            else:
                if unsaved:
                    note = _("The note is not saved yet")
                else:
                    note = _("Edit note…") if written else _("Add a private note")
                reviewed = _("Mark as to review") if self.reviewed.isChecked() else _("Mark as reviewed")
        self.favorite.describe(_("Favorite hand"), favorite)
        self.note_button.describe(_("Private note"), note)
        self.reviewed.describe(_("Reviewed"), reviewed)

    # -- actions ----------------------------------------------------------

    def open_note(self) -> None:
        """Open the note of this hand; playback waits until its editor closes."""
        if not self.note_button.isEnabled():
            return
        self._set_hold("note", True)
        self.note_popup.open_for(self.note_button)

    def _note_closed(self) -> None:
        """Save the note as its editor goes away; a failed save keeps it as a draft."""
        if "note" not in self._holds:
            return
        if not self.save():
            self.stay_paused.emit()
        self._set_hold("note", False)

    def _save_clicked(self) -> None:
        """Save, and leave the editor once there is nothing left unsaved."""
        if self.save():
            self.note_popup.close()

    def _reviewed_clicked(self) -> None:
        """Save the review status at once; a failure puts the stored one back."""
        if self.save() or self._bookmark is None:
            return
        self.reviewed.setChecked(self._bookmark.review_status == REVIEW_REVIEWED)

    def _favorite_clicked(self, checked: bool) -> None:
        if self.repo is None or self.hand_id is None:
            return
        hand_id = self.hand_id
        service = HandReviewService(self.repo)
        self._clear_failure()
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
        self._clear_failure()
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
        self._clear_failure()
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
        self._clear_failure()
        try:
            HandReviewService(self.repo).create_tag_on(name, [hand_id])
        except Exception as exc:  # noqa: BLE001 - shown; nothing was tagged
            log.exception("Could not create the tag %r", name)
            self._fail(str(exc) if isinstance(exc, BookmarkError) else _("The tag was not created."))
            self._refresh_tags()
            return
        self.tags_picker.view().new_tag.clear()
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
            for widget in (self.note, self.note_button, self.reviewed):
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
