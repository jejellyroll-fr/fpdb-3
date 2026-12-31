"""Configure → Cards and table: one place for the card decks and the table skin (#1820).

One dialog, opened on the common deck from the Configure menu and on the
Replayer's section from the Replayer's single shortcut. It edits one
:class:`~fpdb_3_legacy.appearance_settings.AppearanceDraft` across all its
sections:

* **Common deck**: the faces and back the screens that follow it use, and for
  every screen the effective faces and back with where each comes from;
* **Replayer**: its table skin (the felt, independent of the cards) and its deck;
* **Cash hands** and **Tournament hands**: the decks of the two hand lists and
  their previews;
* **HUD**: its deck, and when a change reaches the tables.

Each screen and aspect is explicitly in one of three modes: following the common
deck, its current behaviour (what it did before, kept on upgrade), or a custom
choice. Opening writes nothing; Reset changes only the section on screen, in the
draft; Cancel, Escape, closing and an Apply with nothing changed write nothing.
Apply writes what changed in one save, says so when it fails (the draft stays
open), and tells the open views to redraw once.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import Deck, appearance_bus
from fpdb_3_legacy import appearance_settings as settings
from fpdb_3_legacy import deck_preferences as prefs
from fpdb_3_legacy import replay_skin_preferences as skin_preferences
from fpdb_3_legacy.deck_picker import DeckPickerWidget, back_display_name, deck_display_name, render_deck_preview
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.replay_skin_picker import PreviewPainter, ReplaySkinPicker

#: The sections, in the order of the navigation list.
COMMON = "common"
SECTIONS = (COMMON, prefs.REPLAYER, prefs.HAND_VIEWER, prefs.TOUR_HAND_VIEWER, prefs.HUD)

#: The navigation list's width: the content keeps the rest, down to a 640 px window.
NAV_WIDTH = 150


def screen_name(screen: str) -> str:
    """What a screen (or the Replayer's table) is called in front of a user."""
    return {
        prefs.HUD: _("HUD"),
        prefs.REPLAYER: _("Replayer"),
        prefs.HAND_VIEWER: _("Cash hands"),
        prefs.TOUR_HAND_VIEWER: _("Tournament hands"),
        settings.TABLE: _("Replayer table"),
    }.get(screen, screen)


def section_name(section: str) -> str:
    return _("Common deck") if section == COMMON else screen_name(section)


def source_name(screen: str, aspect: str, source: str) -> str:
    """Where an effective aspect comes from, in words."""
    if source == prefs.SOURCE_OVERRIDE:
        return _("custom")
    if source == prefs.SOURCE_SHARED:
        return _("common deck")
    if prefs.current_reads_shared(screen, aspect):
        return _("current behaviour, common deck")
    return _("current behaviour, built-in default")


def skin_credit(folder: Path | None) -> str:
    """The artist of a shipped skin, from the ``**Drawn by …**`` line of its README."""
    if folder is None:
        return ""
    readme = folder / "README.md"
    try:
        text = readme.read_text(encoding="utf-8")
    except OSError:
        return ""
    # A local folder's README is anyone's text: one short line, shown as plain text.
    match = re.search(r"\*\*Drawn by ([^*<>\n]{1,80}?)\.?\*\*", text)
    return _("Artwork by {artist}").format(artist=match.group(1).strip()) if match else ""


def hud_timing() -> str:
    """When a HUD change shows: the HUD builds its deck once, when it starts."""
    return _(
        "The HUD uses the new cards the next time it starts. Until then, its open tables keep "
        "their cards; nothing is restarted for you."
    )


def choice_data(mode: str, name: str | None = None) -> str:
    """The value a deck combo item holds: the mode, and the name for a custom choice.

    A string, because Qt compares item data by value only for its own types:
    ``findData`` with a Python tuple matches by identity.
    """
    return f"{prefs.MODE_CUSTOM}:{name}" if mode == prefs.MODE_CUSTOM and name else mode


def parse_choice_data(data: str) -> tuple[str, str | None]:
    mode, _sep, name = data.partition(":")
    return mode, (name or None)


class _Inventory:
    """The validated card artwork, scanned once for the whole dialog (#1183)."""

    def __init__(self, graphics_path: str | None) -> None:
        self.scan = Deck.scan_deck_inventory(os.path.join(graphics_path or "gfx", "cards"))
        self.faces = Deck.available_deck_types(self.scan)
        self.backs = list(self.scan.backs)

    def face(self, name: str) -> str:
        """The face set Deck would load for ``name``."""
        return Deck.resolve_deck_type(self.scan, name)

    def back(self, name: str) -> str:
        return Deck.resolve_card_back(self.scan, name) or ""

    def resolved(self, aspect: str, name: str) -> str:
        return self.face(name) if aspect == prefs.FACE else self.back(name)

    def label(self, aspect: str, name: str) -> str:
        """The display name of what Deck would load for ``name``."""
        if aspect == prefs.FACE:
            return deck_display_name(self.face(name))
        back = self.back(name)
        return back_display_name(back) if back else _("Face-down placeholder (no usable back)")

    def names(self, aspect: str) -> list[str]:
        return self.faces if aspect == prefs.FACE else self.backs


def _heading(text: str) -> QLabel:
    label = QLabel(text)
    font = label.font()
    font.setBold(True)
    font.setPointSizeF(font.pointSizeF() * 1.25)
    label.setFont(font)
    label.setWordWrap(True)
    return label


def _subheading(text: str) -> QLabel:
    label = QLabel(text)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    label.setWordWrap(True)
    return label


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setObjectName("cardsTableNote")
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return label


class ScreenDeckEditor(QWidget):  # pylint: disable=too-many-instance-attributes  # controls for both aspects
    """One screen's faces and back: common deck, current behaviour or a custom choice."""

    edited = Signal(str, str, str, object)  # screen, aspect, mode, custom name or None
    follow_common = Signal(str)  # screen

    def __init__(self, config: Any, inventory: _Inventory, screen: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._inventory = inventory
        self.screen = screen
        self._loading = False

        self.combos: dict[str, QComboBox] = {}
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        for row, (aspect, text, accessible) in enumerate(
            (
                (prefs.FACE, _("Card faces"), _("Card faces of {screen}")),
                (prefs.BACK, _("Card back"), _("Card back of {screen}")),
            )
        ):
            label = QLabel(text)
            combo = QComboBox()
            combo.setObjectName(f"cardsTable_{screen}_{aspect}")
            combo.setAccessibleName(accessible.format(screen=screen_name(screen)))
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(14)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            label.setBuddy(combo)
            combo.currentIndexChanged.connect(lambda _index, a=aspect: self._combo_changed(a))
            grid.addWidget(label, row, 0)
            grid.addWidget(combo, row, 1)
            self.combos[aspect] = combo

        self.common_button = QPushButton(_("Use the common deck"))
        self.common_button.setToolTip(_("Follow the common deck for both the faces and the back"))
        self.common_button.clicked.connect(lambda: self.follow_common.emit(self.screen))
        self.source_label = _note("")
        self.preview = QLabel()
        self.preview.setAccessibleName(_("Current card deck preview"))
        self.preview.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        common_row = QHBoxLayout()
        common_row.addWidget(self.common_button)
        common_row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(grid)
        layout.addLayout(common_row)
        layout.addWidget(self.source_label)
        layout.addWidget(self.preview)

    def load(self, draft: settings.AppearanceDraft) -> None:
        """Show ``draft`` for this screen without reporting it as an edit."""
        self._loading = True
        try:
            for aspect, combo in self.combos.items():
                self._fill(combo, draft, aspect)
        finally:
            self._loading = False
        face = draft.effective(self.screen, prefs.FACE)
        back = draft.effective(self.screen, prefs.BACK)
        face_source = source_name(self.screen, prefs.FACE, face.source)
        back_source = source_name(self.screen, prefs.BACK, back.source)
        self.source_label.setText(
            _("Faces and back: {source}.").format(source=face_source)
            if face_source == back_source
            else _("Faces: {face_source}. Back: {back_source}.").format(
                face_source=face_source, back_source=back_source
            )
        )
        self.common_button.setEnabled(
            any(draft.mode(self.screen, aspect) != prefs.MODE_COMMON for aspect in (prefs.FACE, prefs.BACK))
        )
        self.preview.setPixmap(
            render_deck_preview(
                self._config,
                self._inventory.face(face.value),
                self._inventory.back(back.value),
                self.devicePixelRatioF(),
            )
        )

    def _fill(self, combo: QComboBox, draft: settings.AppearanceDraft, aspect: str) -> None:
        combo.clear()
        inventory = self._inventory
        common = draft.shared(aspect) or (prefs.DEFAULT_FACE if aspect == prefs.FACE else prefs.DEFAULT_BACK)
        current = settings.with_mode(draft, self.screen, aspect, prefs.MODE_CURRENT).effective(self.screen, aspect)
        combo.addItem(
            _("Common deck · {name}").format(name=inventory.label(aspect, common)), choice_data(prefs.MODE_COMMON)
        )
        combo.addItem(
            _("Current behaviour · {name}").format(name=inventory.label(aspect, current.value)),
            choice_data(prefs.MODE_CURRENT),
        )
        combo.setItemData(
            1,
            _("What this screen used before the common deck existed. Kept until you choose otherwise."),
            Qt.ItemDataRole.ToolTipRole,
        )
        combo.insertSeparator(combo.count())
        names = list(inventory.names(aspect))
        custom = draft.custom(self.screen, aspect)
        if custom and custom not in names:
            names.append(custom)  # a stale custom choice stays listed, as stored, until changed
        for name in names:
            label = deck_display_name(name) if aspect == prefs.FACE else back_display_name(name)
            if name not in inventory.names(aspect):
                label = _("{name} (missing, {fallback} is shown)").format(
                    name=label, fallback=inventory.label(aspect, name)
                )
            combo.addItem(label, choice_data(prefs.MODE_CUSTOM, name))
        mode = draft.mode(self.screen, aspect)
        index = combo.findData(choice_data(mode, custom))
        if index >= 0:
            combo.setCurrentIndex(index)

    def _combo_changed(self, aspect: str) -> None:
        if self._loading:
            return
        data = self.combos[aspect].currentData()
        if isinstance(data, str):
            mode, name = parse_choice_data(data)
            self.edited.emit(self.screen, aspect, mode, name)


class CardsTableDialog(QDialog):  # pylint: disable=too-many-instance-attributes  # one widget per section
    """Configure → Cards and table. See the module docstring."""

    #: Emitted after a successful Apply, with what was written.
    applied = Signal(object)  # AppearanceChange

    def __init__(
        self,
        config: Any,
        *,
        section: str = COMMON,
        paint_preview: PreviewPainter | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Cards and table"))
        self.setModal(True)
        self.setObjectName("cardsTableDialog")
        self._config = config
        self._saved = settings.read_draft(config)
        self._draft = self._saved
        self._loading = False
        # "Keep the HUD's cards" is the user's intent, kept apart from the draft: it is
        # reapplied after every common-deck edit, and only what it pinned is ever undone.
        self._keep_hud = False
        self._hud_pins: dict[str, tuple[str, str | None]] = {}
        self.change: settings.AppearanceChange | None = None
        self._inventory = _Inventory(getattr(config, "graphics_path", None))
        self._paint_preview: PreviewPainter = paint_preview or (lambda _skin: None)

        self._build_sections()
        self._build_buttons()
        self._refresh()
        self.select_section(section)
        self.resize(900, 660)

    # -- building ----------------------------------------------------------------------------------------------------

    def _build_sections(self) -> None:
        self.nav = QListWidget()
        self.nav.setObjectName("cardsTableSections")
        self.nav.setAccessibleName(_("Sections"))
        self.nav.setFixedWidth(NAV_WIDTH)
        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {}
        self.editors: dict[str, ScreenDeckEditor] = {}
        for name in SECTIONS:
            item = QListWidgetItem(section_name(name))
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.nav.addItem(item)
            page = self._build_page(name)
            scroll = QScrollArea()
            scroll.setObjectName(f"cardsTableScroll_{name}")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
            self.pages[name] = page
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)

    def _build_buttons(self) -> None:
        self.reset_button = QPushButton(_("Reset"))
        self.reset_button.setToolTip(
            _(
                "Return this section to its defaults: the current behaviour for a screen, the built-in table, "
                "the saved common deck. Nothing is saved until you apply."
            )
        )
        self.status_label = QLabel()
        self.status_label.setObjectName("cardsTableStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.cancel_button = QPushButton(_("Cancel"))
        self.apply_button = QPushButton(_("Apply"))
        self.apply_button.setDefault(True)
        self.apply_button.setAutoDefault(True)

        body = QHBoxLayout()
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.reset_button)
        buttons.addWidget(self.status_label, 1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.apply_button)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(self.hud_effect_label)
        layout.addLayout(buttons)

        self.reset_button.clicked.connect(self._reset_section)
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button.clicked.connect(self._apply)

    def _build_page(self, name: str) -> QWidget:
        page = QWidget()
        page.setObjectName(f"cardsTablePage_{name}")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.addWidget(_heading(section_name(name)))
        if name == COMMON:
            self._build_common(layout)
        else:
            if name == prefs.REPLAYER:
                self._build_table(layout)
                layout.addWidget(_subheading(_("Card deck")))
            else:
                layout.addWidget(_note(self._screen_intro(name)))
            editor = ScreenDeckEditor(self._config, self._inventory, name, page)
            editor.edited.connect(self._screen_edited)
            editor.follow_common.connect(self._follow_common)
            self.editors[name] = editor
            layout.addWidget(editor)
            if name == prefs.HUD:
                layout.addWidget(_note(_("Mucked cards follow the HUD's deck.")))
                layout.addWidget(_note(hud_timing()))
        layout.addStretch(1)
        return page

    @staticmethod
    def _screen_intro(name: str) -> str:
        if name == prefs.HUD:
            return _("The cards the HUD shows at the tables.")
        return _("The cards of the hand list and of its preview. The preview's table uses the Replayer's felt.")

    def _build_common(self, layout: QVBoxLayout) -> None:
        layout.addWidget(_note(_("Choose the faces and the back used by the screens that follow the common deck.")))
        self.common_picker = DeckPickerWidget(self._config, screen=prefs.HAND_VIEWER)
        self.common_picker.setObjectName("cardsTableCommonPicker")
        self.common_picker.choiceChanged.connect(self._common_changed)
        self._common_shown = ("", "")
        layout.addWidget(self.common_picker)
        layout.addWidget(_subheading(_("Use by screen")))
        self.usage_grid = QGridLayout()
        self.usage_grid.setColumnStretch(1, 1)
        self.usage_labels: dict[str, QLabel] = {}
        for row, screen in enumerate((prefs.REPLAYER, prefs.HAND_VIEWER, prefs.TOUR_HAND_VIEWER, prefs.HUD)):
            name = QLabel(screen_name(screen))
            value = QLabel()
            value.setWordWrap(True)
            value.setObjectName(f"cardsTableUsage_{screen}")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByKeyboard)
            self.usage_grid.addWidget(name, row, 0, Qt.AlignmentFlag.AlignTop)
            self.usage_grid.addWidget(value, row, 1)
            self.usage_labels[screen] = value
        self.usage_grid.addWidget(QLabel(_("Mucked cards")), 4, 0, Qt.AlignmentFlag.AlignTop)
        self.usage_grid.addWidget(QLabel(_("Follow the HUD")), 4, 1)
        layout.addLayout(self.usage_grid)
        self.keep_hud_box = QCheckBox(_("Keep the HUD's cards as they are"))
        self.keep_hud_box.setToolTip(_("Save the HUD's current faces and back as its own choice"))
        self.keep_hud_box.toggled.connect(self._keep_hud_toggled)
        layout.addWidget(self.keep_hud_box)
        layout.addWidget(_note(_("Custom choices are kept. PNG and GIF exports keep their own appearance options.")))
        self.hud_effect_label = _note("")
        self.hud_effect_label.setObjectName("cardsTableHudEffect")

    def _build_table(self, layout: QVBoxLayout) -> None:
        layout.addWidget(_note(_("Change the felt and the cards independently. The hand stays on the same action.")))
        layout.addWidget(_subheading(_("Table skin")))
        overridden = skin_preferences.resolve_skin(self._config).source == skin_preferences.FROM_ENVIRONMENT
        self.skin_picker = ReplaySkinPicker(
            getattr(self._config, "graphics_path", None),
            self._saved.skin,
            self._paint_preview,
            overridden=overridden,
        )
        self.skin_picker.setObjectName("cardsTableSkinPicker")
        self.skin_credit = _note("")
        self.skin_credit.setObjectName("cardsTableSkinCredit")
        self.skin_picker.choiceChanged.connect(self._skin_changed)
        layout.addWidget(self.skin_picker)
        layout.addWidget(self.skin_credit)
        layout.addWidget(
            _note(_("The skin is also shown in the hand list previews. Their cards stay each list's own."))
        )
        self._show_credit(self._saved.skin)

    # -- the draft ---------------------------------------------------------------------------------------------------

    @property
    def draft(self) -> settings.AppearanceDraft:
        return self._draft

    @property
    def saved(self) -> settings.AppearanceDraft:
        return self._saved

    def _set_draft(self, draft: settings.AppearanceDraft) -> None:
        self._draft = draft
        self._refresh()

    def _screen_edited(self, screen: str, aspect: str, mode: str, custom: object) -> None:
        name = custom if isinstance(custom, str) else None
        if screen == prefs.HUD:
            self._hand_hud_back()
        self._set_draft(settings.with_mode(self._draft, screen, aspect, mode, name))

    def _follow_common(self, screen: str) -> None:
        if screen == prefs.HUD:
            self._hand_hud_back()
        draft = self._draft
        for aspect in (prefs.FACE, prefs.BACK):
            draft = settings.with_mode(draft, screen, aspect, prefs.MODE_COMMON)
        self._set_draft(draft)

    def _common_changed(self, face: str, back: str) -> None:
        if self._loading:
            return
        shown_face, shown_back = self._common_shown
        draft = self._unpin_hud(self._draft)
        draft = settings.with_common(
            draft,
            face=face if face and face != shown_face else None,
            back=back if back and back != shown_back else None,
        )
        self._set_draft(self._pin_hud(draft) if self._keep_hud else draft)

    def _skin_changed(self, value: object) -> None:
        self._show_credit(value if isinstance(value, str) else None)
        if self._loading:
            return
        self._set_draft(settings.with_skin(self._draft, value if isinstance(value, str) else None))

    def _show_credit(self, value: str | None) -> None:
        folder = skin_preferences.skin_folder(value, getattr(self._config, "graphics_path", None))
        credit = skin_credit(folder)
        self.skin_credit.setText(credit)
        self.skin_credit.setVisible(bool(credit))

    def _keep_hud_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        self._keep_hud = checked
        draft = self._unpin_hud(self._draft)
        self._set_draft(self._pin_hud(draft) if checked else draft)

    def _pin_hud(self, draft: settings.AppearanceDraft) -> settings.AppearanceDraft:
        """The draft with the HUD showing its saved cards, remembering what each pinned aspect was."""
        pinned = settings.keep_screen(draft, self._saved, prefs.HUD)
        self._hud_pins = {
            aspect: (draft.mode(prefs.HUD, aspect), draft.custom(prefs.HUD, aspect))
            for aspect in (prefs.FACE, prefs.BACK)
            if (pinned.mode(prefs.HUD, aspect), pinned.custom(prefs.HUD, aspect))
            != (draft.mode(prefs.HUD, aspect), draft.custom(prefs.HUD, aspect))
        }
        return pinned

    def _unpin_hud(self, draft: settings.AppearanceDraft) -> settings.AppearanceDraft:
        """Undo :meth:`_pin_hud` only: each pinned aspect goes back to what it was before."""
        for aspect, (mode, custom) in self._hud_pins.items():
            draft = settings.with_mode(draft, prefs.HUD, aspect, mode, custom)
        self._hud_pins = {}
        return draft

    def _hand_hud_back(self) -> None:
        """An edit in the HUD section is the user's own choice: the keep-HUD pins stop there."""
        self._keep_hud = False
        self._hud_pins = {}

    def _reset_section(self) -> None:
        """Undo this section's edits in the draft. Nothing is written."""
        section = self.current_section()
        if section == COMMON:
            draft = self._unpin_hud(self._draft)
            self._keep_hud = False
            draft = settings.reset_common(draft, self._saved)
        else:
            if section == prefs.HUD:
                self._hand_hud_back()
            draft = settings.reset_screen(self._draft, section)
        self._set_draft(draft)

    # -- showing it --------------------------------------------------------------------------------------------------

    def _refresh(self) -> None:
        draft = self._draft
        self._loading = True
        try:
            face = self._inventory.face(draft.shared_face or prefs.DEFAULT_FACE)
            back = self._inventory.back(draft.shared_back or prefs.DEFAULT_BACK)
            self._common_shown = (face, back)
            self.common_picker.set_choice(face, back)
            if hasattr(self, "skin_picker") and self.skin_picker.choice() != draft.skin:
                self.skin_picker.select(draft.skin)
            for editor in self.editors.values():
                editor.load(draft)
            hud_would_change = (
                any(
                    draft.effective(prefs.HUD, aspect).value != self._saved.effective(prefs.HUD, aspect).value
                    for aspect in (prefs.FACE, prefs.BACK)
                )
                or draft.mode(prefs.HUD, prefs.FACE) != self._saved.mode(prefs.HUD, prefs.FACE)
                or draft.mode(prefs.HUD, prefs.BACK) != self._saved.mode(prefs.HUD, prefs.BACK)
            )
            common_changed = (draft.shared_face, draft.shared_back) != (
                self._saved.shared_face,
                self._saved.shared_back,
            )
            self.keep_hud_box.setVisible(common_changed and (hud_would_change or self._keep_hud))
            self.keep_hud_box.setChecked(self._keep_hud)
        finally:
            self._loading = False
        for screen, label in self.usage_labels.items():
            label.setText(self._usage_text(screen))
        affected = settings.affected_screens(self._saved, draft)
        if affected:
            self.status_label.setText(
                _("Apply changes: {screens}").format(screens=", ".join(screen_name(name) for name in affected))
            )
        elif any(settings.changed_fields(self._saved, draft)):
            self.status_label.setText(_("Apply saves the new setup; no screen changes what it shows."))
        else:
            self.status_label.setText(_("No changes"))
        hud_affected = prefs.HUD in affected
        self.hud_effect_label.setText(hud_timing() if hud_affected else "")
        self.hud_effect_label.setVisible(hud_affected)

    def _usage_text(self, screen: str) -> str:
        face = self._draft.effective(screen, prefs.FACE)
        back = self._draft.effective(screen, prefs.BACK)
        face_source = source_name(screen, prefs.FACE, face.source)
        back_source = source_name(screen, prefs.BACK, back.source)
        names = {
            "face": self._inventory.label(prefs.FACE, face.value),
            "back": self._inventory.label(prefs.BACK, back.value),
        }
        if face_source == back_source:
            return _("{face} · {back} ({source})").format(source=face_source, **names)
        return _("{face} · {back} ({face_source}; {back_source})").format(
            face_source=face_source, back_source=back_source, **names
        )

    # -- navigation --------------------------------------------------------------------------------------------------

    def current_section(self) -> str:
        item = self.nav.currentItem()
        value = item.data(Qt.ItemDataRole.UserRole) if item is not None else COMMON
        return value if isinstance(value, str) else COMMON

    def select_section(self, section: str) -> None:
        row = SECTIONS.index(section) if section in SECTIONS else 0
        self.nav.setCurrentRow(row)
        self.stack.setCurrentIndex(row)

    # -- applying ----------------------------------------------------------------------------------------------------

    def _apply(self) -> None:
        """Write what changed in one save, tell the open views, and close; keep the draft on failure."""
        try:
            change = settings.save_draft(self._config, self._saved, self._draft)
        except settings.AppearanceSaveError as exc:
            QMessageBox.warning(
                self,
                _("Cards and table"),
                _("The changes were not saved:\n{error}\n\nThey are still here; you can try again.").format(error=exc),
            )
            return
        self.change = change
        if change is not None:
            appearance_bus.publish(change)
            self.applied.emit(change)
        self.accept()


def open_cards_table(
    config: Any,
    parent: QWidget | None = None,
    *,
    section: str = COMMON,
    paint_preview: PreviewPainter | None = None,
    factory: Callable[..., CardsTableDialog] | None = None,
) -> settings.AppearanceChange | None:
    """Show the preferences modally; the change written, or None when nothing was."""
    dialog = (factory or CardsTableDialog)(config, section=section, paint_preview=paint_preview, parent=parent)
    try:
        dialog.exec()
        return dialog.change
    finally:
        dialog.deleteLater()
