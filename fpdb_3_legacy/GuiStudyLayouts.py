"""Desktop editor and offline library for portable Study Explorer layouts."""
# pylint: disable=invalid-name

from __future__ import annotations

import json
import weakref
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .hand_state_composition import DIMENSIONS as COMPOSITION_DIMENSIONS
from .i18n import gettext as _
from .research_studies import StudyRegistry
from .research_study_dashboard import COMPARISON_MODES
from .research_study_layouts import (
    CHART_TYPES,
    LAYOUT_SUFFIX,
    LayoutPanel,
    StudyLayout,
    StudyLayoutStore,
    decode_layout,
    encode_layout,
    validate_layout,
)
from .study_layout_gallery import installed_layouts, write_submission


def default_layout(registry: StudyRegistry, study_id: str, name: str) -> StudyLayout:
    study = registry.get(study_id)
    return StudyLayout(name, study_id, tuple(LayoutPanel(p.id, grouping=p.group_by) for p in study.panels),
                       "hero_vs_field" if study.default_comparison else "hero")


class StudyLayoutEditor(QDialog):  # pylint: disable=too-many-instance-attributes
    """Edit a copy of a layout. The catalogue is never changed."""

    def __init__(self, layout: StudyLayout, registry: StudyRegistry, parent: Any = None) -> None:  # noqa: PLR0915
        super().__init__(parent)
        self.setWindowTitle(_("Edit study layout"))
        self.registry = registry
        self.draft = layout
        self.result_layout: StudyLayout | None = None
        self._selected: str | None = None
        self.resize(540, 560)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(layout.name)
        self.name.setMaxLength(80)
        form.addRow(_("Layout name"), self.name)
        self.comparison = QComboBox()
        for mode, label in zip(COMPARISON_MODES, (_("Hero only"), _("Field only"), _("Hero vs Field")), strict=True):
            self.comparison.addItem(label, mode)
        self.comparison.setCurrentIndex(self.comparison.findData(layout.comparison))
        form.addRow(_("Population"), self.comparison)
        self.minimum = QSpinBox()
        self.minimum.setRange(-1, 1_000_000_000)
        self.minimum.setSpecialValueText(_("Panel defaults"))
        self.minimum.setValue(-1 if layout.min_sample is None else layout.min_sample)
        form.addRow(_("Minimum sample"), self.minimum)
        root.addLayout(form)
        root.addWidget(QLabel(_("Panels · check to include, move to change order")))
        self.panels = QListWidget()
        self.panels.setMinimumHeight(120)
        root.addWidget(self.panels, 1)
        moves = QHBoxLayout()
        for label, delta in ((_("Move up"), -1), (_("Move down"), 1)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, d=delta: self.move_panel(d))
            moves.addWidget(button)
        root.addLayout(moves)
        self.details = details = QFormLayout()
        self.chart = QComboBox()
        for kind, label in zip(CHART_TYPES, (_("Default visualization"), _("Table")), strict=True):
            self.chart.addItem(label, kind)
        details.addRow(_("Chart type"), self.chart)
        self.grouping = QLineEdit()
        self.grouping.setToolTip(_("For matrix panels, enter one or two query dimensions separated by commas."))
        details.addRow(_("Grouping"), self.grouping)
        self.dimension = QComboBox()
        self.dimension.addItem(_("Panel default"), None)
        for dimension in sorted(COMPOSITION_DIMENSIONS):
            self.dimension.addItem(dimension, dimension)
        details.addRow(_("Hand strength dimension"), self.dimension)
        root.addLayout(details)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(_("Save"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(_("Cancel"))
        reset = buttons.addButton(_("Reset to study defaults"), QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self.reset_defaults)
        buttons.accepted.connect(self.accept_layout)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._populate(layout)
        self.panels.currentItemChanged.connect(self._selection_changed)

    def _populate(self, layout: StudyLayout) -> None:
        self.panels.blockSignals(True)
        self.panels.clear()
        self._selected = None
        study = self.registry.get(layout.study_id)
        originals = {p.id: p for p in study.panels}
        selected = {p.id: p for p in layout.panels}
        self._values = dict(selected)
        order = [*selected, *(p.id for p in study.panels if p.id not in selected)]
        for panel_id in order:
            p = originals[panel_id]
            self._values.setdefault(panel_id, LayoutPanel(panel_id, grouping=p.group_by))
            item = QListWidgetItem(p.title)
            item.setData(Qt.ItemDataRole.UserRole, panel_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if panel_id in selected else Qt.CheckState.Unchecked)
            self.panels.addItem(item)
        self.panels.blockSignals(False)
        self.panels.setCurrentRow(0)
        self._show_panel(self.panels.currentItem())

    def _save_details(self) -> None:
        if self._selected is not None:
            old = self._values[self._selected]
            grouping = tuple(v.strip() for v in self.grouping.text().split(",") if v.strip())
            self._values[self._selected] = replace(old, chart=self.chart.currentData(), grouping=grouping,
                                                   dimension=self.dimension.currentData())

    def _show_panel(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        panel_id = item.data(Qt.ItemDataRole.UserRole)
        self._selected = panel_id
        value = self._values[panel_id]
        original = next(p for p in self.registry.get(self.draft.study_id).panels if p.id == panel_id)
        self.chart.setCurrentIndex(self.chart.findData(value.chart))
        self.grouping.setText(", ".join(value.grouping))
        self.details.setRowVisible(self.grouping, original.kind in {"position_matrix", "board_matrix"})
        self.dimension.setCurrentIndex(self.dimension.findData(value.dimension))
        self.details.setRowVisible(self.dimension, original.kind == "hand_strength")

    def _selection_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self._save_details()
        self._show_panel(current)

    def move_panel(self, delta: int) -> None:
        row = self.panels.currentRow()
        if row < 0 or not 0 <= row + delta < self.panels.count():
            return
        self.panels.blockSignals(True)
        item = self.panels.takeItem(row)
        self.panels.insertItem(row + delta, item)
        self.panels.setCurrentRow(row + delta)
        self.panels.blockSignals(False)

    def reset_defaults(self) -> None:
        layout = default_layout(self.registry, self.draft.study_id, self.name.text())
        self.draft = layout
        self.comparison.setCurrentIndex(self.comparison.findData(layout.comparison))
        self.minimum.setValue(-1)
        self._populate(layout)

    def accept_layout(self) -> None:
        self._save_details()
        panels = tuple(self._values[self.panels.item(i).data(Qt.ItemDataRole.UserRole)]
                       for i in range(self.panels.count())
                       if self.panels.item(i).checkState() == Qt.CheckState.Checked)
        layout = replace(self.draft, name=self.name.text().strip(), panels=panels,
                         comparison=self.comparison.currentData(),
                         min_sample=None if self.minimum.value() < 0 else self.minimum.value())
        try:
            validate_layout(layout, self.registry)
        except ValueError as exc:
            self.notice.setText(str(exc))
            return
        self.result_layout = layout
        self.accept()


def save_layout_dialog(layout: StudyLayout, store: StudyLayoutStore, parent: Any) -> bool:
    editor = StudyLayoutEditor(layout, store.registry, parent)
    if editor.exec() != QDialog.DialogCode.Accepted or editor.result_layout is None:
        return False
    result = editor.result_layout
    try:
        exists = result.name.casefold() in store.read()
        if exists and QMessageBox.question(parent, _("Replace layout?"), _("A layout with this name already exists. Replace it?")) != QMessageBox.StandardButton.Yes:
            return False
        store.save(result, overwrite=exists)
    except (ValueError, OSError) as exc:
        QMessageBox.warning(parent, _("Study layouts"), str(exc))
        return False
    return True


def show_layout_window(
    owner: Any, layout: StudyLayout, registry: StudyRegistry, config: Any, querylist: Any, mainwin: Any, db: Any,
    *, context_filters: dict | None = None,
) -> None:
    """Open a separate window so the original study and its filters remain intact."""
    from .GuiStudyDashboard import GuiStudyDashboard  # noqa: PLC0415
    from .research_study_layouts import open_layout  # noqa: PLC0415

    model = open_layout(layout, registry, context_filters=context_filters)
    window = QDialog(owner, Qt.WindowType.Window)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    window.setWindowTitle(layout.name)
    window.resize(1100, 760)
    body = QVBoxLayout(window)
    dashboard = GuiStudyDashboard(config, querylist, mainwin, db, model=model, layout_registry=registry,
                                  layout_charts={p.id: p.chart for p in layout.panels})
    body.addWidget(dashboard)
    # Closing a parent dialog does not deliver closeEvent to its child widget.
    window.finished.connect(dashboard.shutdown_workers)
    owner.destroyed.connect(dashboard.shutdown_workers)
    if not hasattr(owner, "_study_layout_windows"):
        owner._study_layout_windows = weakref.WeakSet()
    owner._study_layout_windows.add(window)
    window.show()


def browse_layouts(owner: Any, registry: StudyRegistry, config: Any, querylist: Any, mainwin: Any, db: Any) -> None:
    dialog = StudyLayoutLibrary(StudyLayoutStore(registry), owner)
    if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected_layout is not None:
        show_layout_window(owner, dialog.selected_layout, registry, config, querylist, mainwin, db)


class StudyLayoutLibrary(QDialog):
    """Open, duplicate, repair and transfer layouts without a network connection."""

    def __init__(self, store: StudyLayoutStore, parent: Any = None) -> None:
        super().__init__(parent)
        self.store = store
        self.selected_layout: StudyLayout | None = None
        self.setWindowTitle(_("Saved study layouts"))
        self.resize(480, 360)
        root = QVBoxLayout(self)
        self.list = QListWidget()
        root.addWidget(self.list)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)
        row = QHBoxLayout()
        for label, action in ((_("Open"), self.open_selected), (_("Edit or duplicate"), self.edit_selected),
                              (_("Rename"), self.rename_selected), (_("Reset"), self.reset_selected)):
            button = QPushButton(label)
            button.clicked.connect(action)
            row.addWidget(button)
        root.addLayout(row)
        row = QHBoxLayout()
        for label, action in ((_("Import…"), self.import_file), (_("Export…"), self.export_file),
                              (_("Prepare gallery submission…"), self.share_selected)):
            button = QPushButton(label)
            button.clicked.connect(action)
            row.addWidget(button)
        root.addLayout(row)
        self.list.itemDoubleClicked.connect(lambda _item: self.open_selected())
        self.reload()

    def reload(self) -> None:
        self.list.clear()
        try:
            entries = self.store.read()
        except (ValueError, OSError) as exc:
            self.notice.setText(str(exc))
            return
        for key, data in entries.items():
            item = QListWidgetItem(key)
            item.setData(Qt.ItemDataRole.UserRole, data)
            try:
                layout = decode_layout(data, self.store.registry)
                item.setText(layout.name)
            except ValueError as exc:
                item.setText(f"{key} — {exc}")
            self.list.addItem(item)
        for pack_id, layout in installed_layouts(registry=self.store.registry):
            item = QListWidgetItem(f"{layout.name} · {pack_id}")
            item.setData(Qt.ItemDataRole.UserRole, encode_layout(layout, self.store.registry))
            item.setData(Qt.ItemDataRole.UserRole + 1, True)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _layout(self) -> StudyLayout | None:
        item = self.list.currentItem()
        if item is None:
            return None
        try:
            return decode_layout(item.data(Qt.ItemDataRole.UserRole), self.store.registry)
        except ValueError as exc:
            self.notice.setText(str(exc))
            return None

    def open_selected(self) -> None:
        self.selected_layout = self._layout()
        if self.selected_layout is not None:
            self.accept()

    def edit_selected(self) -> None:
        layout = self._layout()
        if layout is not None:
            save_layout_dialog(replace(layout, name=f"{layout.name[:75]} copy"), self.store, self)
            self.reload()

    def rename_selected(self) -> None:
        item = self.list.currentItem()
        if item is None or item.data(Qt.ItemDataRole.UserRole + 1):
            return
        layout = self._layout()
        if layout is None:
            return
        name, accepted = QInputDialog.getText(self, _("Rename layout"), _("Layout name"), text=layout.name)
        if accepted:
            try:
                layout_id = self.store.id_for_name(layout.name)
                self.store.save(replace(layout, name=name.strip()), overwrite=True, layout_id=layout_id)
                self.reload()
            except (ValueError, OSError) as exc:
                self.notice.setText(str(exc))

    def reset_selected(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        if item.data(Qt.ItemDataRole.UserRole + 1):
            self.notice.setText(_("Gallery layouts are read-only. Duplicate this layout to edit it."))
            return
        try:
            raw = json.loads(item.data(Qt.ItemDataRole.UserRole))
            layout = default_layout(self.store.registry, raw["study_id"], raw["name"])
            if QMessageBox.question(self, _("Reset layout?"), _("Replace this layout with the study defaults?")) == QMessageBox.StandardButton.Yes:
                self.store.save(layout, overwrite=True)
                self.reload()
        except (ValueError, KeyError, TypeError, OSError) as exc:
            self.notice.setText(str(exc))

    def import_file(self) -> None:
        filename, _filter = QFileDialog.getOpenFileName(self, _("Import study layout"), "", f"*{LAYOUT_SUFFIX}")
        if not filename:
            return
        try:
            with Path(filename).open("rb") as stream:
                data = stream.read(65537)
            layout = decode_layout(data.decode("utf-8"), self.store.registry)
            self.store.save(layout)
            self.reload()
        except (ValueError, OSError) as exc:
            self.notice.setText(str(exc))

    def export_file(self) -> None:
        layout = self._layout()
        if layout is None:
            return
        filename, _filter = QFileDialog.getSaveFileName(self, _("Export study layout"), layout.name + LAYOUT_SUFFIX,
                                                       f"*{LAYOUT_SUFFIX}")
        if filename:
            try:
                Path(filename).write_text(encode_layout(layout, self.store.registry), encoding="utf-8")
            except (ValueError, OSError) as exc:
                self.notice.setText(str(exc))

    def share_selected(self) -> None:
        layout = self._layout()
        if layout is None:
            return
        values = []
        for label, default in ((_("Package ID"), "author.study"), (_("Version"), "1.0.0"),
                               (_("Author"), ""), (_("License"), "AGPL-3.0-or-later")):
            value, ok = QInputDialog.getText(self, _("Prepare gallery submission…"), label, text=default)
            if not ok:
                return
            values.append(value.strip())
        folder = QFileDialog.getExistingDirectory(self, _("Choose submission folder"))
        if not folder:
            return
        try:
            target = write_submission(Path(folder), layout, pack_id=values[0], version=values[1],
                                      author=values[2], license_name=values[3], registry=self.store.registry)
            self.notice.setText(str(target))
        except (ValueError, OSError) as exc:
            self.notice.setText(str(exc))
