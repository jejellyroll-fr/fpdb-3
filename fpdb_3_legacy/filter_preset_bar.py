"""The preset selector at the top of the filter sidebar (#951, #1089, #1090)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import filter_builtin_presets as shipped
from fpdb_3_legacy.filter_builtin_presets import (
    CATALOGUE,
    BuiltinPreset,
    display_description,
    display_name,
    is_offered,
    resolve,
)
from fpdb_3_legacy.filter_model import Scope, capabilities_from_display
from fpdb_3_legacy.filter_presets import (
    Preset,
    PresetEdit,
    PresetError,
    PresetPreview,
    PresetRepository,
    applicable,
    criterion_title,
    decode_state,
    preview_preset,
)
from fpdb_3_legacy.i18n import gettext as _

if TYPE_CHECKING:
    from fpdb_3_legacy.Filters import Filters

__all__ = ["BUILT_IN", "MINE", "PresetBar"]

#: Which of the two lists an entry belongs to, in the selector's item data.
_SOURCE_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 1
BUILT_IN: Final = "builtin"
MINE: Final = "mine"


class PresetBar(QWidget):  # pylint: disable=too-many-instance-attributes
    """Choose a preset -- one fpdb ships with, or one of your own (#1090).

    Choosing a preset sets the filters as an unapplied edit: nothing is queried
    until the report's own button runs. Whatever a preset cannot set here is
    said, never dropped silently, and it is said *before* the edit is made: the
    notice names the criteria that would change, those that already hold the
    saved value, the fields this report has no control for and the saved values
    the database no longer offers, with the whole of it behind **Show details**
    (#1089).

    The two lists are separate: **Built-in** holds the presets fpdb ships with,
    **My presets** the ones saved in this database. A built-in is never stored,
    so it cannot be updated, renamed or deleted -- **Save as a custom copy…**
    turns it into one of the user's own, and that is the only write a built-in
    can lead to. Its values are read from what this report offers when it is
    used, so an entry that this database has no value for is not offered at all
    instead of being applied as *nothing* or widened to *All* (#1090).

    Choosing a preset is not the same as resetting the filters: going back to
    **No preset** only drops the association, and every filter stays where it is.
    Neither of them loads anything (#1087).

    Saving or updating from here writes only the criteria this report shows:
    a preset that another screen saved keeps the parts of its definition this
    one has no control for (#1085).
    """

    def __init__(self, filters: Filters, repository: PresetRepository, scope: Scope) -> None:
        super().__init__()
        self.filters = filters
        self.repository = repository
        self.scope = scope
        self.setObjectName("presetBar")

        self.combo = QComboBox()
        # An explicit model, so the two group headings can be rows that are named
        # and cannot be chosen: a heading is a label in the list, not a preset.
        self._model = QStandardItemModel(0, 1, self.combo)
        self.combo.setModel(self._model)
        self._current_row = 0  # the row of the preset the selector shows, 0 for none
        self.combo.setObjectName("presetSelector")
        self.combo.setAccessibleName(_("Preset"))
        self.combo.setToolTip(_("Named sets of filters"))
        # Sized by its longest preset name it would widen the whole sidebar: it takes the room it is given and elides.
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(8)
        self.combo.activated.connect(self._chosen)

        self.menu_button = QToolButton()
        self.menu_button.setObjectName("presetActions")
        self.menu_button.setText("⋯")
        self.menu_button.setAccessibleName(_("Preset actions"))
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.actions_by_name = {}
        menu = QMenu(self.menu_button)
        for key, label, slot in (
            ("save", _("Save current filters as…"), self.save_as),
            ("copy", _("Save as a custom copy…"), self.save_copy),
            ("update", _("Update with current filters"), self.update_selected),
            ("preview", _("Preview…"), self.preview_selected),
            ("detach", _("Detach from preset"), self.detach),
            ("rename", _("Rename…"), self.rename_selected),
            ("duplicate", _("Duplicate"), self.duplicate_selected),
            ("delete", _("Delete"), self.delete_selected),
            ("help", _("Help on filters"), self.open_help),
        ):
            action = menu.addAction(label)
            action.triggered.connect(lambda _checked=False, f=slot: f())
            self.actions_by_name[key] = action
        self.menu_button.setMenu(menu)

        self.notice = QLabel()
        self.notice.setObjectName("mutedLabel")
        self.notice.setWordWrap(True)
        self.notice.hide()
        self._whole_notice = ""  # the whole of the notice, for the details toggle
        self._details_area()

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.combo, 1)
        row.addWidget(self.menu_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addWidget(self.details_button)
        layout.addWidget(self.detail)
        self.reload()

    def _details_area(self) -> None:
        """The line is the summary; this is the whole of it, folded away until asked for.

        A preset that only half applies is then readable at a glance without hiding
        anything: the summary says which fields it cannot honour, and the toggle has
        the criterion-by-criterion detail (#1089).
        """
        self.details_button = QToolButton()
        self.details_button.setObjectName("presetDetailsToggle")
        self.details_button.setCheckable(True)
        self.details_button.setAutoRaise(True)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setText(_("Show details"))
        self.details_button.setAccessibleName(_("Show what the preset would change"))
        self.details_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.details_button.toggled.connect(self._details_toggled)
        self.details_button.hide()

        self.detail = QLabel()
        self.detail.setObjectName("presetDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByKeyboard | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.detail.hide()

    # -- state ---------------------------------------------------------
    def chosen_builtin(self) -> BuiltinPreset | None:
        """The shipped preset the selector shows, or None when it shows a saved one."""
        return shipped.get(str(self.combo.currentData() or ""))

    def selected(self) -> Preset | None:
        """The chosen preset as this screen would apply it, shipped or saved.

        A built-in is not stored, so it is built here from the catalogue: its name
        is translated now (#1090), and its values are the ones this report offers
        now, so what a preview shows and what applying sets are the same thing.
        """
        key = str(self.combo.currentData() or "")
        if not key:
            return None
        builtin = shipped.get(key)
        if builtin is None:
            return self.repository.get(key)
        return self._as_preset(builtin)

    def mine(self) -> Preset | None:
        """The chosen preset when it is one of the user's own, else None.

        Updating, renaming, duplicating and deleting work on a saved preset only:
        a built-in is the catalogue's, and the way to edit one is to save a copy.
        """
        preset = self.selected()
        return None if preset is None or shipped.get(preset.id) is not None else preset

    def _as_preset(self, preset: BuiltinPreset) -> Preset:
        """A shipped preset for this report: translated name, values resolved now."""
        edit = self.filters.capture_edit()
        return Preset(preset.key, display_name(preset), self.scope, resolve(preset, edit.options))

    def reload(self, select: str | None = None) -> None:
        """Refill the list; ``select`` is a preset id to show as chosen.

        The shipped presets are listed first, then the saved ones, under two
        headings. Both lists are filtered for this report: a tournament preset is
        not offered on a cash screen, and a shipped preset whose values this
        database no longer holds is left out rather than applied as nothing
        (#1090). Nothing is written: the shipped list is not a set of presets to
        create, and reloading never adds one.
        """
        edit = self.filters.capture_edit()
        caps = capabilities_from_display("filters", self.filters.display)
        shown = set(edit.state.criteria()) | set(edit.options)
        builtins = [preset for preset in CATALOGUE if is_offered(preset, caps, edit.options, shown)]
        saved = [preset for preset in self.repository.list() if applicable(preset, caps)]

        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(_("No preset"), None)
        if builtins:
            self._add_heading(_("Built-in"))
            for builtin in builtins:
                self._add_entry(builtin.key, display_name(builtin), BUILT_IN, display_description(builtin))
        if saved:
            self._add_heading(_("My presets"))
            for saved_preset in saved:
                self._add_entry(saved_preset.id, saved_preset.name, MINE)
        index = self.combo.findData(select) if select else 0
        self.combo.setCurrentIndex(max(index, 0))
        self._current_row = self.combo.currentIndex()
        self.combo.blockSignals(False)
        self._sync_actions()

    def _add_heading(self, label: str) -> None:
        """A group heading: named in the list, and not something one can choose.

        A heading that looked like an entry of its own would be tried once, so it is
        drawn bold and cannot be chosen: it names the list the values under it belong
        to, and it is not one of them. Bold is the only difference that survives: the
        popup paints a disabled row in the palette's disabled text and ignores a colour
        given per item, and a separator row drew its gap but no rule offscreen.
        """
        self.combo.addItem(label, None)
        item = self._model.item(self.combo.count() - 1)
        if isinstance(item, QStandardItem):
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            font = item.font()
            font.setBold(True)
            item.setFont(font)

    def _add_entry(self, key: str, label: str, source: str, tooltip: str = "") -> None:
        """One preset of either list, saying which list it is in and what it is for."""
        self.combo.addItem(label, key)
        index = self.combo.count() - 1
        self.combo.setItemData(index, source, _SOURCE_ROLE)
        if tooltip:
            self.combo.setItemData(index, tooltip, Qt.ItemDataRole.ToolTipRole)

    def source_of(self, index: int) -> str | None:
        """``BUILT_IN`` or ``MINE`` for a preset row, None for a heading or no preset."""
        source = self.combo.itemData(index, _SOURCE_ROLE)
        return str(source) if source else None

    def _sync_actions(self) -> None:
        """Offer the actions that fit what is chosen: a built-in is read-only (#1090)."""
        has = self.combo.currentData() is not None
        is_builtin = self.chosen_builtin() is not None
        for key in ("preview", "detach"):
            self.actions_by_name[key].setEnabled(has)
        for key in ("update", "rename", "duplicate", "delete"):
            self.actions_by_name[key].setEnabled(has and not is_builtin)
        self.actions_by_name["copy"].setEnabled(is_builtin)

    def say(self, text: str, detail: str = "") -> None:
        """Say one line under the selector, and keep the whole of it for the details."""
        self.notice.setText(text)
        self.notice.setToolTip(detail or text)
        self.notice.setVisible(bool(text))
        self._whole_notice = detail if detail and detail != text else ""
        self.details_button.setVisible(bool(self._whole_notice))
        if not self._whole_notice:
            self.details_button.setChecked(False)
        self.detail.setText(self._whole_notice)
        self.detail.setVisible(bool(self._whole_notice) and self.details_button.isChecked())

    def _details_toggled(self, open_: bool) -> None:
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow)
        self.details_button.setText(_("Hide details") if open_ else _("Show details"))
        self.detail.setVisible(open_ and bool(self._whole_notice))

    # -- preview -------------------------------------------------------
    def preview(self) -> PresetPreview | None:
        """What the chosen preset would do to this screen, worked out and not applied."""
        preset = self.selected()
        return None if preset is None else preview_preset(preset, self.filters.capture_edit())

    def preview_selected(self) -> None:
        """Say what the chosen preset would change, without touching the sidebar (#1089)."""
        preview = self.preview()
        if preview is not None:
            self._show_preview(preview)

    def _show_preview(self, preview: PresetPreview) -> None:
        self.say(preview.summary_text(), preview.detail_text())

    # -- dialogs (overridable, so tests need no modal loop) -------------
    def ask_name(self, title: str, default: str = "") -> str | None:
        text, ok = QInputDialog.getText(self, title, _("Name:"), text=default)
        return text if ok else None

    def confirm(self, title: str, question: str) -> bool:
        answer = QMessageBox.question(self, title, question)
        return answer == QMessageBox.StandardButton.Yes

    def warn(self, message: str) -> None:
        QMessageBox.warning(self, _("Presets"), message)

    # -- actions -------------------------------------------------------
    def open_help(self) -> None:
        from fpdb_3_legacy import help_links

        help_links.open_help("filters")

    def detach(self) -> None:
        """Drop the association with a preset, and change no filter (#1089).

        This is the whole of what **No preset** means: the sidebar keeps the
        filters it shows, and resetting them stays the report's own **Reset
        filters** button. Nothing is loaded either way.
        """
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(0)
        self.combo.blockSignals(False)
        self._current_row = 0
        self._sync_actions()
        self.say(_("Preset detached. The filters are unchanged."))

    def _chosen(self, index: int) -> None:
        if index > 0 and self.source_of(index) is None:
            # A group heading names a list of presets; it is not one, and choosing it
            # changes neither the filters nor which preset the selector shows.
            self.combo.setCurrentIndex(self._current_row)
            return
        self._current_row = index
        self._sync_actions()
        preset = self.selected()
        if preset is None:
            self.detach()
            return
        # Previewed from what the screen shows now, then applied: the sidebar is set to
        # exactly the fields the preview named, and the report's button still decides
        # when anything is queried (#1087, #1089).
        preview = preview_preset(preset, self.filters.capture_edit())
        self.filters.apply_state(preview.state)
        self._show_preview(preview)

    def _run(self, action) -> None:
        try:
            action()
        except PresetError as exc:
            self.warn(str(exc))

    def _saved_notice(self, preset: Preset, edit: PresetEdit) -> None:
        """Say that the preset was written, and which of its criteria this screen left alone.

        The wording matters: the same label reports what a preset could not set
        when it was chosen (a preview, nothing stored) and what a save did store,
        so a user must be able to tell the two apart.
        """
        parts = [_("Saved '{name}'.").format(name=preset.name)]
        kept = [criterion_title(c) for c in preset.criteria if c not in edit.state.criteria()]
        if kept:
            parts.append(_("Kept as saved, not shown here: {names}").format(names=", ".join(kept)))
        self.say(" · ".join(parts))

    def save_as(self) -> None:
        current = self.selected()
        name = self.ask_name(_("Save filters as"), current.name if current else "")
        if name is None:  # cancelled: nothing is read, nothing is written
            return

        def save() -> None:
            existing = next(
                (p for p in self.repository.list(self.scope) if p.name.casefold() == name.strip().casefold()), None
            )
            if existing is not None and not self.confirm(
                _("Replace preset"),
                _("A preset named '{name}' exists. Replace it?").format(name=existing.name),
            ):
                return
            edit = self.filters.capture_edit()
            preset = self.repository.save(name, self.scope, edit, overwrite=existing is not None)
            self.reload(preset.id)
            self._saved_notice(preset, edit)

        self._run(save)

    def save_copy(self) -> None:
        """Save a shipped preset as one of the user's own (#1090).

        A built-in belongs to the catalogue and stays as it is: this writes a copy
        under a name of the user's choosing, holding the values the preset selects
        on this report now. A name already in use is refused rather than replaced,
        so a shipped preset can never cost a user the preset they named themselves.

        The copy holds the criteria this report shows and no others, for the reason
        an update does (#1085): a screen with no stakes control cannot say whether
        the user wants no stakes or all of them, and writing *none* there would make
        a preset that only loads an empty report on the screen it came from.
        """
        chosen = self.chosen_builtin()
        if chosen is None:
            return
        preset = self._as_preset(chosen)
        name = self.ask_name(_("Save preset as"), preset.name)
        if name is None:  # cancelled: nothing is read, nothing is written
            return

        def save() -> None:
            clash = next(
                (p for p in self.repository.list(self.scope) if p.name.casefold() == " ".join(name.split()).casefold()),
                None,
            )
            if clash is not None:
                self.warn(_("A preset named '{name}' already exists. Choose another name.").format(name=clash.name))
                return
            edit = self.filters.capture_edit()
            state = decode_state(preset.criteria)[0]
            shown = set(edit.state.criteria()) | set(edit.options)
            written = self.repository.save(
                name,
                self.scope,
                PresetEdit(state.without([c for c in state.criteria() if c not in shown]), edit.options),
            )
            self.reload(written.id)
            self.say(_("Saved '{name}', a copy of a built-in preset.").format(name=written.name))

        self._run(save)

    def update_selected(self) -> None:
        preset = self.mine()
        if preset is None:
            return

        def update() -> None:
            edit = self.filters.capture_edit()
            self._saved_notice(self.repository.update(preset.id, edit), edit)

        self._run(update)

    def rename_selected(self) -> None:
        preset = self.mine()
        if preset is None:
            return
        name = self.ask_name(_("Rename preset"), preset.name)
        if name is not None:
            self._run(lambda: self.reload(self.repository.rename(preset.id, name).id))

    def duplicate_selected(self) -> None:
        preset = self.mine()
        if preset is not None:
            self._run(lambda: self.reload(self.repository.duplicate(preset.id).id))

    def delete_selected(self) -> None:
        preset = self.mine()
        if preset is None or not self.confirm(
            _("Delete preset"),
            _("Delete the preset '{name}'?").format(name=preset.name),
        ):
            return

        def delete() -> None:
            self.repository.delete(preset.id)
            self.reload()
            self.say("")

        self._run(delete)
