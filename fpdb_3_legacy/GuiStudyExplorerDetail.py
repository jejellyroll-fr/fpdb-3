"""Study summary and starting-panel selection for the desktop Explorer."""

# Qt requires camelCase virtual methods and the module names follow the desktop UI convention.
# pylint: disable=invalid-name

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.color_contrast import readable_on, theme_ink
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.research_study_availability import PanelReadiness, panel_readiness
from fpdb_3_legacy.research_study_explorer import StudySelection, game_label
from fpdb_3_legacy.responsive_layout import refresh_theme_inks, set_theme_ink
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


def _context_text(filters: Mapping[str, Any], *, default_comparison: bool) -> str:
    parts = []
    game = filters.get("game")
    if game:
        parts.append(game_label(game))
    tournament = filters.get("tournament")
    if tournament is not None:
        parts.append(_("Tournament") if tournament else _("Cash"))
    seats = filters.get("max_seats")
    if seats:
        parts.append(_("Table size {size}").format(size=seats[0] if isinstance(seats, (list, tuple)) else seats))
    else:
        parts.append(_("All table sizes"))
    hero = filters.get("hero")
    if hero is not None:
        parts.append(_("Hero only") if hero else _("Field only"))
    else:
        parts.append(_("Hero vs Field") if default_comparison else _("Hero only"))
    player = filters.get("player")
    if player:
        parts.append(_("Player: {player}").format(player=player))
    stake = filters.get("stake_bb")
    if stake is not None:
        low, high = stake
        parts.append(f"{low if low is not None else '—'}–{high if high is not None else '—'} BB")
    start, end = filters.get("date_from"), filters.get("date_to")
    if start or end:
        parts.append(f"{str(start)[:10] if start else '—'} → {str(end)[:10] if end else '—'}")
    return " · ".join(parts)


class _PanelPicker(QListWidget):
    """Activate the selected panel with Return on every desktop platform."""

    panel_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.refresh_theme()

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        """Keep both row backgrounds and their text in the active theme."""
        palette = colors or get_theme_palette()
        base, alternate = palette["base"], palette["panel"]
        ink = readable_on(theme_ink(palette, "text"), (base, alternate), 5)
        disabled = readable_on(palette["muted_text"], (base, alternate))
        selected = readable_on(palette["highlighted_text"], palette["selection"])
        self.setStyleSheet(f"""
            QListWidget {{ background-color: {base}; alternate-background-color: {alternate};
                color: {ink}; selection-background-color: {palette['selection']};
                selection-color: {selected}; }}
            QListWidget::item {{ color: {ink}; }}
            QListWidget::item:alternate {{ background-color: {alternate}; color: {ink}; }}
            QListWidget::item:disabled {{ color: {disabled}; }}
            QListWidget::item:selected, QListWidget::item:selected:focus {{
                background-color: {palette['selection']}; color: {selected}; }}
        """)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.panel_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class GuiStudyExplorerDetail(QWidget):  # pylint: disable=too-many-instance-attributes
    """Preview a selection without running queries, and choose a panel by ID."""

    open_requested = Signal()

    def __init__(self) -> None:  # noqa: PLR0915 - construct the summary and picker
        super().__init__()
        self._selection: StudySelection | None = None
        self._pending_filters = False
        self._readiness: dict[str, PanelReadiness] = {}
        self._context_key: tuple[Any, ...] | None = None
        self._ink_sites: list[tuple[QLabel, str, str, bool]] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._content = QWidget()
        self._body = body = QVBoxLayout(self._content)
        body.setContentsMargins(12, 8, 12, 8)
        self.breadcrumb = QLabel()
        self.breadcrumb.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.breadcrumb, "muted_text")
        body.addWidget(self.breadcrumb)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-size: 18px; font-weight: bold;")
        body.addWidget(self.title)
        self.description = QLabel()
        self.description.setWordWrap(True)
        body.addWidget(self.description)
        self.context = QLabel()
        self.context.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.context, "muted_text")
        body.addWidget(self.context)
        self._action_widget = QWidget()
        action = QHBoxLayout(self._action_widget)
        action.setContentsMargins(0, 0, 0, 0)
        self.open_button = QPushButton(_("Open study"))
        self.open_button.setDefault(False)
        self.open_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.open_button.clicked.connect(self.open_requested)
        action.addWidget(self.open_button)
        self.minimum = QLabel()
        self.minimum.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.minimum, "muted_text")
        action.addWidget(self.minimum, 1)
        body.addWidget(self._action_widget)
        self.panel_heading = QLabel(_("Inside this study"))
        self.panel_heading.setStyleSheet("font-weight: bold;")
        body.addWidget(self.panel_heading)
        self.panels = _PanelPicker()
        self.panels.setAlternatingRowColors(True)
        self.panels.setAccessibleName(_("Starting panel"))
        self.panels.currentItemChanged.connect(self._panel_changed)
        self.panels.itemActivated.connect(self._panel_activated)
        self.panels.panel_requested.connect(self._open_selected_panel)
        body.addWidget(self.panels, 1)
        self.reason = QLabel()
        self.reason.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.reason, "muted_text")
        body.addWidget(self.reason)
        self.unavailable_panels = QLabel()
        self.unavailable_panels.setWordWrap(True)
        self.unavailable_panels.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.unavailable_panels.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        set_theme_ink(self._ink_sites, self.unavailable_panels, "muted_text")
        body.addWidget(self.unavailable_panels)
        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setWidget(self._content)
        self._layout.addWidget(self._scroll, 1)
        self._summary_toggle = QPushButton(_("Summary"))
        self._summary_toggle.setCheckable(True)
        self._summary_toggle.setAccessibleName(_("Show details"))
        self._summary_toggle.toggled.connect(self._scroll.setVisible)
        self._layout.addWidget(self._summary_toggle)
        self._summary_toggle.hide()
        self._pinned_action = False

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802
        super().resizeEvent(event)
        if not hasattr(self, "_pinned_action"):
            return
        # Keep the action reachable when the summary and panel picker cannot
        # fit together. The summary remains available in the scroll area.
        unit = max(1.0, self.fontMetrics().height() / 16)
        pin = self.height() < int(360 * unit)
        if pin:
            self._scroll.setMaximumHeight(max(1, self.height() // 3))
        if pin == self._pinned_action:
            return
        self._pinned_action = pin
        if pin:
            for widget in (self.title, self.panels, self._action_widget):
                self._body.removeWidget(widget)
            self.panel_heading.hide()
            self.panels.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            self._layout.insertWidget(0, self.title)
            self._layout.insertWidget(1, self._summary_toggle)
            self._summary_toggle.show()
            self._scroll.hide()
            self._layout.addWidget(self.panels, 1)
            self._layout.addWidget(self._action_widget)
            self.panels.setVisible(self._selection is not None)
        else:
            for widget in (self.title, self.panels, self._action_widget):
                self._layout.removeWidget(widget)
            self._summary_toggle.hide()
            self._summary_toggle.blockSignals(True)
            self._summary_toggle.setChecked(False)
            self._summary_toggle.blockSignals(False)
            self._scroll.setMaximumHeight(16777215)
            self._scroll.show()
            self.panels.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self._body.insertWidget(1, self.title)
            self._body.insertWidget(4, self._action_widget)
            self._body.insertWidget(6, self.panels, 1)
            self.panel_heading.setVisible(self._selection is not None)
            self.panels.setVisible(self._selection is not None)
        self.title.show()

    def set_selection(self, selection: StudySelection | None, breadcrumbs: tuple[str, ...] = ()) -> None:  # noqa: PLR0915
        key = None if selection is None else (
            selection.study.id,
            selection.effective_filters.get("game"),
        )
        previous = self.selected_panel_id() if key == self._context_key else None
        self._selection = selection
        self._readiness = {}
        self._context_key = key
        self.panels.blockSignals(True)
        self.panels.clear()
        if selection is None:
            self.breadcrumb.clear()
            self.title.setText(_("No matching studies"))
            self.description.setText(_("Try another search or clear the spot filter."))
            self.context.clear()
            self.minimum.clear()
            self.reason.clear()
            self.unavailable_panels.hide()
            self.panel_heading.hide()
            self.panels.hide()
            self.open_button.setEnabled(False)
            self.panels.blockSignals(False)
            return
        study = selection.study
        self.breadcrumb.setText("  ›  ".join(breadcrumbs[:-1]))
        self.title.setText(_(study.title))
        self.description.setText(_(study.description))
        self.context.setText(_context_text(selection.effective_filters, default_comparison=study.default_comparison))
        effective = study.bind(selection.variable_values) if selection.variable_values else study
        from dataclasses import replace

        effective = replace(effective, base_filters=dict(selection.effective_filters))
        enabled_ids = []
        unavailable = []
        for panel in effective.panels_compiled():
            self._readiness[panel.panel_id] = panel_readiness(panel, selection.unavailable_reason)
            spec = next(spec for spec in study.panels if spec.id == panel.panel_id)
            item = QListWidgetItem(_(spec.title))
            item.setData(Qt.ItemDataRole.UserRole, spec.id)
            reason = panel.unavailable_reason or selection.unavailable_reason
            if reason:
                unavailable.append(_("{panel} — {reason}").format(panel=_(spec.title), reason=reason))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip(reason)
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, reason)
            else:
                enabled_ids.append(spec.id)
            self.panels.addItem(item)
        chosen = previous if previous in enabled_ids else study.default_panel
        if chosen not in enabled_ids:
            chosen = enabled_ids[0] if enabled_ids else None
        for index in range(self.panels.count()):
            if self.panels.item(index).data(Qt.ItemDataRole.UserRole) == chosen:
                self.panels.setCurrentRow(index)
                break
        self.panels.blockSignals(False)
        self.panel_heading.show()
        self.panels.show()
        self.open_button.setEnabled(bool(enabled_ids) and selection.available and not self._pending_filters)
        self._update_readiness()
        self.unavailable_panels.setText(
            _("Unavailable panels") + "\n" + "\n".join(unavailable) if unavailable else ""
        )
        self.unavailable_panels.setVisible(bool(unavailable))

    def selected_panel_id(self) -> str | None:
        item = self.panels.currentItem()
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsEnabled:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _panel_changed(self, *_args: Any) -> None:
        self.open_button.setEnabled(bool(self._selection and self._selection.available
                                         and self.selected_panel_id() and not self._pending_filters))
        self._update_readiness()

    def _update_readiness(self) -> None:
        if self._selection is None:
            self.reason.clear()
            return
        readiness = self._readiness.get(self.selected_panel_id() or "")
        minimum = readiness.minimum if readiness else self._selection.study.min_sample
        self.minimum.setText(
            _("Minimum decisions: {count}").format(count=minimum)
            if minimum else _("No declared minimum")
        )
        if self._pending_filters:
            self.reason.setText(_("Apply filters"))
        elif self._selection.unavailable_reason:
            self.reason.setText(self._selection.unavailable_reason + " " + _("Change the study filters to continue."))
        elif readiness is not None:
            self.reason.setText(_("Compatible. The sample is measured when the study opens."))
        else:
            self.reason.setText(_("No compatible panels. Change the study context to continue."))

    def set_pending_filters(self, pending: bool) -> None:
        self._pending_filters = pending
        self._panel_changed()

    def _panel_activated(self, _item: QListWidgetItem) -> None:
        if self.open_button.isEnabled():
            self.open_requested.emit()

    def _open_selected_panel(self) -> None:
        if self.open_button.isEnabled() and self.selected_panel_id() is not None:
            self.open_requested.emit()

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        refresh_theme_inks(self._ink_sites, colors)
        self.panels.refresh_theme(colors)
