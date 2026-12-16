"""The preset selector at the top of the filter sidebar (#951)."""

from __future__ import annotations

from typing import TYPE_CHECKING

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

from fpdb_3_legacy.filter_model import Scope, capabilities_from_display
from fpdb_3_legacy.filter_presets import (
    Preset,
    PresetEdit,
    PresetError,
    PresetRepository,
    applicable,
    criterion_title,
    decode_state,
)
from fpdb_3_legacy.i18n import gettext as _

if TYPE_CHECKING:
    from fpdb_3_legacy.Filters import Filters

__all__ = ["PresetBar"]


class PresetBar(QWidget):
    """Choose, save, update, rename, duplicate or delete a named set of filters.

    Choosing a preset sets the filters as an unapplied edit: nothing is queried
    until the report's own button runs. Whatever a preset cannot set here is
    said, never dropped silently.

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
        self.combo.setAccessibleName(_("Preset"))
        self.combo.setToolTip(_("Named sets of filters"))
        # Sized by its longest preset name it would widen the whole sidebar: it takes the room it is given and elides.
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(8)
        self.combo.activated.connect(self._chosen)

        self.menu_button = QToolButton()
        self.menu_button.setText("⋯")
        self.menu_button.setAccessibleName(_("Preset actions"))
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.actions_by_name = {}
        menu = QMenu(self.menu_button)
        for key, label, slot in (
            ("save", _("Save current filters as…"), self.save_as),
            ("update", _("Update with current filters"), self.update_selected),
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

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.combo, 1)
        row.addWidget(self.menu_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        self.reload()

    # -- state ---------------------------------------------------------
    def selected(self) -> Preset | None:
        preset_id = self.combo.currentData()
        return self.repository.get(preset_id) if preset_id else None

    def reload(self, select: str | None = None) -> None:
        """Refill the list; ``select`` is a preset id to show as chosen."""
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(_("No preset"), None)
        caps = capabilities_from_display("filters", self.filters.display)
        for preset in self.repository.list():
            if applicable(preset, caps):
                self.combo.addItem(preset.name, preset.id)
        index = self.combo.findData(select) if select else 0
        self.combo.setCurrentIndex(max(index, 0))
        self.combo.blockSignals(False)
        self._sync_actions()

    def _sync_actions(self) -> None:
        has = self.combo.currentData() is not None
        for key in ("update", "rename", "duplicate", "delete"):
            self.actions_by_name[key].setEnabled(has)

    def say(self, text: str, detail: str = "") -> None:
        self.notice.setText(text)
        self.notice.setToolTip(detail or text)
        self.notice.setVisible(bool(text))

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

    def _chosen(self, _index: int) -> None:
        self._sync_actions()
        preset = self.selected()
        if preset is None:
            self.say("")
            return
        state, unreadable = decode_state(preset.criteria)
        outcome = self.filters.apply_state(state)
        parts: list[str] = []
        details: list[str] = []
        if outcome.unsupported:
            parts.append(_("Not available in this report: {names}").format(names=", ".join(outcome.unsupported)))
        if outcome.unavailable:
            lost = sum(len(v) for v in outcome.unavailable.values())
            parts.append(_("{n} saved values are no longer offered").format(n=lost))
            details += [f"{k}: {', '.join(v)}" for k, v in outcome.unavailable.items()]
        if unreadable:
            parts.append(_("{n} saved criteria could not be read").format(n=len(unreadable)))
            details += unreadable
        self.say(" · ".join(parts), "\n".join([*parts, *details]))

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

    def update_selected(self) -> None:
        preset = self.selected()
        if preset is None:
            return

        def update() -> None:
            edit = self.filters.capture_edit()
            self._saved_notice(self.repository.update(preset.id, edit), edit)

        self._run(update)

    def rename_selected(self) -> None:
        preset = self.selected()
        if preset is None:
            return
        name = self.ask_name(_("Rename preset"), preset.name)
        if name is not None:
            self._run(lambda: self.reload(self.repository.rename(preset.id, name).id))

    def duplicate_selected(self) -> None:
        preset = self.selected()
        if preset is not None:
            self._run(lambda: self.reload(self.repository.duplicate(preset.id).id))

    def delete_selected(self) -> None:
        preset = self.selected()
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
