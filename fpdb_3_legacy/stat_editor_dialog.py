"""Guided editor for declarative HUD statistics."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import analytics_definitions as definitions
from . import analytics_query as analytics
from . import stat_editor, stat_packs
from .i18n import gettext as _
from .research_decision_explanations import OPENER_FOLD_TO_THREE_BET, OPENER_FOUR_BET
from .research_worker_db import worker_database


def readable_combo(combo: QComboBox) -> None:
    """Keep inactive combo text legible with Qt Material's application palette."""
    app = QApplication.instance()
    match = re.search(r"\*\s*\{\s*color:\s*(#[0-9a-fA-F]{6})", app.styleSheet()) if app else None
    if match:
        combo.setStyleSheet("QComboBox { color: " + match.group(1) + "; }")


def scroll_page(widget: QWidget) -> QScrollArea:
    """Allow each section to remain reachable in a short window."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setMinimumSize(0, 0)
    return area


class FilterEditor(QWidget):
    """Edit a conjunction of registered filters using JSON scalar values."""

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([_("Filter"), _("Value (JSON)")])
        self.table.horizontalHeader().setStretchLastSection(True)
        longest = max(analytics.FILTERS, key=self.table.fontMetrics().horizontalAdvance)
        self.table.setColumnWidth(0, max(160, min(280, self.table.fontMetrics().horizontalAdvance(longest) + 40)))
        self.table.itemChanged.connect(lambda _item: self.changed.emit())
        add = QPushButton(_("Add filter"))
        remove = QPushButton(_("Remove selected filter"))
        # Discard clicked's boolean so it cannot become the filter key.
        add.clicked.connect(lambda: self.add_row())  # pylint: disable=unnecessary-lambda
        remove.clicked.connect(self.remove_row)
        buttons = QHBoxLayout()
        buttons.addWidget(add)
        buttons.addWidget(remove)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.table, 1)
        hint = QLabel(_('Examples of values: "preflop", true, 3, ["flop", "turn"].'))
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def add_row(self, key: str = "", value: Any = "") -> None:
        if key and key not in analytics.FILTERS:
            raise ValueError(_("Unavailable filter: %s") % key)
        row = self.table.rowCount()
        self.table.insertRow(row)
        selector = QComboBox()
        readable_combo(selector)
        selector.addItems(sorted(analytics.FILTERS))
        if key:
            selector.setCurrentText(key)
        selector.currentTextChanged.connect(lambda _text: self.changed.emit())
        self.table.setCellWidget(row, 0, selector)
        self.table.setItem(row, 1, QTableWidgetItem(json.dumps(value, ensure_ascii=False)))
        self.table.setCurrentCell(row, 1)
        self.changed.emit()

    def remove_row(self) -> None:
        if self.table.currentRow() >= 0:
            self.table.removeRow(self.table.currentRow())
            self.changed.emit()

    def set_filters(self, filters: dict[str, Any]) -> None:
        # A non-editable combo silently keeps its first item for an unknown
        # key. Validate the entire input before changing the current rows.
        for key in filters:
            if key not in analytics.FILTERS:
                raise ValueError(_("Unavailable filter: %s") % key)
        self.table.setRowCount(0)
        for key, value in filters.items():
            self.add_row(key, value)

    def filters(self) -> dict[str, Any]:
        result = {}
        for row in range(self.table.rowCount()):
            selector = self.table.cellWidget(row, 0)
            key = selector.currentText()
            if key in result:
                raise ValueError(_("Duplicate filter: %s") % key)
            item = self.table.item(row, 1)
            try:
                result[key] = json.loads(item.text() if item else "")
            except json.JSONDecodeError as exc:
                raise ValueError(_("Invalid JSON value for %s") % key) from exc
        return result


class PreviewSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class PreviewWorker(QRunnable):
    def __init__(self, db: Any, definition: definitions.StatDefinition, scope: dict[str, Any] | None,
                 legal_metric: str | None = None) -> None:
        super().__init__()
        self.db = db
        self.definition = definition
        self.scope = scope
        self.legal_metric = legal_metric
        self.cancelled = threading.Event()
        self.signals = PreviewSignals()

    def run(self) -> None:
        try:
            with worker_database(self.db) as db:
                result = (stat_editor.legal_preview(db, self.definition, self.legal_metric, self.cancelled.is_set) if self.legal_metric
                          else stat_editor.preview(db, self.definition, self.scope, self.cancelled.is_set))
        except Exception as exc:
            self.signals.failed.emit(str(exc))
        else:
            self.signals.finished.emit(result)


def format_preview_values(values: list[tuple[dict[str, Any], str]]) -> str:
    """Format metric values without exposing Python container representations."""
    lines = []
    for group, value in values:
        label = ", ".join(f"{key}={item}" for key, item in group.items())
        lines.append(f"{label}: {value}" if label else value)
    return "\n".join(lines) or "-"


def preview_reason_label(reason: str) -> str:
    """Translate known legal comparison reasons for the preview table."""
    labels = {
        "legal_four_bet_opportunity": _("Legal 4-bet opportunity"),
        "legal_fold_response": _("Legal fold response"),
        "no_responsive_opponent": _("No responsive opponent"),
        "raise_unavailable": _("Raise unavailable"),
        "fold_unavailable": _("Fold unavailable"),
        "unknown_raise_rights": _("Raise rights unknown"),
        "unknown_fold_rights": _("Fold rights unknown"),
        "unverified_source_action": _("Unverified source action"),
        "inconsistent_observed_action": _("Observed action conflicts with the rules"),
        "unsupported_betting_structure": _("Unsupported betting structure"),
    }
    return labels.get(reason, reason.replace("_", " "))


class StatEditorDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    def __init__(self, parent: QWidget | None = None, db: Any = None, packs_dir: str | Path | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.root = Path(packs_dir) if packs_dir is not None else stat_packs.user_packs_dir()
        self.registry = definitions.load_default_registry(packs_dir=self.root)
        self.editing_slug: str | None = None
        self.worker: PreviewWorker | None = None
        self._revision = 0
        self._preview_revision = 0
        self._preview_displayed = False
        self.last_data: dict[str, Any] = {}
        self.translations: dict[str, dict[str, str]] = {"label": {}, "description": {}}
        self.current_language = "en"
        self.preview_rows: list[Any] = []
        self._preview_reasons: list[str] = []
        self.page_index = 0
        self.setWindowTitle(_("Stat editor"))
        self.resize(1000, 620)
        self.source = QComboBox()
        readable_combo(self.source)
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(12)
        self.source.addItem(_("New statistic"), None)
        for name in self.registry.names():
            self.source.addItem(name, name)
        load = QPushButton(_("Load or clone"))
        load.clicked.connect(self.load_source)
        top = QHBoxLayout()
        top.addWidget(self.source, 1)
        top.addWidget(load)
        self._build_tabs()
        self._build_actions(top, db)

    def _build_tabs(self) -> None:
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.label = QLineEdit()
        self.slug = QLineEdit()
        self.description = QLineEdit()
        self.language = QComboBox()
        readable_combo(self.language)
        self.language.addItems(["en", "fr", "de", "es", "it", "pt", "ja", "zh"])
        self.language.currentTextChanged.connect(self.change_language)
        self.category = QLineEdit("Custom")
        self.metric_selector = QComboBox()
        readable_combo(self.metric_selector)
        self.metric_selector.addItems(sorted(set(analytics.KNOWN_METRICS) | set(definitions.METRIC_ALIASES)))
        self.metric_selector.setCurrentText("frequency")
        self.fmt = QComboBox()
        self.fmt.addItems(definitions.VALID_FORMATS)
        self.precision = QSpinBox()
        self.precision.setRange(-1, 8)
        self.precision.setSpecialValueText(_("Default"))
        self.precision.setValue(-1)
        self.minimum = QSpinBox()
        self.minimum.setRange(0, 1000000000)
        general = QWidget()
        form = QFormLayout(general)
        for title, field in (
            (_("Identifier"), self.slug), (_("Label language"), self.language),
            (_("Label"), self.label), (_("Description"), self.description),
            (_("Category"), self.category), (_("Metric"), self.metric_selector), (_("Format"), self.fmt),
            (_("Decimal places"), self.precision), (_("Minimum sample"), self.minimum),
        ):
            form.addRow(title, field)
        self.tabs.addTab(scroll_page(general), _("Presentation"))
        self._build_query_tabs()

    def _build_query_tabs(self) -> None:
        self.population = FilterEditor()
        self.numerator = FilterEditor()
        self.scope = FilterEditor()
        self.compare_scope = QCheckBox(_("Compare with a wider reference population"))
        self.compare_scope.setChecked(False)
        self.scope.setEnabled(False)
        self.compare_scope.toggled.connect(self.scope.setEnabled)
        self.tabs.addTab(scroll_page(self.population), _("Population"))
        self.tabs.addTab(scroll_page(self.numerator), _("Numerator"))
        reference = QWidget()
        reference_layout = QVBoxLayout(reference)
        note = QLabel(_("Compare the population with a source-bound NLHE rule. "
                        "This comparison does not change the saved statistic."))
        note.setWordWrap(True)
        reference_layout.addWidget(note)
        self.legal_metric = QComboBox()
        readable_combo(self.legal_metric)
        self.legal_metric.addItem(_("NLHE opener 4-bet"), OPENER_FOUR_BET)
        self.legal_metric.addItem(_("NLHE opener fold to 3-bet"), OPENER_FOLD_TO_THREE_BET)
        self.legal_button = QPushButton(_("Compare legal rule"))
        self.legal_button.setEnabled(self.db is not None)
        self.legal_button.clicked.connect(lambda: self.run_preview(legal=True))
        reference_layout.addWidget(self.legal_metric)
        reference_layout.addWidget(self.legal_button)
        reference_layout.addWidget(self.compare_scope)
        reference_layout.addWidget(self.scope)
        self.tabs.addTab(scroll_page(reference), _("Preview reference"))
        self.groups = QListWidget()
        for name in sorted(analytics.DIMENSIONS):
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.groups.addItem(item)
        self.tabs.addTab(scroll_page(self.groups), _("Group by"))
        self._build_results()

    def _build_results(self) -> None:
        self.formula = QPlainTextEdit()
        self.formula.setReadOnly(True)
        self.formula.setMinimumHeight(78)
        self.formula.setMaximumHeight(110)
        self.formula.setAccessibleName(_("Statistic formula"))
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.results = QTableWidget(0, 5)
        # Keep paging visible in short windows. The table owns its scrollbars;
        # scrolling the entire page can otherwise hide its navigation controls.
        self.results.setMinimumHeight(120)
        self.results.setHorizontalHeaderLabels([_("Hand"), _("Player"), _("Decision"), _("Classification"), _("Reason")])
        self.results.setColumnHidden(4, True)
        self.results.verticalHeader().hide()
        self.results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results.horizontalHeader().setStretchLastSection(True)
        preview_page = QWidget()
        preview_layout = QVBoxLayout(preview_page)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(self.status)
        content_layout.addWidget(self.results, 1)
        preview_layout.addWidget(scroll_page(content), 1)
        self.previous_page = QPushButton(_("Previous page"))
        self.next_page = QPushButton(_("Next page"))
        self.previous_page.clicked.connect(lambda: self.show_page(self.page_index - 1))
        self.next_page.clicked.connect(lambda: self.show_page(self.page_index + 1))
        paging = QHBoxLayout()
        paging.addWidget(self.previous_page)
        paging.addWidget(self.next_page)
        preview_layout.addLayout(paging)
        self.previous_page.setEnabled(False)
        self.next_page.setEnabled(False)
        self.tabs.addTab(preview_page, _("Preview results"))

    def _build_actions(self, top: QHBoxLayout, db: Any) -> None:
        self.section_selector = QComboBox()
        readable_combo(self.section_selector)
        for index in range(self.tabs.count()):
            self.section_selector.addItem(self.tabs.tabText(index))
        self.section_selector.currentIndexChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.section_selector.setCurrentIndex)
        self.section_selector.hide()
        self.button_grid = QGridLayout()
        self.button_columns = 0
        self.preview_button = QPushButton(_("Preview"))
        self.preview_button.setEnabled(db is not None)
        self.preview_button.clicked.connect(self.run_preview)
        self.cancel_button = QPushButton(_("Cancel preview"))
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_preview)
        self.save_button = QPushButton(_("Save"))
        self.save_button.clicked.connect(self.save)
        self.duplicate_button = QPushButton(_("Duplicate"))
        self.duplicate_button.clicked.connect(self.duplicate)
        self.export_button = QPushButton(_("Export..."))
        self.export_button.setToolTip(_("Export saved pack…"))
        self.export_button.clicked.connect(self.export)
        self.export_button.setEnabled(False)
        close = QPushButton(_("Close"))
        close.clicked.connect(self.reject)
        self.action_buttons = (self.preview_button, self.save_button, self.duplicate_button,
                               self.export_button, close, self.cancel_button)
        self._arrange_buttons(3)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.section_selector)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.formula)
        layout.addLayout(self.button_grid)
        self.tabs.currentChanged.connect(self._section_changed)
        self.metric_selector.currentTextChanged.connect(self.update_formula)
        for editor in (self.population, self.numerator):
            editor.changed.connect(self.update_formula)
        self.groups.itemChanged.connect(self.update_formula)
        self.scope.changed.connect(self._invalidate_preview)
        self.compare_scope.toggled.connect(self._invalidate_preview)
        self.legal_metric.currentIndexChanged.connect(self._invalidate_preview)
        self.minimum.valueChanged.connect(self._invalidate_preview)
        self.fmt.currentIndexChanged.connect(self._invalidate_preview)
        self.precision.valueChanged.connect(self._invalidate_preview)
        self.update_formula()

    def _section_changed(self, index: int) -> None:
        # Give the results table more space in short windows.
        self.formula.setVisible(index != self.tabs.count() - 1)

    def _arrange_buttons(self, columns: int) -> None:
        if self.button_columns == columns:
            return
        self.button_columns = columns
        for button in self.action_buttons:
            self.button_grid.removeWidget(button)
        for index, button in enumerate(self.action_buttons):
            self.button_grid.addWidget(button, index // columns, index % columns)

    def resizeEvent(self, event: Any) -> None:  # pylint: disable=invalid-name
        super().resizeEvent(event)
        if not hasattr(self, "action_buttons"):
            return
        tab_bar = self.tabs.tabBar()
        tab_width = sum(tab_bar.tabSizeHint(index).width() for index in range(tab_bar.count()))
        compact = event.size().width() < max(740, tab_width + 24)
        self.section_selector.setVisible(compact)
        self.tabs.tabBar().setVisible(not compact)
        self._arrange_buttons(2 if event.size().width() < 500 else 3)
        short = event.size().height() < 520
        self.formula.setMinimumHeight(50 if short else 78)
        self.formula.setMaximumHeight(70 if short else 110)

    def update_formula(self, *_args: Any) -> None:
        self._invalidate_preview()
        try:
            population = self.population.filters()
            numerator = self.numerator.filters()
            metric = definitions.resolve_metric(self.metric_selector.currentText())
            query = analytics.Query(metric, population, numerator)
            spec, _filters, effective_numerator = query.resolved()
            analytics.compile_query(query, placeholder="?", backend="sqlite")
        except (ValueError, TypeError, ArithmeticError) as exc:
            self.formula.setPlainText(_("Cannot express this statistic: %s") % exc)
            return
        if spec.frequency:
            unit = _("hands") if spec.distinct_hands else _("decisions")
            formula = _("Frequency = 100 × matching %(unit)s / population %(unit)s") % {"unit": unit}
        else:
            formula = _("Metric: %s") % metric
        self.formula.setPlainText(
            formula + "\n" + _("Population: %(population)s · Numerator filters: %(numerator)s") %
            {"population": json.dumps(population, ensure_ascii=False, sort_keys=True),
             "numerator": json.dumps(effective_numerator, ensure_ascii=False, sort_keys=True)}
        )

    def _invalidate_preview(self, *_args: Any) -> None:
        """Discard results when the statistic or reference population changes."""
        self._revision += 1
        if self._preview_displayed:
            self._preview_displayed = False
            self.preview_rows = []
            self._preview_reasons = []
            self.results.setRowCount(0)
            self.previous_page.setEnabled(False)
            self.next_page.setEnabled(False)
            self.status.setText(_("Statistic changed. Run the preview again."))

    def load_source(self) -> None:
        self._invalidate_preview()
        name = self.source.currentData()
        data: dict[str, Any]
        if name is None:
            data = {"name": "", "metric": "frequency", "display": {"label": "", "format": "percentage"}}
        else:
            try:
                data = stat_editor.editable_data(self.registry.resolve(name), self.registry.fragments)
            except ValueError as exc:
                QMessageBox.warning(self, _("Stat editor"), str(exc))
                return
        self.editing_slug = None
        prefix = stat_editor.PACK_PREFIX
        if name and name.startswith(prefix) and name.endswith(".stat"):
            slug = name[len(prefix):-len(".stat")]
            try:
                stat_editor.read_editor_pack(slug, self.root)
            except (ValueError, OSError):
                pass
            else:
                self.editing_slug = slug
        self.slug.setText(self.editing_slug or "")
        self.slug.setReadOnly(self.editing_slug is not None)
        display = data.get("display", {})
        self.last_data = data
        for key in ("label", "description"):
            value = display.get(key, "")
            self.translations[key] = dict(value) if isinstance(value, dict) else {"en": str(value)}
        self._show_language()
        self.category.setText(display.get("category", "Custom"))
        self.metric_selector.setCurrentText(data["metric"])
        self.fmt.setCurrentText(display.get("format", "percentage"))
        self.precision.setValue(display.get("precision") if display.get("precision") is not None else -1)
        self.minimum.setValue(display.get("min_sample", 0))
        self.population.set_filters(data.get("filters", {}))
        self.numerator.set_filters(data.get("numerator", {}))
        for index in range(self.groups.count()):
            item = self.groups.item(index)
            item.setCheckState(Qt.CheckState.Checked if item.text() in data.get("group_by", []) else Qt.CheckState.Unchecked)
        self.export_button.setEnabled(self.editing_slug is not None)
        self.status.clear()
        self.results.setRowCount(0)
        self.tabs.setCurrentIndex(0)

    def _show_language(self) -> None:
        self.label.setText(self.translations["label"].get(self.current_language, ""))
        self.description.setText(self.translations["description"].get(self.current_language, ""))

    def change_language(self, language: str) -> None:
        self.translations["label"][self.current_language] = self.label.text()
        self.translations["description"][self.current_language] = self.description.text()
        self.current_language = language
        self._show_language()

    def data(self) -> dict[str, Any]:
        display = dict(self.last_data.get("display", {}))
        for key, value in (("label", self.label.text()), ("description", self.description.text())):
            display[key] = {**self.translations[key], self.current_language: value}
        display.update(format=self.fmt.currentText(), precision=None if self.precision.value() < 0 else self.precision.value(),
                       min_sample=self.minimum.value(), category=self.category.text())
        return {
            "name": "user.editor.preview.stat",
            "metric": self.metric_selector.currentText(),
            "filters": self.population.filters(),
            "numerator": self.numerator.filters(),
            "group_by": [self.groups.item(i).text() for i in range(self.groups.count())
                         if self.groups.item(i).checkState() == Qt.CheckState.Checked],
            "display": display,
        }

    def duplicate(self) -> None:
        self.editing_slug = None
        self.slug.setReadOnly(False)
        self.slug.clear()
        self.export_button.setEnabled(False)
        self.tabs.setCurrentIndex(0)
        self.slug.setFocus()

    def save(self) -> None:
        try:
            pack = stat_editor.save_draft(self.data(), self.slug.text(), self.root, replace=self.editing_slug is not None)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _("Cannot save statistic"), str(exc))
            return
        self.editing_slug = self.slug.text()
        self.slug.setReadOnly(True)
        self.export_button.setEnabled(True)
        self.registry = definitions.load_default_registry(packs_dir=self.root)
        name = pack.definitions[0].name
        if self.source.findData(name) < 0:
            self.source.addItem(name, name)
        self.source.setCurrentIndex(self.source.findData(name))
        self.status.setText(_("Saved. Restart fpdb and the HUD to use the statistic everywhere."))
        self.tabs.setCurrentIndex(self.tabs.count() - 1)

    def export(self) -> None:
        if self.editing_slug is None:
            return
        pack_id = stat_editor.editor_pack_id(self.editing_slug)
        path, _selected = QFileDialog.getSaveFileName(self, _("Export stat pack"), pack_id + stat_packs.PACK_SUFFIX,
                                                     _("Stat pack") + f" (*{stat_packs.PACK_SUFFIX})")
        if path:
            try:
                stat_packs.export_pack(pack_id, path, self.root)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, _("Export stat pack"), str(exc))

    def run_preview(self, _checked: bool = False, *, legal: bool = False) -> None:
        if self.db is None or self.worker is not None:
            return
        try:
            definition = stat_editor.draft_definition(self.data())
            scope = self.scope.filters() if self.compare_scope.isChecked() and not legal else None
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, _("Cannot preview statistic"), str(exc))
            return
        self.status.setText(_("Loading preview…"))
        self._preview_displayed = False
        self.preview_rows = []
        self.results.setRowCount(0)
        self.previous_page.setEnabled(False)
        self.next_page.setEnabled(False)
        self.tabs.setCurrentIndex(self.tabs.count() - 1)
        self.preview_button.setEnabled(False)
        self.legal_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.worker = PreviewWorker(self.db, definition, scope, self.legal_metric.currentData() if legal else None)
        self._preview_revision = self._revision
        self.worker.signals.finished.connect(self.preview_finished)
        self.worker.signals.failed.connect(self.preview_failed)
        QThreadPool.globalInstance().start(self.worker)

    def cancel_preview(self) -> None:
        if self.worker is not None:
            self.worker.cancelled.set()
            self.cancel_button.setEnabled(False)

    def reject(self) -> None:
        self.cancel_preview()
        super().reject()

    def preview_failed(self, message: str) -> None:
        self.status.setText(message if self._preview_revision == self._revision
                            else _("Statistic changed. Run the preview again."))
        self.worker = None
        self.preview_button.setEnabled(True)
        self.legal_button.setEnabled(True)
        self.cancel_button.setEnabled(False)

    def preview_finished(self, result: dict[str, Any]) -> None:
        if self._preview_revision != self._revision:
            self.status.setText(_("Statistic changed. Run the preview again."))
            self.worker = None
            self.preview_button.setEnabled(True)
            self.legal_button.setEnabled(True)
            self.cancel_button.setEnabled(False)
            return
        self._preview_displayed = True
        if "unknown" in result:
            self.status.setText(
                _("NLHE legal comparison · Candidates: %(candidates)s · Eligible: %(eligible)s · "
                  "Numerator: %(numerator)s · Excluded: %(excluded)s · Unknown: %(unknown)s · "
                  "Unsupported: %(unsupported)s · Distinct hands: %(hands)s") % result
                + "\n" + (_("No rate at the current minimum sample.") if result["rate"] is None
                           else _("Rate: %.1f%%") % (100 * result["rate"]))
            )
            self.preview_rows = [(identity, state) for identity, state, _reason in result["decisions"]]
            self._preview_reasons = [reason for _identity, _state, reason in result["decisions"]]
            self.results.setColumnHidden(4, False)
            self.show_page(0)
            self.worker = None
            self.preview_button.setEnabled(True)
            self.legal_button.setEnabled(True)
            self.cancel_button.setEnabled(False)
            return
        sample = result.get("metric_sample")
        sample_text = ""
        if sample:
            unit = _("hands") if sample["unit"] == "hands" else _("decisions")
            sample_text = "\n" + _("Overall metric sample (%(unit)s): %(numerator)s / %(opportunities)s") % {**sample, "unit": unit}
        self.status.setText(
            _("Reference decisions: %(candidates)s · Eligible: %(eligible)s · Numerator: %(numerator)s · "
              "Outside population: %(excluded)s · Distinct hands: %(hands)s") % result
            + "\n" + _("Metric results use the full statistic population. Reference counts use the preview filters.")
            + sample_text
            + "\n" + format_preview_values(result["display"])
            + ("\n" + _("Unavailable evidence: ") + ", ".join(result["unavailable_reasons"])
               if result.get("unavailable_reasons") else "")
        )
        self.preview_rows = result["decisions"]
        self._preview_reasons = []
        self.results.setColumnHidden(4, True)
        self.show_page(0)
        self.worker = None
        self.preview_button.setEnabled(True)
        self.legal_button.setEnabled(True)
        self.cancel_button.setEnabled(False)

    def show_page(self, page: int) -> None:
        page_size = 100
        self.page_index = max(0, min(page, max(0, (len(self.preview_rows) - 1) // page_size)))
        start = self.page_index * page_size
        decisions = self.preview_rows[start:start + page_size]
        self.results.setRowCount(len(decisions))
        labels = {"numerator": _("Numerator"), "eligible": _("Eligible"), "outside population": _("Outside population"),
                  "excluded": _("Excluded"), "unknown": _("Unknown"), "unsupported": _("Unsupported")}
        for index, (identity, classification) in enumerate(decisions):
            for column, value in enumerate((*identity, labels.get(classification, classification))):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                self.results.setItem(index, column, item)
            if self._preview_reasons:
                reason = preview_reason_label(self._preview_reasons[start + index])
                item = QTableWidgetItem(reason)
                item.setToolTip(reason)
                self.results.setItem(index, 4, item)
        self.results.resizeColumnsToContents()
        header = self.results.horizontalHeader()
        for column in range(self.results.columnCount()):
            if not self.results.isColumnHidden(column):
                title = self.results.horizontalHeaderItem(column).text()
                # Theme styles add padding beyond Qt's default size hint.
                width = max(self.results.columnWidth(column), header.fontMetrics().horizontalAdvance(title))
                self.results.setColumnWidth(column, width + 40)
        self.previous_page.setEnabled(start > 0)
        self.next_page.setEnabled(start + page_size < len(self.preview_rows))
