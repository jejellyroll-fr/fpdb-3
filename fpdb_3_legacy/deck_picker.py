# deck_picker.py
# PokerStats, an online poker statistics tracking software for Linux
# Copyright (C) 2007-2011 Mika Boström <bostik@iki.fi>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
"""Deck picker widget with a live preview (#1187, phase 2 preparation).

A reusable widget that picks a card face set and a card back
**independently**, with a live preview strip: A♠ K♥ Q♦ J♣ and the ten at
the real 30x42 viewer size, a back, and an overlapping six-card PLO hand.
Only complete, valid sets are selectable (#1183). Keyboard selection works
through the list widgets, deck display names are message ids translated at
display time (the ``filter_presentation.py`` ``N_()`` pattern), and every
control carries an accessible name and description.

i18n audit (#1187 phase 2 prep): the accessible names of the face list and
the preview reuse the existing ``Card deck`` / ``Current card deck preview``
msgids (the replayer selector's tooltips, same roles) rather than adding
near-duplicate strings; the deck/back display names and the remaining
labels have no existing msgid and stay marked with ``N_()``/``_()`` for the
catalogue merge that follows the help-center PR (#1227).

The widget only emits ``choiceChanged(face, back)``: *where* the choice is
persisted (shared ``hud_ui`` node vs per-screen override) is the caller's
decision, wired in #1187 phase 2. Nothing here touches ``GuiReplayer.py``
or ``config_hud_ui.py``.

Preview painting follows the #1204 lesson: the canvas is DPR-tagged and
painted in **logical** coordinates, because a painter opened on a
DPR-tagged pixmap already scales.
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import Deck, deck_preferences
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _

#: Display names of the shipped decks, by message id. Unknown deck ids fall
#: back to their raw directory name. N_() marks the strings for extraction
#: without translating them at import; they are translated with _() when shown.
DECK_NAME_MESSAGES: Final[dict[str, str]] = {
    "simple": N_("Simple"),
    "colour": N_("Colour"),
    "bordered": N_("Bordered"),
    "goodall": N_("Goodall"),
    "simple_4color": N_("Simple four-colour"),
    "simple_flat_4color": N_("Simple flat four-colour"),
    "pro_4c": N_("Pro 4C"),
    "solid_4c": N_("Solid 4C"),
    "jumbo_4c": N_("Jumbo 4C"),
    "eclipse_4c": N_("Eclipse 4C"),
    "circuit_4c": N_("Circuit 4C"),
    "carbon_4c": N_("Carbon 4C"),
    "riviera_4c": N_("Riviera 4C"),
    "sundae_4c": N_("Sundae 4C"),
    "tempo_4c": N_("Tempo 4C"),
    "orbit_4c": N_("Orbit 4C"),
    "prism_4c": N_("Prism 4C"),
    "pop_4c": N_("Pop! 4C"),
    "kyoto_4c": N_("Kyoto 4C"),
    "vitrail_4c": N_("Vitrail 4C"),
    "rodeo_4c": N_("Rodeo 4C"),
    "white": N_("White"),
    Deck.PLACEHOLDER_DECK_TYPE: N_("Unknown (placeholder)"),
}

#: Display names of the shipped backs, by message id.
BACK_NAME_MESSAGES: Final[dict[str, str]] = {
    "back03": N_("Back 03"),
    "back03old": N_("Back 03 (old)"),
    "back04": N_("Back 04"),
    "back04-old": N_("Back 04 (old)"),
    "pro_4c": N_("Pro 4C"),
    "solid_4c": N_("Solid 4C"),
    "jumbo_4c": N_("Jumbo 4C"),
    "eclipse_4c": N_("Eclipse 4C"),
    "circuit_4c": N_("Circuit 4C"),
    "carbon_4c": N_("Carbon 4C"),
    "riviera_4c": N_("Riviera 4C"),
    "sundae_4c": N_("Sundae 4C"),
    "tempo_4c": N_("Tempo 4C"),
    "orbit_4c": N_("Orbit 4C"),
    "prism_4c": N_("Prism 4C"),
    "pop_4c": N_("Pop! 4C"),
    "kyoto_4c": N_("Kyoto 4C"),
    "vitrail_4c": N_("Vitrail 4C"),
    "rodeo_4c": N_("Rodeo 4C"),
}

#: The preview cards: four suits, then the ten (rank token T, file "10").
PREVIEW_CARDS: Final[tuple[tuple[str, int], ...]] = (
    ("s", 14),
    ("h", 13),
    ("d", 12),
    ("c", 11),
    ("s", 10),
)

#: The overlapping PLO hand: six spades, drawn with a step smaller than the
#: card width so the rank indices stay legible in the visible strip.
PLO_CARDS: Final[tuple[tuple[str, int], ...]] = (
    ("s", 14),
    ("s", 13),
    ("s", 12),
    ("s", 11),
    ("s", 10),
    ("s", 9),
)

CARD_W: Final = 30
CARD_H: Final = 42
GAP: Final = 4
OVERLAP_STEP: Final = 16
MARGIN: Final = 2
ROW_GAP: Final = 6


def deck_display_name(deck_id: str) -> str:
    """The localized display name of a deck id (raw id when unlisted)."""
    return _(DECK_NAME_MESSAGES.get(deck_id, deck_id))


def back_display_name(back_id: str) -> str:
    """The localized display name of a back id (raw id when unlisted)."""
    return _(BACK_NAME_MESSAGES.get(back_id, back_id))


class DeckPickerWidget(QWidget):
    """Face and back picker with a live, HiDPI-correct preview strip."""

    choiceChanged = Signal(str, str)  # (face, back) raw preference names

    def __init__(self, config: Any, screen: str = deck_preferences.HAND_VIEWER, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._screen = screen
        graphics_path = getattr(config, "graphics_path", "gfx")
        self._inventory = Deck.scan_deck_inventory(f"{graphics_path}/cards")

        self.face_list = QListWidget()
        # Reuses the existing "Card deck" msgid (the replayer deck-type
        # selector's tooltip, same role) instead of adding a new string.
        self.face_list.setAccessibleName(_("Card deck"))
        self.face_list.setAccessibleDescription(
            _("List of complete card face sets. Use the up and down arrow keys to change the selection.")
        )
        for deck_id in Deck.available_deck_types(self._inventory):
            item = QListWidgetItem(deck_display_name(deck_id))
            item.setData(Qt.ItemDataRole.UserRole, deck_id)
            self.face_list.addItem(item)

        self.back_list = QListWidget()
        self.back_list.setAccessibleName(_("Card back"))
        self.back_list.setAccessibleDescription(
            _("List of usable card backs. Use the up and down arrow keys to change the selection.")
        )
        for back_id in self._inventory.backs:
            item = QListWidgetItem(back_display_name(back_id))
            item.setData(Qt.ItemDataRole.UserRole, back_id)
            self.back_list.addItem(item)
        if not self._inventory.backs:
            item = QListWidgetItem(_("Face-down placeholder (no usable back)"))
            item.setData(Qt.ItemDataRole.UserRole, "")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.back_list.addItem(item)

        self.preview = QLabel()
        # Reuses the existing "Current card deck preview" msgid (the
        # replayer deck preview's tooltip, same role: the preview of the
        # deck currently chosen in the selector).
        self.preview.setAccessibleName(_("Current card deck preview"))
        self.preview.setAccessibleDescription(
            _(
                "Preview of the selected deck: A, K, Q, J and the ten at real size, the card back, and an overlapping six-card hand."
            )
        )

        lists = QHBoxLayout()
        lists.addWidget(self.face_list)
        lists.addWidget(self.back_list)
        layout = QVBoxLayout(self)
        layout.addLayout(lists)
        layout.addWidget(self.preview)

        self.face_list.currentRowChanged.connect(self._selection_changed)
        self.back_list.currentRowChanged.connect(self._selection_changed)
        self.set_choice(*self._initial_choice())

    # ------------------------------------------------------------------ API

    def selected_choice(self) -> tuple[str, str]:
        """The currently selected raw (face, back) preference names."""
        return (self._item_id(self.face_list), self._item_id(self.back_list))

    def set_choice(self, face: str, back: str) -> None:
        """Select the given face and back (no-ops for names not listed)."""
        self._select_id(self.face_list, face)
        self._select_id(self.back_list, back)
        self._rebuild_preview()

    # -------------------------------------------------------------- internals

    def _initial_choice(self) -> tuple[str, str]:
        """The resolved preference, mapped to what Deck would actually load (#1183).

        A stale or broken preference is resolved through the same fallback
        chain as the loader, so the picker shows the real choice instead of
        a name that is not listed.
        """
        choice = deck_preferences.resolve_deck_choice(self._config, self._screen)
        face = Deck.resolve_deck_type(self._inventory, choice.face)
        back = Deck.resolve_card_back(self._inventory, choice.back)
        return (face, back or "")

    @staticmethod
    def _item_id(list_widget: QListWidget) -> str:
        item = list_widget.currentItem()
        if item is None:
            return ""
        value = item.data(Qt.ItemDataRole.UserRole)
        return value if isinstance(value, str) else ""

    @staticmethod
    def _row_of(list_widget: QListWidget, deck_id: str) -> int:
        for row in range(list_widget.count()):
            if list_widget.item(row).data(Qt.ItemDataRole.UserRole) == deck_id:
                return row
        return -1

    def _select_id(self, list_widget: QListWidget, deck_id: str) -> None:
        row = self._row_of(list_widget, deck_id)
        if row >= 0:
            list_widget.setCurrentRow(row)

    def _selection_changed(self, _row: int) -> None:
        self._rebuild_preview()
        face, back = self.selected_choice()
        self.choiceChanged.emit(face, back)

    def _rebuild_preview(self) -> None:
        face, back = self.selected_choice()
        self.preview.setPixmap(self._render_preview(face, back))

    def _render_preview(self, face: str, back: str) -> QPixmap:
        """The preview strip at physical resolution, painted in logical coords."""
        return render_deck_preview(self._config, face, back, self.devicePixelRatioF())


def render_deck_preview(config: Any, face: str, back: str, dpr: float = 1.0) -> QPixmap:
    """A, K, Q, J, the ten and the back at the 30x42 list size, over a six-card PLO hand.

    Shared by the picker and the Cards and table preferences (#1820), so every
    preview of a deck is drawn the same way. The canvas is DPR-tagged and
    painted in logical coordinates (#1204).
    """
    deck = Deck.Deck(
        config,
        deck_type=face or Deck.DEFAULT_DECK_TYPE,
        card_back=back or Deck.DEFAULT_CARD_BACK,
        width=CARD_W,
        height=CARD_H,
        dpr=dpr,
    )
    row1 = [deck.card(suit, rank) for suit, rank in PREVIEW_CARDS] + [deck.back()]
    row2 = [deck.card(suit, rank) for suit, rank in PLO_CARDS]

    row1_w = len(row1) * CARD_W + (len(row1) - 1) * GAP
    row2_w = CARD_W + (len(row2) - 1) * OVERLAP_STEP
    logical_w = MARGIN * 2 + max(row1_w, row2_w)
    logical_h = MARGIN * 2 + CARD_H * 2 + ROW_GAP

    canvas = QPixmap(max(1, round(logical_w * dpr)), max(1, round(logical_h * dpr)))
    canvas.setDevicePixelRatio(dpr)
    canvas.fill(QColor(Qt.GlobalColor.transparent))
    painter = QPainter(canvas)
    try:
        x = float(MARGIN)
        for pixmap in row1:
            painter.drawPixmap(QPointF(x, MARGIN), pixmap)
            x += CARD_W + GAP
        x = float(MARGIN)
        y = float(MARGIN + CARD_H + ROW_GAP)
        for pixmap in row2:
            painter.drawPixmap(QPointF(x, y), pixmap)
            x += OVERLAP_STEP
    finally:
        painter.end()
    return canvas


class DeckPickerDialog(QDialog):
    """Modal dialog wrapping :class:`DeckPickerWidget` with OK / Cancel / Reset (#1187).

    Generic on purpose: the dialog knows nothing about *where* a choice is
    persisted — the caller connects ``applied`` / ``reset_requested`` and
    decides (per-screen overrides, shared node, …). OK emits ``applied`` with
    the raw (face, back) names and accepts; Cancel rejects without emitting
    (the issue's "cancel" semantics); Reset emits ``reset_requested`` and
    stays open so the caller can re-resolve and update the picker.

    Strings: the title reuses the existing "Card deck" msgid, OK/Cancel reuse
    the existing "OK"/"Cancel" msgids; only "Reset" is new.
    """

    applied = Signal(str, str)  # (face, back) raw preference names, on OK
    reset_requested = Signal()  # on Reset

    def __init__(self, config: Any, screen: str = deck_preferences.HAND_VIEWER, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Card deck"))
        self.setModal(True)

        self.picker = DeckPickerWidget(config, screen=screen, parent=self)

        self.ok_button = QPushButton(_("OK"))
        self.ok_button.setDefault(True)
        self.cancel_button = QPushButton(_("Cancel"))
        self.reset_button = QPushButton(_("Reset"))

        buttons = QHBoxLayout()
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.picker)
        layout.addLayout(buttons)

        self.ok_button.clicked.connect(self._on_ok)
        self.cancel_button.clicked.connect(self.reject)
        self.reset_button.clicked.connect(self.reset_requested.emit)

    def _on_ok(self) -> None:
        face, back = self.picker.selected_choice()
        self.applied.emit(face, back)
        self.accept()
