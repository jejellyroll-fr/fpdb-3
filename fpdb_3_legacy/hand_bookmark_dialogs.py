"""Dialogs of the favorite-hand workflow: a hand's tags and the tag list (#973, #976, #1083).

They only talk to ``HandBookmarkRepository``; the Hand Viewer decides what to
refresh afterwards. A repository error is shown to the user and leaves the dialog
open, so nothing is closed on a failed write.

The tag dialog is no longer a list of bare names with an OK button: it hosts the
same :class:`fpdb_3_legacy.tag_widgets.TagCatalogView` the Replayer's pane and the
Hand Viewer's filter use, so a tag is recognised by its icon and its accent, is
found by typing, and is applied or removed one at a time as it is toggled (#1083).
Every toggle is committed immediately, which is why the dialog ends with one
Close button: there is nothing left to cancel, and closing reports whether
anything was saved.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hand_bookmarks import BookmarkError, HandBookmarkRepository
from fpdb_3_legacy.hand_review_actions import (
    REMOVAL_DRAFT,
    REMOVAL_NOTE,
    REMOVAL_REVIEWED,
    REMOVAL_TAGS,
    FavoriteRemoval,
)
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.tag_presentation import visual
from fpdb_3_legacy.tag_widgets import ASSIGN, TagCatalogView, TagChipRow, tag_icon

log = get_logger("db")


def _warn(parent: QWidget | None, title: str, exc: Exception) -> None:
    QMessageBox.warning(parent, title, str(exc) if isinstance(exc, BookmarkError) else _("The change was not saved."))


def _removal_lines(removal: FavoriteRemoval) -> list[str]:
    """One line per loss, in the order :mod:`fpdb_3_legacy.hand_review_actions` reports them."""
    known = {
        REMOVAL_NOTE: _("the private note of this hand"),
        REMOVAL_TAGS: _("the {count} tag(s) linked to this hand").format(count=len(removal.tags)),
        REMOVAL_REVIEWED: _("the reviewed status of this hand"),
        REMOVAL_DRAFT: _("the note and status you typed and have not saved yet"),
    }
    return [f"- {known[reason]}" for reason in removal.reasons if reason in known]


def confirm_favorite_removal(parent: QWidget | None, removal: FavoriteRemoval) -> bool:
    """Ask before a removal that would take annotations with it (#1081); True when accepted.

    The question names the hand and every loss, and No is the default answer, so a
    stray Return or a closed dialog keeps the annotations. Only the favorites of a
    bookmark holding a note, tags, a review status or an unsaved draft get here:
    an unannotated favorite is removed at once, which keeps ordinary marking one
    click. Nothing is deleted here; the caller removes and handles its failure.
    """
    message = [_("Removing {hand} from your favorites also deletes:").format(hand=removal.site_hand_no)]
    message.extend(_removal_lines(removal))
    message.append(_("The hand itself, its statistics and the tag definitions stay."))
    answer = QMessageBox.question(
        parent,
        _("Remove favorite"),
        "\n".join(message),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


class HandTagsDialog(QDialog):
    """Apply and remove the tags of one favorite hand, on the picker every surface shares."""

    def __init__(self, repo: HandBookmarkRepository, hand_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Tags of this hand"))
        self.repo = repo
        self.hand_id = int(hand_id)
        self._changed = False
        layout = QVBoxLayout(self)
        # What the hand carries right now, in the same compact renderer the pane shows.
        self.chips = TagChipRow(empty_text=_("No tags yet"))
        self.chips.setObjectName("handTagsChips")
        layout.addWidget(self.chips)
        self.view = TagCatalogView(mode=ASSIGN)
        self.view.tagToggled.connect(self._toggled)
        self.view.clearRequested.connect(self._clear)
        self.view.manageRequested.connect(self._manage)
        self.view.createRequested.connect(self._create)
        layout.addWidget(self.view, 1)
        self.hint = QLabel(_("A tag is saved as soon as it is applied; the hands and the notes stay."))
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close_dialog)
        layout.addWidget(buttons)
        self.refresh()

    # -- state ------------------------------------------------------------
    def tags(self) -> tuple[int, ...]:
        """The ids of the tags this hand carries, as last read."""
        return self.view.assigned()

    def changed(self) -> bool:
        """Whether anything was saved through this dialog."""
        return self._changed

    def refresh(self) -> None:
        """Re-read the catalogue and the tags of this hand; a failed read leaves it empty."""
        try:
            catalog = self.repo.list_tags()
            carried = {tag.id for tag in self.repo.tags_for_hand_ids([self.hand_id]).get(self.hand_id, ())}
        except Exception:  # noqa: BLE001 - shown; nothing is guessed
            log.exception("Could not read the tags of hand %s", self.hand_id)
            QMessageBox.warning(self, _("Tags"), _("The tags could not be read."))
            catalog, carried = [], set()
        self.view.set_catalog(catalog, sorted(carried))
        self.chips.set_tags([visual(tag) for tag in catalog if tag.id in carried])

    def close_dialog(self) -> None:
        """Close, telling the caller whether a change was saved."""
        self.reject()

    def reject(self) -> None:  # Qt override
        """Report what was saved on every close path: the Close button, Escape and the X.

        Each toggle is committed as it is made, so a window closed with the title bar's
        X has still saved something; returning Rejected there would leave the caller
        believing nothing changed and keep a hand that no longer matches the filter on
        screen (#1083).

        This is the one place that answers, because Qt routes every dismissal here:
        the Close button through :meth:`close_dialog`, Escape, and the X through
        ``QDialog.closeEvent``, which calls ``reject()``. No other path may decide the
        result on its own, or one of them would start lying about what was saved.
        """
        self.done(QDialog.DialogCode.Accepted if self._changed else QDialog.DialogCode.Rejected)

    # -- actions ----------------------------------------------------------
    def _toggled(self, tag_id: int, checked: bool) -> None:
        try:
            bookmark = self.repo.get(self.hand_id)
            current = {tag.id for tag in self.repo.tags_for_hand_ids([self.hand_id]).get(self.hand_id, ())}
            if bookmark is None:
                # A tag link needs a bookmark: tagging a stored hand marks it, as the pane does.
                self.repo.mark(self.hand_id)
                current = set()
            wanted = current | {tag_id} if checked else current - {tag_id}
            self.repo.set_tag_ids(self.hand_id, wanted)
        except Exception as exc:  # noqa: BLE001 - shown; the list goes back to the stored truth
            log.exception("Could not change the tags of hand %s", self.hand_id)
            _warn(self, _("Tags"), exc)
            self.refresh()
            return
        self._changed = True
        self.refresh()

    def _clear(self) -> None:
        try:
            self.repo.set_tag_ids(self.hand_id, ())
        except Exception as exc:  # noqa: BLE001 - shown; the tags stay as they were
            log.exception("Could not clear the tags of hand %s", self.hand_id)
            _warn(self, _("Tags"), exc)
            self.refresh()
            return
        self._changed = True
        self.refresh()

    def _create(self, name: str) -> None:
        try:
            tag = self.repo.create_tag(name)
        except Exception as exc:  # noqa: BLE001 - shown; the dialog stays open
            log.exception("Could not create the tag %r", name)
            _warn(self, _("Tags"), exc)
            return
        self.view.new_tag.clear()
        self._toggled(tag.id, True)

    def _manage(self) -> None:
        TagManagerDialog(self.repo, self).exec()
        self.refresh()


class TagManagerDialog(QDialog):
    """Create, rename and delete tags; deleting asks first and names what it touches.

    Each entry carries its tag's icon, so a definition is recognised here exactly
    as it is in the picker (#1083). Deleting a definition unlinks it from every
    hand and keeps the hands, their notes and their other tags.
    """

    def __init__(self, repo: HandBookmarkRepository, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Manage tags"))
        self.repo = repo
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(_("Tags are yours: they are never set by the program.")))
        self.tag_list = QListWidget()
        self.tag_list.setAccessibleName(_("Tags"))
        self.tag_list.setAccessibleDescription(_("The tags you and fpdb offer, with the icon each is drawn with"))
        layout.addWidget(self.tag_list)
        row = QHBoxLayout()
        for label, slot in (
            (_("New…"), self.create_tag),
            (_("Rename…"), self.rename_tag),
            (_("Delete…"), self.delete_tag),
        ):
            button = QPushButton(label)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.refresh()

    def refresh(self) -> None:
        """List the catalogue with each tag's icon and its accessible description."""
        self.tag_list.clear()
        for tag in self.repo.list_tags():
            shown = visual(tag)
            item = QListWidgetItem(tag.name)
            item.setIcon(tag_icon(shown))
            item.setToolTip(shown.tooltip)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, shown.accessible)
            self.tag_list.addItem(item)

    def _selected(self) -> str | None:
        item = self.tag_list.currentItem()
        return item.text() if item is not None else None

    def _ask(self, title: str, label: str, text: str = "") -> str | None:
        value, ok = QInputDialog.getText(self, title, label, QLineEdit.EchoMode.Normal, text)
        return value if ok and value.strip() else None

    def create_tag(self) -> None:
        name = self._ask(_("New tag"), _("Tag name"))
        if name is None:
            return
        self._run(lambda: self.repo.create_tag(name))

    def rename_tag(self) -> None:
        old = self._selected()
        if old is None:
            return
        new = self._ask(_("Rename tag"), _("Tag name"), old)
        if new is None:
            return
        self._run(lambda: self.repo.rename_tag(old, new))

    def delete_tag(self) -> None:
        name = self._selected()
        if name is None:
            return
        answer = QMessageBox.question(
            self,
            _("Delete tag"),
            _("Delete the tag '{name}'? It is removed from every hand that has it; the hands stay favorites.").format(
                name=name
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._run(lambda: self.repo.delete_tag(name))

    def _run(self, work: Any) -> None:
        try:
            work()
        except Exception as exc:  # noqa: BLE001 - shown, the list stays as it was
            log.exception("Tag change failed")
            _warn(self, _("Manage tags"), exc)
        self.refresh()
