"""What both hand viewers do with a hand's annotations: one implementation (#976).

The cash viewer and the tournament one are separate tables with separate queries,
and the issue is explicit that the second reaches parity by **reusing** the first's
behaviour rather than copying it. Everything a reader can do to a hand's review
therefore lives here once -- tag it, write its note, mark it reviewed, favorite it,
and the menu that offers all four -- and a viewer only says how to reach it: which
hands a control acts on, where its rows are, and what to re-read afterwards.

A viewer hands over a small set of answers, so this file stays free of paging,
sorting and SQL of its own:

``db``
    The connection the repository reads and writes.
``annotation_column``
    The shared :class:`~fpdb_3_legacy.hand_viewer_annotations.AnnotationsColumn`.
``row_tags``
    The #1083 picker that tags the hands a menu or a selection names.
``_annotation_targets()``
    The hands that picker acts on right now.
``_refresh_row_tags()``
    Read the catalogue again into that picker, with what its hands carry.
``_annotation_refreshed(hands)``
    Re-read and repaint those hands after a save.
``_annotation_population_changed()``
    Re-read the population when an edit can change which hands the review filter
    matches; a viewer whose filters are not applied to the rows on screen leaves it
    as it is.
``_annotation_status(text)``
    Say something in the viewer's own status line, or nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox

from fpdb_3_legacy.hand_bookmark_dialogs import HandTagsDialog, TagManagerDialog, confirm_favorite_removal
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, REVIEW_UNREVIEWED, BookmarkError, HandBookmarkRepository
from fpdb_3_legacy.hand_review_actions import HandReviewService, StaleAnnotationState
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("db")

__all__ = ["AnnotationActions"]


class AnnotationActions:
    """The tag, note, review and favorite actions of a hand viewer, over its own table.

    ``host`` is the viewer: it is read for ``db``, ``annotation_column``,
    ``row_tags`` and the hooks listed in this module's docstring, and never written
    to except through them.
    """

    def __init__(self, host: Any) -> None:
        self.host = host

    # -- the small pieces the host owns ---------------------------------
    @property
    def db(self) -> Any:
        """The connection the repository reads and writes."""
        return self.host.db

    @property
    def column(self) -> Any:
        """The shared AnnotationsColumn of the host."""
        return self.host.annotation_column

    @property
    def bookmarked(self) -> frozenset[int]:
        """The favorites among the rows on screen, from the page's metadata."""
        return frozenset(self.column.bookmarked)

    def targets(self) -> list[int]:
        """The hands the row picker acts on, as the host names them."""
        return list(self.host._annotation_targets())  # pylint: disable=protected-access

    def review_status_of(self, hand_id: int) -> str | None:
        """The review status the page's metadata holds, never a query per menu."""
        annotations = self.column.of(hand_id)
        return None if annotations is None else annotations.review_status

    # -- what a person can do to one hand ---------------------------------
    def edit_tags(self, hand_id: int) -> bool:
        """Choose the tags of a favorite hand; True when they were saved."""
        dialog = HandTagsDialog(HandBookmarkRepository(self.db), int(hand_id), self.host)
        saved = bool(dialog.exec())
        if saved:
            self.host._annotation_refreshed([int(hand_id)])  # pylint: disable=protected-access
            self.host._annotation_population_changed()  # pylint: disable=protected-access
        return saved

    def edit_note(self, hand_id: int, parent: Any = None) -> bool:
        """Edit the private note of a favorite hand; True when it was saved."""
        repo = HandBookmarkRepository(self.db)
        bookmark = repo.get(int(hand_id))
        if bookmark is None:
            return False
        text, ok = QInputDialog.getMultiLineText(
            parent or self.host, _("Note"), _("Private note for this hand"), bookmark.note
        )
        if not ok:
            return False
        saved = self._save(lambda: repo.set_note(int(hand_id), text), parent)
        if saved:
            self.host._annotation_refreshed([int(hand_id)])  # pylint: disable=protected-access
        return saved

    def set_reviewed(self, hand_id: int, status: str, parent: Any = None) -> bool:
        """Mark a favorite hand reviewed or to review; the bookmark itself stays."""
        if status not in {REVIEW_REVIEWED, REVIEW_UNREVIEWED}:
            raise ValueError(f"Unsupported review status: {status!r}")
        repo = HandBookmarkRepository(self.db)
        saved = self._save(lambda: repo.set_review_status(int(hand_id), status), parent)
        if saved:
            self.host._annotation_refreshed([int(hand_id)])  # pylint: disable=protected-access
            self.host._annotation_population_changed()  # pylint: disable=protected-access
        return saved

    def toggle_favorite(self, hand_id: int) -> bool | None:
        """Add or remove one favorite, asking first when data would go with it.

        Removing a favorite that holds a note, tags, a review status or an unsaved
        draft asks first and names what would go (#1081): the single-hand route used
        to delete them on the same click that removed the star, while the Replayer's
        pane asked. The question carries this hand's identity, so a confirmation left
        open across a reload or the next hand cannot land on another one.
        """
        hand_id = int(hand_id)
        service = HandReviewService(HandBookmarkRepository(self.db))
        try:
            if service.is_favorite(hand_id):
                removal = service.removal(hand_id)
                if removal is not None and removal.destructive and not confirm_favorite_removal(self.host, removal):
                    return True  # still a favorite: the row and its star never moved
                if removal is not None:
                    service.remove(removal)
                marked = False
            else:
                marked = service.mark(hand_id)
        except StaleAnnotationState:
            # Another window saved an annotation while the question was open.
            log.warning("The annotations of hand %s changed during the removal", hand_id)
            QMessageBox.warning(
                self.host,
                _("Favorite hands"),
                _("The annotations of this hand changed in another window; nothing was deleted."),
            )
            return None
        except Exception:  # noqa: BLE001 - tell the user, keep the viewer usable.
            log.exception("Could not change the favorite state of hand %s", hand_id)
            self.db.rollback()
            QMessageBox.warning(
                self.host, _("Favorite hands"), _("The favorite state of this hand could not be saved.")
            )
            return None
        self._apply_favorite_state(hand_id, marked)
        return marked

    def _apply_favorite_state(self, hand_id: int, marked: bool) -> None:
        """Bring the page metadata, the row cells and the filter in line with ``marked``."""
        if marked:
            self.column.remember(hand_id)
        else:
            # The removal took its tags, note and review state with it (#1081).
            self.column.forget(hand_id)
        row = self.column.row_of(int(hand_id))
        if row is not None:
            self.column.repaint_row(row, int(hand_id))
        self.host._annotation_population_changed()  # pylint: disable=protected-access

    # -- what a person can do to the hands a control names ----------------
    def assign_tag(self, tag_id: int, checked: bool) -> None:
        """Add or remove one tag on every hand the control acts on, then repaint them.

        Tagging a stored hand that was never bookmarked also favorites it, as the
        picker of #1083 does, and the row shows the star as soon as the write is
        committed -- the change is never silent (#976).
        """
        hands = self.targets()
        if not hands:
            return
        service = HandReviewService(HandBookmarkRepository(self.db))
        favourited = False
        try:
            for hand_id in hands:
                if checked:
                    favourited = service.assign_tag(hand_id, tag_id) or favourited
                else:
                    service.unassign_tag(hand_id, tag_id)
        except Exception:  # noqa: BLE001 - tell the user, keep the viewer usable.
            log.exception("Could not change the tags of %s", hands)
            self.db.rollback()
            QMessageBox.warning(self.host, _("Tags of this hand"), _("The tags of this hand could not be saved."))
            self.host._annotation_refreshed(hands)  # pylint: disable=protected-access
            return
        self.host._annotation_refreshed(hands)  # pylint: disable=protected-access
        if favourited:
            self.host._annotation_status(  # pylint: disable=protected-access
                _("Tagging a hand also adds it to your favorites")
            )
        self.host._annotation_population_changed()  # pylint: disable=protected-access

    def create_tag(self, name: str) -> None:
        """Create the tag typed in the row picker and put it on the hands it acts on.

        A refused name is explained and left in the field, so it can be corrected.
        """
        hands = self.targets()
        if not hands:
            return
        try:
            _tag, favourited = HandReviewService(HandBookmarkRepository(self.db)).create_tag_on(name, hands)
        except Exception as exc:  # noqa: BLE001 - tell the user, keep the viewer usable.
            log.exception("Could not create the tag %r on %s", name, hands)
            self.db.rollback()
            reason = str(exc) if isinstance(exc, BookmarkError) else _("The tag was not created.")
            QMessageBox.warning(self.host, _("Tags of this hand"), reason)
            self.host._annotation_refreshed(hands)  # pylint: disable=protected-access
            return
        self.host.row_tags.view().new_tag.clear()
        self.host._annotation_refreshed(hands)  # pylint: disable=protected-access
        self.host._refresh_row_tags()  # pylint: disable=protected-access
        if favourited:
            self.host._annotation_status(  # pylint: disable=protected-access
                _("Tagging a hand also adds it to your favorites")
            )
        self.host._annotation_population_changed()  # pylint: disable=protected-access

    def clear_tags(self) -> list[int]:
        """Remove every tag from the hands the control acts on; the favorites stay."""
        hands = self.targets()
        if not hands:
            return []
        service = HandReviewService(HandBookmarkRepository(self.db))
        cleared: list[int] = []
        try:
            cleared = [hand_id for hand_id in hands if service.clear_tags(hand_id)]
        except Exception:  # noqa: BLE001 - tell the user, keep the viewer usable.
            log.exception("Could not clear the tags of %s", hands)
            self.db.rollback()
            QMessageBox.warning(self.host, _("Tags of this hand"), _("The tags of this hand could not be saved."))
        if cleared:
            self.host._annotation_refreshed(cleared)  # pylint: disable=protected-access
            self.host._annotation_population_changed()  # pylint: disable=protected-access
        return cleared

    def manage_tags(self, reload_catalogue: Callable[[], Any] | None = None) -> None:
        """Open the tag list; ``reload_catalogue`` runs afterwards when a survey needs it."""
        TagManagerDialog(HandBookmarkRepository(self.db), self.host).exec()
        if reload_catalogue is not None:
            reload_catalogue()

    # -- the menu --------------------------------------------------------
    def add_to_menu(self, menu: QMenu, hand_id: int, anchor: QPoint | None = None) -> None:
        """Tags for any hand, then the note and review status a favorite already holds.

        The tags entry opens the shared picker of #1083 on the hand the menu was
        opened on -- or on every hand of an explicit selection it belongs to -- while
        the note and the review mark need a bookmark that already exists.
        """
        hands = self.menu_hands(hand_id)
        tags_action = menu.addAction(
            _("Edit tags…") if len(hands) == 1 else _("Edit the tags of these {n} hands…").format(n=len(hands))
        )
        if tags_action is not None:
            tags_action.triggered.connect(lambda _checked=False: self.open_tags(hands, anchor))
        if int(hand_id) not in self.bookmarked:
            return
        reviewed = self.review_status_of(hand_id) == REVIEW_REVIEWED
        for label, slot in (
            (_("Edit note…"), lambda _checked=False: self.edit_note(hand_id)),
            (
                _("Mark as to review") if reviewed else _("Mark as reviewed"),
                lambda _checked=False, reviewed=reviewed: self.set_reviewed(
                    hand_id, REVIEW_UNREVIEWED if reviewed else REVIEW_REVIEWED
                ),
            ),
        ):
            action = menu.addAction(label)
            if action is not None:
                action.triggered.connect(slot)

    def menu_hands(self, hand_id: int) -> list[int]:
        """The hands a menu acts on: the whole explicit selection the row is part of."""
        selected = self.host._annotation_selection()  # pylint: disable=protected-access
        return selected if int(hand_id) in selected else [int(hand_id)]

    def open_tags(self, hands: Sequence[int], anchor: QPoint | None = None) -> None:
        """Open the row picker on ``hands``, at the point a menu was opened on."""
        self.host._annotation_open_tags(list(hands), anchor)  # pylint: disable=protected-access

    # -- saving ----------------------------------------------------------
    def _save(self, work: Callable[[], Any], parent: Any = None) -> bool:
        """Run one write, keeping the viewer usable and telling the user when it fails."""
        try:
            work()
        except Exception:  # noqa: BLE001 - tell the user, keep the viewer usable.
            log.exception("Could not save a favorite hand change")
            self.db.rollback()
            QMessageBox.warning(
                parent or self.host, _("Favorite hands"), _("The change to this hand could not be saved.")
            )
            return False
        return True
