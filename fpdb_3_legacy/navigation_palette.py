"""Keyboard search for the existing desktop navigation destinations."""

import unicodedata

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.nav_sidebar import NAVIGATION


def _search_text(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def assign_palette_shortcut(action, actions):
    """Leave the menu available when another action already owns the shortcut."""
    shortcut = QKeySequence("Ctrl+K")
    if any(other is not action and shortcut in other.shortcuts() for other in actions):
        return False
    action.setShortcut(shortcut)
    return True


class NavigationPalette(QDialog):
    """Search translated screen names without opening any destination."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.entries = [(group, entry) for group in NAVIGATION for entry in group.entries]
        self.selected_entry = None
        self.setWindowTitle(_("Find a screen"))
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(_("Search screens"))
        self.search.setAccessibleName(_("Search screens"))
        self.results = QListWidget(self)
        self.results.setAccessibleName(_("Screens"))
        self.hint = QLabel(_("Choose a screen and press Enter."), self)
        self.hint.setWordWrap(True)
        layout = QVBoxLayout(self)
        for widget in (self.search, self.results, self.hint):
            layout.addWidget(widget)
        self.resize(440, 340)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._choose)
        self.results.itemActivated.connect(lambda _item: self._choose())
        self._filter("")
        self.search.setFocus()

    def _available(self, entry):
        return callable(getattr(self.owner, entry.handler, None))

    def _filter(self, text):
        self.results.clear()
        terms = _search_text(text).split()
        first = None
        for group, entry in self.entries:
            label = f"{_(group.title)} · {_(entry.label)}"
            if not all(term in _search_text(label) for term in terms):
                continue
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            if not self._available(entry):
                item.setText(label + " — " + _("Screen unavailable"))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            elif first is None:
                first = item
            self.results.addItem(item)
        if first is not None:
            self.results.setCurrentItem(first)
        self.hint.setText(_("Choose a screen and press Enter.") if first else _("No available screens match."))

    def _choose(self):
        item = self.results.currentItem()
        entry = item.data(Qt.ItemDataRole.UserRole) if item else None
        if entry is None or not self._available(entry):
            self.hint.setText(_("This screen is unavailable."))
            return
        self.selected_entry = entry
        self.accept()


def show_navigation_palette(owner):
    """Dispatch once after confirmation and recheck the destination."""
    existing = getattr(owner, "_navigation_palette", None)
    if existing is not None:
        existing.raise_()
        existing.activateWindow()
        return
    focus = QApplication.focusWidget()
    dialog = NavigationPalette(owner)
    owner._navigation_palette = dialog
    try:
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        entry = dialog.selected_entry if accepted else None
    finally:
        owner._navigation_palette = None
        dialog.deleteLater()
        if focus is not None:
            try:
                focus.setFocus()
            except RuntimeError:
                pass  # The original widget may have been closed during the dialog.
    if entry is not None and callable(getattr(owner, entry.handler, None)):
        owner._open_navigation_entry(entry, allow_autostart=False)
