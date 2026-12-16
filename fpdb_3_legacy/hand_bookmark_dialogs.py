"""Dialogs of the favorite-hand workflow: a hand's tags and the tag list (#973, #976).

They only talk to ``HandBookmarkRepository``; the Hand Viewer decides what to
refresh afterwards. A repository error is shown to the user and leaves the dialog
open, so nothing is closed on a failed write.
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
    """Tick the tags of one favorite hand; a new tag can be created on the spot."""

    def __init__(self, repo: HandBookmarkRepository, hand_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Tags of this hand"))
        self.repo = repo
        self.hand_id = int(hand_id)
        bookmark = repo.get(self.hand_id)
        self._current = set(bookmark.tags) if bookmark else set()
        layout = QVBoxLayout(self)
        self.tag_list = QListWidget()
        self.tag_list.setAccessibleName(_("Tags"))
        for tag in repo.list_tags():
            self._add_item(tag.name, tag.name in self._current)
        layout.addWidget(self.tag_list)
        row = QHBoxLayout()
        self.new_tag = QLineEdit()
        self.new_tag.setPlaceholderText(_("New tag"))
        self.new_tag.returnPressed.connect(self.add_new_tag)
        add = QPushButton(_("Add"))
        add.clicked.connect(self.add_new_tag)
        row.addWidget(self.new_tag)
        row.addWidget(add)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_item(self, name: str, checked: bool) -> None:
        item = QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.tag_list.addItem(item)

    def add_new_tag(self) -> None:
        name = self.new_tag.text().strip()
        if not name:
            return
        try:
            tag = self.repo.create_tag(name)
        except Exception as exc:  # noqa: BLE001 - shown, the dialog stays open
            _warn(self, _("Tags"), exc)
            return
        for row in range(self.tag_list.count()):
            item = self.tag_list.item(row)
            if item is not None and item.text() == tag.name:
                item.setCheckState(Qt.CheckState.Checked)
                break
        else:
            self._add_item(tag.name, True)
        self.new_tag.clear()

    def chosen_tags(self) -> set[str]:
        chosen = set()
        for row in range(self.tag_list.count()):
            item = self.tag_list.item(row)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                chosen.add(item.text())
        return chosen

    def accept(self) -> None:
        chosen = self.chosen_tags()
        try:
            self.repo.set_tags(self.hand_id, chosen)
        except Exception as exc:  # noqa: BLE001 - shown, the dialog stays open
            log.exception("Could not save the tags of hand %s", self.hand_id)
            _warn(self, _("Tags"), exc)
            return
        super().accept()


class TagManagerDialog(QDialog):
    """Create, rename and delete tags; deleting asks first."""

    def __init__(self, repo: HandBookmarkRepository, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Manage tags"))
        self.repo = repo
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(_("Tags are yours: they are never set by the program.")))
        self.tag_list = QListWidget()
        self.tag_list.setAccessibleName(_("Tags"))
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
        self.tag_list.clear()
        for tag in self.repo.list_tags():
            self.tag_list.addItem(tag.name)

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
