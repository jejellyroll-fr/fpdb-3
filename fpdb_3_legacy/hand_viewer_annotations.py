"""The annotations column of a Hand Viewer: one read per page, one cell per row (#976).

The cash Hand Viewer and the tournament one are separate tables with separate
queries, and the issue is explicit that bringing the second to parity must reuse
the components rather than clone the first. This module is that component for the
part #976 adds: it holds the annotations of the rows on screen, reads them in a
bounded number of statements when a page arrives, builds the cell that draws them,
repaints exactly the rows an edit touched, and keeps the rule that the favorite
mark lives in the Annotations column or in the Flags cell -- never in both.

It owns no widget and no query of its own: it is handed the model, the column map
and a callable returning the database, so a viewer keeps its own paging, sorting
and layout code and both viewers share this one. Nothing here reads during
painting: :meth:`AnnotationsColumn.item` composes a cell out of the metadata a page
read in advance, which is what makes a page cost two statements however many rows
it holds.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QStandardItem
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.annotation_cell import annotations_pixmap, annotations_words, exported_annotations
from fpdb_3_legacy.cell_colors import row_grounds, theme_palette
from fpdb_3_legacy.hand_annotation_metadata import STAR_IN_FLAGS_COLUMN, AnnotationGeneration, HandAnnotations
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_viewer_selection import SELECTED_DECORATION_ROLE
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.table_export import EXPORT_ROLE

log = get_logger("hand_viewer_annotations")

#: How many times a read is taken when an edit lands while it is in flight. Two is
#: enough to notice the edit and read again; past that the row keeps what it shows.
READ_ATTEMPTS = 2

#: The two pictures of a cell: on a plain row, and on a selected one.
_PICTURE_ROLES = (Qt.ItemDataRole.DecorationRole, SELECTED_DECORATION_ROLE)
_CELL_ROLES = (*_PICTURE_ROLES, EXPORT_ROLE, Qt.ItemDataRole.AccessibleTextRole)


class AnnotationsColumn:  # pylint: disable=too-many-instance-attributes  # model, columns, read, repaint
    """The manual annotations of the hands on screen, and the column that shows them.

    ``star_in_flags`` answers whether the Flags cell still carries the favorite
    mark, which is true only while this column is hidden (#973, #976); it is a
    callable because a viewer answers it from its own state each time. ``row_tint`` is
    how strongly the viewer tints a row by its result, which the marks must read on.
    """

    def __init__(
        self,
        model: Any,
        colnum: Mapping[str, int],
        database: Callable[[], Any],
        *,
        star_in_flags: Callable[[], bool],
        row_tint: float = 0.0,
    ) -> None:
        self.model = model
        self.colnum = dict(colnum)
        self._database = database
        self._star_in_flags = star_in_flags
        self._row_tint = row_tint
        # A page often repeats the same visual annotation state across many rows.
        # Reuse its pixmap and accessible text instead of drawing the same cell for
        # every hand; the key includes the palette and device ratio so theme/DPI
        # changes still produce the right image.
        self._cell_cache: dict[tuple[Any, ...], tuple[QPixmap, QPixmap]] = {}
        # The annotations of the page on screen, replaced as a whole per page so a
        # cell never has to look at a half-updated map.
        self.annotations: dict[int, HandAnnotations] = {}
        # Every edit bumps it, so a read started before the edit cannot overwrite
        # the row with what it saw (#917, #976).
        self.generation = AnnotationGeneration()

    # -- reading ---------------------------------------------------------
    @property
    def bookmarked(self) -> frozenset[int]:
        """The favorites among the hands on screen: a hand with annotations is one."""
        return frozenset(self.annotations)

    def of(self, hand_id: Any) -> HandAnnotations | None:
        """The annotations of one hand, or None when it holds no bookmark."""
        return self.annotations.get(int(hand_id))

    def tag_ids(self, hand_id: Any) -> tuple[int, ...]:
        """The tags one hand carries, empty when it holds no bookmark at all.

        A hand with no bookmark is not absent from what a selection carries: it
        carries no tag, which is what makes a tag shared only when every selected
        hand has it. Dropping such a hand instead would report the other hands' tags
        as set everywhere and a toggle would then remove rather than add (#976).
        """
        found = self.of(hand_id)
        return () if found is None else found.tag_ids

    def load(self, hand_ids: Sequence[Any]) -> None:
        """Read the annotations of a whole page in one bounded read and replace them."""
        self._cell_cache.clear()
        found = self.read([int(hand_id) for hand_id in hand_ids])
        # A read that straddled an edit is not applied at all: the page then shows
        # no annotation rather than one the database may no longer hold, and the
        # next page, reload or edit reads it again (#917).
        self.annotations = {} if found is None else dict(found)

    def read(self, hand_ids: Sequence[int]) -> dict[int, HandAnnotations] | None:
        """The annotations of ``hand_ids``, or None when what was read cannot be trusted.

        A read takes a generation token before it starts and is applied only while
        that token is current. When an annotation edit lands during the read, the
        answer describes an older state and would overwrite the row the edit just
        updated; it is dropped and the read is taken once more. A second straddled
        read returns None, so the caller keeps what the rows show: an annotation
        somebody just saved is never replaced by a page read that predates it.
        """
        database = self._database()
        if database is None or not hand_ids:
            return {}
        for attempt in range(1, READ_ATTEMPTS + 1):
            token = self.generation.snapshot()
            try:
                found = HandBookmarkRepository(database).annotations_for_hand_ids(list(hand_ids))
            except Exception:  # noqa: BLE001 - a bookmark problem must not stop the hands being shown.
                log.exception("Could not read the annotations of the page")
                database.rollback()
                return None
            if not self.generation.stale(token):
                return found
            log.warning("An annotation edit landed during page read %d; reading the page again", attempt)
        return None

    def reload_page(self, hand_ids: Sequence[Any]) -> None:
        """Read the page again and repaint it, for a change to the tag catalogue."""
        page = [int(hand_id) for hand_id in hand_ids]
        self._cell_cache.clear()
        found = self.read(page)
        if found is None:
            return
        self.annotations = dict(found)
        for row, hand_id in enumerate(page):
            self.repaint_row(row, hand_id)

    def refresh(self, hand_ids: Sequence[Any]) -> None:
        """Re-read the metadata of a few rows and repaint only those (#976).

        An edit touches the hands it was made on and nothing else: what they carry
        is read back in one joined statement, the generation is bumped so a
        page read started before the edit is dropped, and the visible rows named
        here are repainted. The filters are the caller's business: this cannot know
        whether the change altered the population the query describes.
        """
        ids = [int(hand_id) for hand_id in hand_ids]
        if not ids:
            return
        self._cell_cache.clear()
        self.generation.bump()
        found = self.read(ids)
        if found is not None:
            for hand_id in ids:
                if hand_id in found:
                    self.annotations[hand_id] = found[hand_id]
                else:
                    self.annotations.pop(hand_id, None)
        for hand_id in ids:
            row = self.row_of(hand_id)
            if row is not None:
                self.repaint_row(row, hand_id)

    def forget(self, hand_id: Any) -> None:
        """Drop one hand's annotations, for a removal that deleted them with the bookmark."""
        self.generation.bump()
        self._cell_cache.clear()
        self.annotations.pop(int(hand_id), None)

    def remember(self, hand_id: Any) -> None:
        """Record the edit of one hand; the generation says reads before it are stale."""
        self.generation.bump()
        self._cell_cache.clear()
        self.annotations.setdefault(int(hand_id), HandAnnotations(hand_id=int(hand_id)))

    # -- what a row shows -------------------------------------------------
    def words(self, hand_id: Any) -> str:
        """What the cell announces: the favorite mark, every tag, the note, the review."""
        return annotations_words(self.of(hand_id))

    def flags_text(self, hand_id: Any, flags: str) -> str:
        """The Flags cell: the hand's own facts, and the star only when no column shows it."""
        if self._star_in_flags() and int(hand_id) in self.annotations:
            return f"{STAR_IN_FLAGS_COLUMN} {flags}".rstrip()
        return flags

    def item(self, hand_id: Any) -> QStandardItem:
        """The Annotations cell of one hand, built from the page metadata (#976).

        The cell is a picture -- a star, the tag icons, ``+N``, a note-presence mark
        and a review tick -- that says all of it in words too, in its accessible
        name and its tooltip. A copy or a CSV carries the star alone, so a tag name
        or a private note never leaves through an export.
        """
        annotations = self.of(hand_id)
        colors = theme_palette()
        app = QApplication.instance()
        ratio = float(app.devicePixelRatio()) if app is not None else 1.0
        key = (
            annotations is not None,
            () if annotations is None else annotations.tags,
            False if annotations is None else annotations.has_note,
            "" if annotations is None else annotations.review_status,
            tuple(colors.items()),
            ratio,
        )
        pictures = self._cell_cache.get(key)
        if pictures is None:
            # No single ink reads both on a row and on the selection, so there are two pictures.
            plain, selected = (
                annotations_pixmap(annotations, colors=colors, grounds=grounds, ratio=ratio)
                for grounds in (row_grounds(colors, self._row_tint), (colors["selection"],))
            )
            pictures = self._cell_cache[key] = (plain, selected)
        item = QStandardItem("")
        item.setEditable(False)
        for role, picture in zip(_PICTURE_ROLES, pictures, strict=True):
            item.setData(picture, role)
        words = annotations_words(annotations)
        if words:
            item.setData(words, Qt.ItemDataRole.AccessibleTextRole)
            item.setToolTip(words)
        item.setData(exported_annotations(annotations), EXPORT_ROLE)
        return item

    def fill(self, item: QStandardItem, hand_id: Any) -> QStandardItem:
        """Make ``item`` the Annotations cell of one hand, keeping its tint and its tooltip."""
        fresh = self.item(hand_id)
        item.setText("")
        for role in _CELL_ROLES:
            item.setData(fresh.data(role), role)
        return fresh

    # -- repainting -------------------------------------------------------
    def row_of(self, hand_id: Any) -> int | None:
        """The row of ``hand_id`` on the page, or None when it is not on screen."""
        column = self.colnum.get("HandId")
        if column is None:
            return None
        wanted = int(hand_id)
        for row in range(self.model.rowCount()):
            item = self.model.item(row, column)
            if item is None:
                continue
            try:
                if int(item.text()) == wanted:
                    return row
            except (TypeError, ValueError):
                continue
        return None

    def repaint_row(self, row: int, hand_id: Any) -> None:
        """Repaint the Flags and Annotations cells of ``row``."""
        self._recolour_flags(row, int(hand_id))
        self._repaint_cell(row, int(hand_id))

    def repaint_page(self) -> None:
        """Repaint both cells of every row on the page, keeping each row's own tint."""
        for row, hand_id in self._rows():
            self.repaint_row(row, hand_id)

    def refresh_theme(self) -> None:
        """Draw the marks of the page again in the colours of the theme now applied (#1151)."""
        self._cell_cache.clear()
        for row, hand_id in self._rows():
            item = self.model.item(row, self.colnum["Annotations"])
            if item is not None:
                self.fill(item, hand_id)

    def _rows(self) -> Iterator[tuple[int, int]]:
        """Each row of the page and the hand it shows."""
        column = self.colnum.get("HandId")
        if column is None:
            return
        for row in range(self.model.rowCount()):
            item = self.model.item(row, column)
            if item is None:
                continue
            try:
                yield row, int(item.text())
            except (TypeError, ValueError):
                continue

    def _recolour_flags(self, row: int, hand_id: int) -> None:
        """Keep the Flags cell factual, with the star only while this column is hidden.

        A table with no Flags column at all -- the tournament viewer has none, its
        hands carrying no AI/SD facts -- simply has nothing to recolour, and the star
        stays in this column whatever ``star_in_flags`` answers (#976).
        """
        if "Flags" not in self.colnum:
            return
        item = self.model.item(row, self.colnum["Flags"])
        if item is None:
            return
        base = item.text().removeprefix(STAR_IN_FLAGS_COLUMN).strip()
        item.setText(self.flags_text(hand_id, base))

    def _repaint_cell(self, row: int, hand_id: int) -> None:
        """Draw the Annotations cell of ``row`` again, keeping the row's tint."""
        item = self.model.item(row, self.colnum["Annotations"])
        if item is None:
            return
        item.setToolTip(self.fill(item, hand_id).toolTip())


__all__ = ["AnnotationsColumn"]
