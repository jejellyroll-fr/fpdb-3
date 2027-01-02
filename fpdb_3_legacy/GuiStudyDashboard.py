"""Qt dashboard for one synchronized Poker Study (#361)."""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import Any, Final

from PySide6.QtCore import QEvent, QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.analytics_query import FILTERS
from fpdb_3_legacy.cell_colors import install_cell_colors
from fpdb_3_legacy.GuiDrillDown import (
    SourceHandsPane,
    install_card_image_delegates,
    live_workers,
    style_signed_measure,
)
from fpdb_3_legacy.GuiResearchDistributions import DistributionChartWidget
from fpdb_3_legacy.GuiResearchHandStrength import HandStrengthChartWidget
from fpdb_3_legacy.GuiResearchMatrices import MatrixHeatmapWidget
from fpdb_3_legacy.GuiResearchViews import RangeGridWidget
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.research_distributions import build_distribution
from fpdb_3_legacy.research_drilldown import SIDE_FIELD, SIDE_HERO
from fpdb_3_legacy.research_evidence import format_evidence
from fpdb_3_legacy.research_labels import value_label
from fpdb_3_legacy.research_matrices import POSITION_LABELS, build_matrix
from fpdb_3_legacy.research_study_availability import PanelCoverage, panel_coverage
from fpdb_3_legacy.research_study_dashboard import (
    COMPARISON_FIELD,
    COMPARISON_HERO,
    COMPARISON_HERO_VS_FIELD,
    CrossFilter,
    DashboardComparison,
    StudyDashboardModel,
    sample_status,
)
from fpdb_3_legacy.research_study_explorer import StudySelection, game_label
from fpdb_3_legacy.research_worker_db import worker_database
from fpdb_3_legacy.responsive_layout import (
    CollapsibleSection,
    PaneSwitcher,
    cap_context_block,
    refresh_theme_inks,
    set_theme_ink,
    wrap_in_scroll,
)
from fpdb_3_legacy.ring_stats.styles import get_theme_palette
from fpdb_3_legacy.study_navigation import Destination, NavigationUnavailable, Side, StudyRoute, resolve_route
from fpdb_3_legacy.study_review_provider import ManualTagProvider, database_scope, review_dashboard
from fpdb_3_legacy.table_export import install_table_export

#: Bounds on the panel rail's width. The rail is as wide as its longest panel
#: name, so no title is elided, and no wider than the cap: a study whose panel
#: names are short must not pay for the longest name another study has.
RAIL_MIN_WIDTH = 150
RAIL_MAX_WIDTH = 280

#: The heights the dashboard's three zones want in order to be read at the same
#: time, measured from their own content with the production theme: the context
#: block asks for 360 px, the panel area for 360 and the hands table for 330.
#: Below their sum the zones are shown one at a time. At 1080 x 691 -- the
#: window the macOS report showed -- the splitter needs 432 px just to hold its
#: two panes at their own floors, and the block above it asks for another 360:
#: the panel area was left at exactly its 200 px floor, with a table of 228
#: under it. The bar gives the chosen zone all 626 instead.
ZONE_HEIGHTS: Final[tuple[int, int, int]] = (360, 360, 330)

#: The zone the bar opens on: the panels, not the context block. The reader came
#: for the study; the block above it is how the study is narrowed.
DEFAULT_ZONE = 1

#: What the dashboard spends outside the zones: the bar and the layout margins.
ZONE_CHROME_HEIGHT = 31 + 28

#: Measured on the window rather than on the splitter: while the context block
#: is the zone on screen the splitter is hidden, and its own height would then
#: be the one it had before it was.
SWITCH_BELOW_HEIGHT = sum(ZONE_HEIGHTS) + ZONE_CHROME_HEIGHT


class _DashboardWorker(QThread):
    """Execute one lazy panel away from the Qt event loop."""

    finished_ok = Signal(object, int, str)
    failed = Signal(str, int, str)

    def __init__(self, db: Any, task: Any, serial: int, fingerprint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._db = db
        self._task = task
        self._serial = serial
        self._fingerprint = fingerprint

    def run(self) -> None:
        try:
            with worker_database(self._db) as db:
                result = self._task(db)
        except Exception as exc:  # noqa: BLE001 - worker boundary reports failures in the UI.
            self.failed.emit(str(exc), self._serial, self._fingerprint)
            return
        self.finished_ok.emit(result, self._serial, self._fingerprint)


class _StudyHeaderSizer(QObject):
    """Keep result labels visible when the application changes its theme or font."""

    def __init__(self, header: QHeaderView) -> None:
        super().__init__(header)
        self.header = header
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.ensure_widths)
        header.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # pylint: disable=invalid-name
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self.timer.start(0)
        return super().eventFilter(watched, event)

    def ensure_widths(self) -> None:
        font = self.header.font()
        font.setBold(True)
        metrics = QFontMetrics(font)
        for column in range(self.header.count()):
            label = self.header.model().headerData(column, Qt.Orientation.Horizontal)
            if label is None:
                continue
            minimum = max(metrics.horizontalAdvance(str(label).upper()) + 40, self.header.sectionSizeHint(column) + 4)
            if self.header.sectionSize(column) < minimum:
                self.header.resizeSection(column, minimum)


class GuiStudyDashboard(QWidget):
    """A study page whose panels all inherit the same canonical population."""

    def __init__(
        self,
        config: Any = None,
        querylist: Any = None,
        mainwin: Any = None,
        db: Any = None,
        *,
        selection: StudySelection | None = None,
        model: StudyDashboardModel | None = None,
        initial_panel_id: str | None = None,
        layout_registry: Any = None,
        layout_charts: Mapping[str, str] | None = None,
        matched_provider: Any = None,
    ) -> None:
        super().__init__()
        self.conf = config
        self.sql = querylist
        self.main_window = mainwin
        if model is None:
            if selection is None:
                raise ValueError("GuiStudyDashboard needs a StudySelection or StudyDashboardModel")
            model = StudyDashboardModel(selection, initial_panel_id=initial_panel_id)
        elif initial_panel_id is not None:
            model.set_active_panel(initial_panel_id)
        self.model = model
        self._layout_registry = layout_registry
        self._layout_charts = dict(layout_charts or {})
        self._matched_provider = matched_provider or getattr(mainwin, "matched_frequency_provider", None)
        if db is None:
            from fpdb_3_legacy.Database import Database

            self.db = Database(config, sql=querylist)
            self._owns_db = True
        else:
            self.db = db
            self._owns_db = False
        self._serial = 0
        self._navigation_profile = database_scope(self.db)
        self._workers: list[_DashboardWorker] = []
        self._results: dict[str, Any] = {}
        self._evidence_key: str | None = None
        self._evidence_text = ""
        self._pages: dict[str, tuple[QLabel, QTableWidget]] = {}
        self._result_splitters: dict[str, QSplitter] = {}
        self._distribution_widgets: dict[str, DistributionChartWidget] = {}
        self._matrix_widgets: dict[str, MatrixHeatmapWidget] = {}
        self._range_widgets: dict[str, RangeGridWidget] = {}
        self._hand_strength_widgets: dict[str, HandStrengthChartWidget] = {}
        self._variable_edits: dict[str, QLineEdit] = {}
        self._replayers: list[Any] = []
        self._stack_note: str | None = None
        # Widget-local inks derived from the theme, registered as they are written
        # so refresh_theme can re-derive them when the theme changes (Review P2, #1316).
        self._ink_sites: list[tuple[QLabel, str, str, bool]] = []
        self._build_ui()
        self._load_active_panel()

    def _build_ui(self) -> None:  # noqa: C901, PLR0912, PLR0915 - one cohesive dashboard widget tree
        colors = get_theme_palette()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)

        # Everything above the panels is context: it explains the study and lets
        # the reader change the comparison. It scrolls, so a study with several
        # variables cannot push the panels -- the reason this tab exists -- below
        # the bottom of the window, and it is a zone of the bar below: a share of
        # a short window for it, one for the panels and one for the hands shows
        # none of them. Only the panels and the hands grow.
        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_area = wrap_in_scroll(header)

        self.title_label = QLabel(self.model.study.title)
        self.title_label.setStyleSheet("font-size: 20px; font-weight: bold;")
        header_layout.addWidget(self.title_label)
        path = "  ›  ".join(self._segment_label(segment) for segment in self.model.study.path)
        self.breadcrumb_label = QLabel(f"{path}  ›  {self.model.study.title}" if path else self.model.study.title)
        set_theme_ink(self._ink_sites, self.breadcrumb_label, "muted_text", "font-size: 11px;")
        header_layout.addWidget(self.breadcrumb_label)
        self.context_label = QLabel(self._context_text())
        self.context_label.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.context_label, "muted_text")
        header_layout.addWidget(self.context_label)

        if self.model.study.variables:
            # Foldable: a study with several variables spent a form row each
            # before the panels began. The header still says how many are set,
            # so a folded section never hides that a variable is in force.
            variables = CollapsibleSection(
                "Study variables",
                expanded=True,
                tooltip="This choice is applied to every compatible panel.",
            )
            variables_layout = QFormLayout(variables.body())
            for name in self.model.study.variables:
                edit = QLineEdit()
                edit.setText(str(self.model.state.variable_values.get(name, "")))
                edit.setPlaceholderText("Any")
                edit.setToolTip("This choice is applied to every compatible panel.")
                self._variable_edits[name] = edit
                variables_layout.addRow(name.replace("_", " ").title(), edit)
            apply_variables = QPushButton("Apply variables")
            apply_variables.clicked.connect(self._apply_variables)
            variables_layout.addRow(apply_variables)
            variables.set_summary(f"{len(self.model.study.variables)} variables")
            self.variables_section = variables
            header_layout.addWidget(variables)

        controls = QGridLayout()
        controls.addWidget(QLabel("Compare"), 0, 0)
        self.comparison_combo = QComboBox()
        self.comparison_combo.addItem("Hero only", COMPARISON_HERO)
        self.comparison_combo.addItem("Field only", COMPARISON_FIELD)
        self.comparison_combo.addItem("Hero vs Field", COMPARISON_HERO_VS_FIELD)
        self.comparison_combo.setCurrentIndex(self.comparison_combo.findData(self.model.state.comparison))
        self._sync_review_population()
        self.comparison_combo.currentIndexChanged.connect(self._comparison_changed)
        controls.addWidget(self.comparison_combo, 0, 1)
        self.sample_label = QLabel(self._sample_threshold_text())
        self.sample_label.setStyleSheet("font-weight: bold;")
        self.sample_label.setWordWrap(True)
        controls.addWidget(self.sample_label, 0, 2, 1, 3)
        self.review_tag_button = QPushButton(_("Open review tag…"))
        self.review_tag_button.setAccessibleName(_("Open selected manual review tag"))
        self.review_tag_button.setToolTip(_("Choose Hero only to open a manually selected review cohort."))
        self.review_tag_button.setVisible(hasattr(self.db, "sql") and hasattr(self.db, "get_cursor"))
        self.review_tag_button.setEnabled(self.model.state.comparison == COMPARISON_HERO)
        self.review_tag_button.clicked.connect(self._open_review_tag)
        controls.addWidget(self.review_tag_button, 2, 0, 1, 3)
        self.matched_button = QPushButton(_("Compare matched strategy…"))
        self.matched_button.setAccessibleName(_("Compare exact matched opportunities"))
        self.matched_button.setVisible(self._matched_provider is not None)
        self.matched_button.clicked.connect(self._open_matched_comparison)
        controls.addWidget(self.matched_button, 3, 0, 1, 3)
        self.save_layout_button = QPushButton(_("Save layout…"))
        self.save_layout_button.clicked.connect(self._save_layout)
        controls.addWidget(self.save_layout_button, 1, 0, 1, 2)
        self.layouts_button = QPushButton(_("Saved layouts…"))
        self.layouts_button.clicked.connect(self._browse_layouts)
        controls.addWidget(self.layouts_button, 1, 2, 1, 3)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        controls.addWidget(self.refresh_button, 2, 3, 1, 2)
        controls.setColumnStretch(2, 1)
        header_layout.addLayout(controls)
        self.coverage_label = QLabel()
        self.coverage_label.setWordWrap(True)
        self.coverage_label.setAccessibleName(_("Sample and coverage"))
        set_theme_ink(self._ink_sites, self.coverage_label, "muted_text")
        header_layout.addWidget(self.coverage_label)

        self.filter_row = QHBoxLayout()
        self.filter_row.addWidget(QLabel("Active cross-filters:"))
        self.filter_row.addStretch(1)
        header_layout.addLayout(self.filter_row)

        # Its own line rather than a clause on the sample text: an answer that
        # averages twelve big blinds with sixty is not a footnote about
        # precision, it is a headline about two different games (#369).
        self.stack_note_label = QLabel("")
        self.stack_note_label.setWordWrap(True)
        self.stack_note_label.setVisible(False)
        set_theme_ink(self._ink_sites, self.stack_note_label, "muted_text", "font-weight: bold;", palette=colors)
        header_layout.addWidget(self.stack_note_label)

        # What the population is, before any panel draws a rate from it: the
        # counts, the window actually covered, the caveats. It rides with the
        # first panel loaded rather than costing a query of its own, and it is
        # hidden until there is something to say (#1060 review).
        self.evidence_label = QLabel("")
        self.evidence_label.setWordWrap(True)
        self.evidence_label.setVisible(False)
        self.evidence_label.setObjectName("study_evidence")
        header_layout.addWidget(self.evidence_label)

        # Built before the panel rail, because selecting the first panel loads
        # it immediately and that load re-points the hands pane.
        self.source_hands = SourceHandsPane(self.db, self)
        self.source_hands.hand_activated.connect(self._open_in_replayer)

        # A rail rather than a tab strip. The nine panels of a PLO study need
        # 1121 px of strip, which a 1080 px window does not have, so the last
        # panels sat behind the bar's scroll arrows -- present, but invisible
        # unless the reader thought to look. A vertical list shows every name in
        # full at any width, and the room it takes comes out of a panel area
        # that has height to spare.
        self.panel_list = QListWidget()
        self.panel_list.setUniformItemSizes(True)
        self.panel_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.panel_list.currentRowChanged.connect(self._panel_changed)

        self.panel_stack = QStackedWidget()
        # Individual tables scroll horizontally. Do not let the widest hidden
        # panel force the whole stack past the viewport and clip wrapped text.
        self.panel_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)

        # Filled without touching the selection: the study's default panel is
        # chosen by ``_load_active_panel`` below, and an item selected here would
        # overwrite it with whichever panel happened to be built first (#369).
        self.panel_list.blockSignals(True)
        for panel in self.model.study.panels:
            page = QWidget()
            page.setProperty("panel_id", panel.id)
            page_layout = QVBoxLayout(page)
            status = QLabel("Not loaded yet — this panel is loaded when opened.")
            status.setWordWrap(True)
            table = QTableWidget()
            install_table_export(table)
            install_cell_colors(table)
            table.setSortingEnabled(True)
            table.setAlternatingRowColors(True)
            table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.verticalHeader().hide()
            table.itemDoubleClicked.connect(self._row_double_clicked)
            page_layout.addWidget(status)
            visual: QWidget | None = None
            if panel.kind in {"sizing_distribution", "response_distribution"}:
                chart = DistributionChartWidget()
                chart.bin_clicked.connect(self._distribution_bin_clicked)
                self._distribution_widgets[panel.id] = chart
                visual = chart
            elif panel.kind in {"position_matrix", "board_matrix"}:
                if len(panel.group_by) == 1:
                    chart = DistributionChartWidget()
                    chart.bin_clicked.connect(self._distribution_bin_clicked)
                    self._distribution_widgets[panel.id] = chart
                    visual = chart
                elif len(panel.group_by) == 2:
                    matrix = MatrixHeatmapWidget()
                    matrix.cell_clicked.connect(self._matrix_cell_clicked)
                    self._matrix_widgets[panel.id] = matrix
                    visual = matrix
            elif panel.kind == "hand_strength":
                chart = HandStrengthChartWidget()
                chart.dimension_changed.connect(
                    lambda dimension, panel_id=panel.id: self._hand_strength_dimension_changed(
                        panel_id,
                        dimension,
                    ),
                )
                chart.category_clicked.connect(self._hand_strength_category_clicked)
                self._hand_strength_widgets[panel.id] = chart
                visual = chart
            elif panel.kind == "range_grid":
                grid = RangeGridWidget()
                grid.cell_activated.connect(
                    lambda value, panel_id=panel.id: self._range_cell_activated(panel_id, value),
                )
                self._range_widgets[panel.id] = grid
                visual = grid
            if visual is not None:
                result_splitter = QSplitter(Qt.Orientation.Vertical)
                result_splitter.setChildrenCollapsible(False)
                result_splitter.addWidget(visual)
                result_splitter.addWidget(table)
                result_splitter.setStretchFactor(0, 0)
                result_splitter.setStretchFactor(1, 1)
                result_splitter.setSizes([300, 420])
                if self._layout_charts.get(panel.id) == "table":
                    visual.hide()
                page_layout.addWidget(result_splitter, 1)
                self._result_splitters[panel.id] = result_splitter
            else:
                page_layout.addWidget(table, 1)
            self._pages[panel.id] = (status, table)
            item = QListWidgetItem(panel.title)
            self.panel_list.addItem(item)
            self.panel_stack.addWidget(page)
            try:
                compiled = self.model.panel(panel.id, with_cross_filters=False)
            except (ValueError, KeyError) as exc:
                self._mark_panel_unavailable(item, str(exc))
                status.setText(f"Unavailable: {exc}")
                continue
            if not compiled.available:
                self._mark_panel_unavailable(item, compiled.unavailable_reason or "Panel unavailable")
                status.setText(f"Unavailable: {compiled.unavailable_reason}")
        self.panel_list.blockSignals(False)
        self.panel_list.setFixedWidth(self._panel_rail_width())

        # The hands live below every panel rather than inside one: a selection
        # made on a chart and a row picked from a table are the same question
        # about the same population, and the reader should not have to find a
        # different place to ask it (#366).
        #
        # A splitter rather than two equal stretches: whether the panels or the
        # hands deserve more room depends on whether the reader is reading
        # numbers or hands, and that is the reader's call. The panel content
        # scrolls -- a 13 x 13 range grid is taller than a laptop window and
        # used to set the height of the whole tab -- but the rail does not: it is
        # the way back to another panel, so scrolling it out of view would take
        # that away.
        panels = QWidget()
        panels_layout = QHBoxLayout(panels)
        panels_layout.setContentsMargins(0, 0, 0, 0)
        panels_layout.setSpacing(8)
        panels_layout.addWidget(self.panel_list)
        content = wrap_in_scroll(self.panel_stack, top_aligned=False)
        content.setMinimumHeight(200)
        panels_layout.addWidget(content, 1)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(panels)
        self.splitter.addWidget(self.source_hands)
        self.splitter.setSizes([520, 260])
        # Short window, one zone at a time. Three zones sharing 691 px is a
        # context block of 88 -- the floor it was pinned at -- and a panel area
        # of 260. The bar gives the chosen zone the whole height and is the way
        # back to the other two; it disappears as soon as they all fit. The
        # context block is a zone like the others, and not a pane of the
        # splitter: it is full width and sits above what it explains, so the
        # splitter is what steps aside while the block is the zone on screen.
        # ``sizes`` is the splitter's own arrangement, not one entry per zone.
        self.pane_switcher = PaneSwitcher(
            self,
            self.splitter,
            [self.header_area, panels, self.source_hands],
            ("Filters", "Panels", "Hands"),
            sizes=(520, 260),
        )
        self.pane_switcher.set_active(DEFAULT_ZONE)
        # The bar comes first, above every zone it switches. Added after the
        # block it would sit under the Filters zone and over the Panels one --
        # a bar that moves down the window as the reader changes zone.
        layout.addWidget(self.pane_switcher.bar)
        layout.addWidget(self.header_area)
        layout.addWidget(self.splitter, 1)
        self._render_cross_filters()

    def showEvent(self, event) -> None:  # noqa: ANN001 - Qt signature
        super().showEvent(event)
        # The switcher hides nothing while the widget is off screen, so a window
        # that opens short is only put into its one-zone-at-a-time shape here.
        self._sync_zones()

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt signature
        super().resizeEvent(event)
        self._sync_zones()

    def _sync_zones(self) -> None:
        """One zone at a time once the window is too short for all three.

        The context block is uncapped while it is the zone on screen: it is the
        only thing there, and a cap meant to keep it from crowding out the zones
        below would only make it scroll for nothing.
        """
        switching = self.height() < SWITCH_BELOW_HEIGHT
        self.pane_switcher.set_switching(switching)
        cap_context_block(self.header_area, self, capped=not switching)

    def _panel_rail_width(self) -> int:
        """As wide as the longest panel name, within the rail's bounds.

        ``sizeHintForColumn`` measures the items themselves, so a theme with a
        larger font gets a wider rail rather than elided titles.
        """
        needed = self.panel_list.sizeHintForColumn(0) + 28
        return max(RAIL_MIN_WIDTH, min(RAIL_MAX_WIDTH, needed))

    @staticmethod
    def _mark_panel_unavailable(item: QListWidgetItem, reason: str) -> None:
        """An unavailable panel stays listed, greyed, and says why on hover."""
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
        item.setToolTip(reason)

    def _refresh_drill_context(self) -> None:
        """Point the hands pane at whatever the dashboard is currently showing.

        Both sides come from the panel's own query, so every narrowing the
        page carries -- the study population, the variables, each visible
        cross-filter -- reaches Hero and Field identically, and they differ in
        the population identity alone.
        """
        panel_id = self.model.state.active_panel
        try:
            context = self.model.drill_context(panel_id)
        except (ValueError, KeyError) as exc:
            self.source_hands.clear(f"Source hands unavailable: {exc}")
            return
        side = SIDE_FIELD if self.model.state.comparison == COMPARISON_FIELD else SIDE_HERO
        self.source_hands.set_context(context, default_side=side)

    def _open_in_replayer(self, hand_id: int) -> None:
        """Double-click a source hand: the existing replayer, unchanged."""
        try:
            from fpdb_3_legacy import GuiReplayer

            replayer = GuiReplayer.GuiReplayer(
                self.conf,
                self.sql,
                self.main_window,
                [int(hand_id)],
                db=self.db,
            )
            replayer.play_hand(0)
            replayer.raise_()
            replayer.activateWindow()
            self._replayers.append(replayer)
        except Exception as exc:  # noqa: BLE001 - a replayer failure must not break the study.
            self.source_hands.note_label.setText(f"Unable to open hand {hand_id}: {exc}")

    def shutdown_workers(self) -> None:
        """Stop dashboard and source-hand queries before tab destruction.

        ``fpdb.close_tab`` removes a page from the tab widget and calls this
        hook directly; removed child widgets do not receive ``closeEvent``.
        """
        # A worker may have emitted a queued signal while wait() blocks the
        # event loop. Invalidate it before waiting, including on tab removal.
        self._serial += 1
        self.source_hands.stop()
        for worker in live_workers(self._workers):
            if worker.isRunning() and not worker.wait(SourceHandsPane.SHUTDOWN_WAIT_MS):
                worker.wait()
        self._workers.clear()

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
        if self._owns_db and self.db is not None:
            with contextlib.suppress(Exception):
                self.db.disconnect()
            self._owns_db = False

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming.
        """Delegate native closes to the same hooks used by tab removal."""
        self.shutdown_workers()
        self.close_owned_database()
        super().closeEvent(event)

    @staticmethod
    def _segment_label(segment: str) -> str:
        return segment.replace("-", " ").title()

    def _context_text(self) -> str:
        filters = self.model.base_filters
        context = ", ".join(
            f"{name}={game_label(value) if name == 'game' else value}" for name, value in sorted(filters.items())
        )
        variables = ", ".join(f"{name}={value}" for name, value in sorted(self.model.state.variable_values.items()))
        note = self.model.population_note()
        return (
            f"Population: {context or 'all matching hands'}"
            + (f" · Variables: {variables}" if variables else "")
            + (f" · {note}" if note else "")
        )

    def _sample_threshold_text(self) -> str:
        minimum = self.model.panel_minimum()
        return f"Minimum sample: {minimum}" if minimum else "Minimum sample: none"

    def _comparison_changed(self) -> None:
        comparison = str(self.comparison_combo.currentData())
        self.model.set_comparison(comparison)
        self.review_tag_button.setEnabled(comparison == COMPARISON_HERO)
        self.refresh()

    def _matched_route(self):
        """Resolve only the current panel's complete public selection."""

        provider = self._matched_provider
        if provider is None or self.model.state.focus_filters:
            raise NavigationUnavailable("No matched comparison is available for this selection.")
        panel = self.model.state.active_panel
        filters = dict(self.model.panel(panel).query.filters)
        filters.pop("hero", None)
        route = provider.route(self.model.state.study_id, panel, filters, self._serial)
        resolve_route(route, {Destination.MATCHED: provider}, profile=self._navigation_profile, generation=self._serial)
        return route

    def _update_matched_button(self) -> None:
        if self._matched_provider is None:
            return
        try:
            self._matched_route()
        except NavigationUnavailable:
            self.matched_button.setEnabled(False)
            self.matched_button.setVisible(False)
        else:
            self.matched_button.setEnabled(True)
            self.matched_button.setVisible(True)

    def _open_matched_comparison(self) -> None:
        """Keep the original dashboard intact while inspecting exact decisions."""
        from fpdb_3_legacy.gui_scoped_frequency import GuiScopedFrequency

        provider = self._matched_provider
        if provider is None:
            return
        try:
            route = self._matched_route()
            result = provider.open(route, self.model.state)
            dialog = GuiScopedFrequency(result, self)

            def replay(context):
                if not provider.replay(context):
                    QMessageBox.warning(dialog, _("Source decision"), _("The exact source decision is unavailable."))

            dialog.replay_requested.connect(replay)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()
        except ValueError as exc:
            QMessageBox.warning(self, _("Matched comparison"), str(exc))

    def _open_review_tag(self) -> None:
        """Open a read-only, explicitly selected manual cohort in a child dialog."""
        if self.model.state.comparison != COMPARISON_HERO:
            return
        try:
            provider = ManualTagProvider.from_database(self.db)
            choices = provider.choices()
            if not choices:
                QMessageBox.information(self, _("Review tags"), _("No manual review tags are available."))
                return
            names = [f"{choice.name} · #{choice.id}" for choice in choices]
            name, accepted = QInputDialog.getItem(self, _("Review tags"), _("Choose a manual tag"), names, 0, False)
            if not accepted:
                return
            choice = choices[names.index(name)]
            panel = self.model.state.active_panel
            route = StudyRoute(
                Destination.MANUAL_COHORT, self.model.state.study_id, panel, Side.HERO,
                self.model.panel(panel).query.filters, self._navigation_profile, self._serial, choice.id, choice.version,
            )
            resolve_route(route, {Destination.MANUAL_COHORT: provider},
                          profile=self._navigation_profile, generation=self._serial)
            warning = _("This manually selected cohort may be biased by how it was chosen.")
            if QMessageBox.question(self, _("Review tags"), warning + "\n" + _("Open this cohort?")) != QMessageBox.StandardButton.Yes:
                return
            target = resolve_route(route, {Destination.MANUAL_COHORT: provider},
                                   profile=self._navigation_profile, generation=self._serial)
            model = review_dashboard(self.model, route, target, choice.name)
            self._show_review_dashboard(model, choice.name, warning)
        except Exception as exc:  # noqa: BLE001 - provider errors must leave the study open.
            QMessageBox.warning(self, _("Review tags"), _("Unable to open the review cohort.") + " " + str(exc))

    def _show_review_dashboard(self, model: StudyDashboardModel, name: str, warning: str) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(_("Review tag") + " · " + name)
        dialog.resize(1100, 800)
        layout = QVBoxLayout(dialog)
        label = QLabel(warning)
        label.setWordWrap(True)
        layout.addWidget(label)
        dashboard = GuiStudyDashboard(self.conf, self.sql, self.main_window, self.db, model=model)
        layout.addWidget(dashboard, 1)
        back = QPushButton(_("Back to original study"))
        back.clicked.connect(dialog.reject)
        layout.addWidget(back)
        try:
            dialog.exec()
        finally:
            dashboard.shutdown_workers()
            dialog.deleteLater()

    def _apply_variables(self) -> None:
        try:
            for name, edit in self._variable_edits.items():
                self.model.set_variable(name, self._parse_variable(name, edit.text()))
        except ValueError as exc:
            self.context_label.setText(f"Variable error: {exc}")
            return
        self.refresh()

    @staticmethod
    def _parse_numeric_range(text: str, converter: Any, multiplier: Any = 1) -> Any:
        values = [converter(part.strip()) * multiplier for part in text.split(",") if part.strip()]
        if len(values) == 1:
            return [values[0], values[0]]
        if not values:
            return None
        return [values[0], values[1]]

    @staticmethod
    def _parse_variable(name: str, value: str) -> Any:
        text = value.strip()
        if not text:
            return None
        if name in {"effective_stack_bb", "stake_bb"}:
            multiplier = 100 if name == "effective_stack_bb" else 1
            return GuiStudyDashboard._parse_numeric_range(text, float, multiplier)
        if name == "max_seats":
            return GuiStudyDashboard._parse_numeric_range(text, int)
        if name == "in_position" and text.casefold() in {"true", "yes", "1"}:
            return True
        if name == "in_position" and text.casefold() in {"false", "no", "0"}:
            return False
        return text

    def _panel_changed(self, row: int) -> None:
        if row < 0:
            return
        page = self.panel_stack.widget(row)
        if page is None:
            return
        panel_id = str(page.property("panel_id") or "")
        if panel_id in self.model.panel_ids():
            try:
                self.model.set_active_panel(panel_id)
            except (ValueError, KeyError) as exc:
                # A cross-filter can conflict temporarily. Keep the panel selectable
                # after that filter is removed.
                # Discard pending results so they cannot overwrite this message.
                self._serial += 1
                self.context_label.setText(_("Panel unavailable: {message}").format(message=exc))
                self._pages[self.model.state.active_panel][0].setText(_("Panel unavailable: {message}").format(message=exc))
                active_page = self._pages[self.model.state.active_panel][0].parentWidget()
                active_row = self.panel_stack.indexOf(active_page) if active_page is not None else -1
                self.panel_list.blockSignals(True)
                self.panel_list.setCurrentRow(active_row)
                self.panel_list.blockSignals(False)
                if active_row >= 0:
                    self.panel_stack.setCurrentIndex(active_row)
                return
            self._load_active_panel()

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        """Re-derive this dashboard's widget-local inks on a theme switch (Review P2, #1316).

        ThemeManager.apply_legacy_polish calls this on every live widget after
        fpdb.pyw::change_theme applies the new theme; the dashboard is never rebuilt.
        """
        refresh_theme_inks(self._ink_sites, colors)

    def _load_active_panel(self) -> None:
        self.context_label.setText(self._context_text())
        panel_id = self.model.state.active_panel
        index = self.panel_stack.indexOf(self._pages[panel_id][0].parentWidget())
        if index >= 0:
            # Two views of one choice: the rail says which panel, the stack
            # shows it, and both have to agree. The rail's signals are blocked
            # because this *is* the slot that reacting to the rail reaches, and
            # re-entering it would run the same panel twice.
            if self.panel_list.currentRow() != index:
                self.panel_list.blockSignals(True)
                self.panel_list.setCurrentRow(index)
                self.panel_list.blockSignals(False)
            if self.panel_stack.currentIndex() != index:
                self.panel_stack.setCurrentIndex(index)
        # Every route into a panel comes through here -- picking one in the
        # rail, applying a variable, adding or removing a cross-filter -- so the
        # hands pane is re-pointed once, where the panel itself is.
        self._refresh_drill_context()
        self._run_panel(panel_id)

    def _run_panel(self, panel_id: str) -> None:
        # A cached panel also supersedes any outstanding request.
        self._serial += 1
        self._update_matched_button()
        serial = self._serial
        fingerprint = self.model.fingerprint(panel_id)
        status, table = self._pages[panel_id]
        if fingerprint in self._results:
            result, self._stack_note, _evidence, _key = self._results[fingerprint]
            self._render_result(panel_id, result)
            return
        status.setText("Loading panel…")
        self.sample_label.setText(_("Loading sample…"))
        self.coverage_label.setText(self._coverage_text(panel_coverage(phase="loading")))
        self.stack_note_label.setVisible(False)
        table.setRowCount(0)
        if panel_id in self._distribution_widgets:
            self._distribution_widgets[panel_id].clear_distribution()
        if panel_id in self._matrix_widgets:
            self._matrix_widgets[panel_id].clear_matrix()
        if panel_id in self._hand_strength_widgets:
            self._hand_strength_widgets[panel_id].clear_distribution()
        if panel_id in self._range_widgets:
            self._range_widgets[panel_id].set_matrix_clear()
        evidence_key = self.model.evidence_fingerprint()
        wants_evidence = evidence_key != self._evidence_key
        worker = _DashboardWorker(
            self.db,
            # The stack-depth check rides with the panel rather than costing a
            # second round trip: it is one grouped count, and only a
            # tournament study asks for it at all (#369). The evidence block
            # rides along the same way, and only when the population changed.
            lambda db: (
                self.model.execute_panel(db, panel_id),
                self.model.stack_depth_note(
                    db,
                    panel_id,
                    hero={COMPARISON_HERO: True, COMPARISON_FIELD: False}.get(
                        self.model.state.comparison,
                    ),
                ),
                format_evidence(self.model.evidence(db)) if wants_evidence else None,
                evidence_key,
            ),
            serial,
            fingerprint,
            self,
        )
        worker.finished_ok.connect(self._panel_done)
        worker.failed.connect(self._panel_failed)
        # Qt's own slot, not a lambda that calls back into this widget: a
        # queued signal arriving after the dashboard is destroyed does not
        # raise, it takes the process down. The list is pruned here, where
        # the widget is certainly alive.
        worker.finished.connect(worker.deleteLater)
        self._workers = [running for running in live_workers(self._workers) if running.isRunning()]
        self._workers.append(worker)
        worker.start()

    def _panel_done(self, payload: Any, serial: int, fingerprint: str) -> None:
        if serial != self._serial or fingerprint != self.model.fingerprint(self.model.state.active_panel):
            return
        panel_id = self.model.state.active_panel
        result, self._stack_note, evidence_text, evidence_key = payload
        self._results[fingerprint] = payload
        if evidence_text is not None:
            self._evidence_key = evidence_key
            self._evidence_text = evidence_text
            self.evidence_label.setText(evidence_text)
            self.evidence_label.setVisible(bool(evidence_text))
        self._render_result(panel_id, result)

    def _panel_failed(self, message: str, serial: int, fingerprint: str) -> None:
        if serial != self._serial or fingerprint != self.model.fingerprint(self.model.state.active_panel):
            return
        panel_id = self.model.state.active_panel
        status, table = self._pages[panel_id]
        table.setRowCount(0)
        if panel_id in self._distribution_widgets:
            self._distribution_widgets[panel_id].clear_distribution()
        if panel_id in self._matrix_widgets:
            self._matrix_widgets[panel_id].clear_matrix()
        if panel_id in self._hand_strength_widgets:
            self._hand_strength_widgets[panel_id].clear_distribution()
        if panel_id in self._range_widgets:
            self._range_widgets[panel_id].set_matrix_clear()
        self.stack_note_label.setVisible(False)
        self.sample_label.setText(_("Sample size unavailable"))
        self.coverage_label.setText(self._coverage_text(panel_coverage(phase="error")))
        status.setText(_("Panel unavailable: {message}").format(message=message))

    def refresh(self) -> None:
        self._serial += 1
        self.model.invalidate_cache()
        self._results.clear()
        # A refresh rewrites the population, so the block that describes it is
        # stale even when the next panel happens to be cached (#1060 review).
        self._evidence_key = None
        self.context_label.setText(self._context_text())
        self._render_cross_filters()
        self._load_active_panel()

    def _layout_catalogue(self) -> Any:
        if self._layout_registry is not None:
            return self._layout_registry
        from .localized_formats import get_format_locale  # noqa: PLC0415
        from .mixed_game_studies import study_explorer_registry  # noqa: PLC0415

        return study_explorer_registry(get_format_locale())

    def _save_layout(self) -> None:
        from .GuiStudyLayouts import save_layout_dialog  # noqa: PLC0415
        from .research_study_layouts import StudyLayoutStore, layout_from_model  # noqa: PLC0415

        try:
            name = self.model.study.title.replace("/", " ").replace("\\", " ")[:80]
            layout = layout_from_model(self.model, name, self._layout_charts)
            save_layout_dialog(layout, StudyLayoutStore(self._layout_catalogue()), self)
        except ValueError as exc:
            QMessageBox.warning(self, _("Study layouts"), str(exc))

    def _browse_layouts(self) -> None:
        from .GuiStudyLayouts import browse_layouts  # noqa: PLC0415

        browse_layouts(self, self._layout_catalogue(), self.conf, self.sql, self.main_window, self.db)

    def add_cross_filter(self, name: str, value: Any, label: str | None = None) -> CrossFilter:
        cross_filter = self.model.add_cross_filter(name, value, label)
        self._results.clear()
        self._render_cross_filters()
        self._load_active_panel()
        return cross_filter

    def remove_cross_filter(self, name: str) -> None:
        self.model.remove_cross_filter(name)
        self._results.clear()
        self._render_cross_filters()
        self._load_active_panel()

    def _render_cross_filters(self) -> None:
        self._sync_review_population()
        # Keep the label at index 0 and the stretch spacer at the end. Only
        # buttons created by this method occupy the slots between them.
        while self.filter_row.count() > 2:
            item = self.filter_row.takeAt(1)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for cross_filter in self.model.state.cross_filters:
            button = QPushButton(f"{cross_filter.label} ×")
            button.clicked.connect(lambda _checked=False, name=cross_filter.name: self.remove_cross_filter(name))
            self.filter_row.insertWidget(self.filter_row.count() - 1, button)

    def _sync_review_population(self) -> None:
        locked = self.model._review_population_locked and any(  # noqa: SLF001
            item.name == "hand_tag_any" for item in self.model.state.cross_filters
        )
        self.comparison_combo.setEnabled(not locked)
        if hasattr(self, "review_tag_button"):
            self.review_tag_button.setEnabled(not locked and self.model.state.comparison == COMPARISON_HERO)

    def _render_result(self, panel_id: str, result: Any) -> None:
        status, table = self._pages[panel_id]
        comparison = self.model.state.comparison
        side = comparison if comparison in (COMPARISON_HERO, COMPARISON_FIELD) else None
        coverage = panel_coverage(result, self.model.panel_minimum(), comparison=side)
        self.coverage_label.setText(self._coverage_text(coverage))
        self.stack_note_label.setText(self._stack_note or "")
        self.stack_note_label.setVisible(bool(self._stack_note))
        if panel_id in self._matrix_widgets:
            self._render_matrix(panel_id, result, status, table)
            return
        if panel_id in self._hand_strength_widgets:
            self._render_hand_strength(panel_id, result, status, table)
            return
        if panel_id in self._range_widgets:
            self._render_range(panel_id, result, status, table)
            return
        if panel_id in self._distribution_widgets:
            self._render_distribution(panel_id, result, status, table)
            return
        rows = self._rows(result)
        self._populate_result_table(table, rows, filter_columns=self._group_by(panel_id))
        sample = self._sample_text(result)
        self.sample_label.setText(sample)
        note = self._sample_notes(result, self.model.panel_minimum())
        status.setText(f"{sample}.{note} Double-click a grouped value to add a temporary cross-filter.")

    @staticmethod
    def _decision_threshold_text(sample: Any) -> str:
        if sample.state == "empty":
            return _("No opportunities.")
        if sample.state == "low":
            return _("Below the declared minimum ({minimum}).").format(minimum=sample.minimum)
        if sample.minimum:
            return _("Meets the declared minimum ({minimum}).").format(minimum=sample.minimum)
        return _("No minimum declared.")

    @staticmethod
    def _coverage_text(coverage: PanelCoverage) -> str:
        """Describe only current evidence, keeping counts and thresholds distinct."""
        phases = {
            "loading": _("Loading sample…"),
            "error": _("Sample unavailable. Refresh to retry."),
            "unavailable": _("Sample unavailable."),
            "stale": _("Sample is out of date. Refresh to measure it again."),
        }
        if coverage.state != "ready":
            return phases[coverage.state]
        lines = []
        for side in coverage.sides:
            sample = side.sample
            name = {"hero": _("Hero"), "field": _("Field")}.get(side.side, _("Selected population"))
            if sample.opportunities is None:
                lines.append(_("{side}: sample size unavailable.").format(side=name))
                continue
            count = sample.opportunities
            if side.unit == "hands":
                quantity = (_("{count} hand") if count == 1 else _("{count} hands")).format(count=count)
                state = _("Decision threshold not applied to hand counts.")
            else:
                quantity = (_("{count} decision") if count == 1 else _("{count} decisions")).format(count=count)
                state = GuiStudyDashboard._decision_threshold_text(sample)
            parts = [quantity, state]
            if side.distinct_hands is not None:
                parts.append((_("{count} distinct hand") if side.distinct_hands == 1
                              else _("{count} distinct hands")).format(count=side.distinct_hands))
            if sample.actions is not None and count > 0:
                parts.append(_("{actions} matching actions").format(actions=sample.actions))
            if sample.classified is not None and side.classification != "unknown":
                parts.append(_("{classified}/{total} classified · {unknown} unclassified").format(
                    classified=sample.classified, total=count, unknown=count - sample.classified,
                ))
            lines.append(_("{side}: {details}").format(side=name, details=" · ".join(parts)))
        return "\n".join(lines)

    def _render_distribution(
        self,
        panel_id: str,
        result: Any,
        status: QLabel,
        table: QTableWidget,
    ) -> None:
        """Render a real chart while keeping every exact grouped row visible."""
        group_by = self._group_by(panel_id)
        if len(group_by) != 1:
            status.setText("Distribution panels must group by exactly one dimension.")
            table.setRowCount(0)
            return
        dimension = group_by[0]
        chart = self._distribution_widgets[panel_id]
        label_map = POSITION_LABELS if dimension in {"position", "opponent_position"} else None
        if isinstance(result, DashboardComparison):
            hero = build_distribution(
                result.hero,
                dimension,
                min_sample=self.model.panel_minimum(),
                label_map=label_map,
            )
            field = build_distribution(
                result.field,
                dimension,
                min_sample=self.model.panel_minimum(),
                label_map=label_map,
            )
            chart.set_comparison(hero, field)
            rows = [{"side": "Hero", **row} for row in hero.as_rows()] + [
                {"side": "Field", **row} for row in field.as_rows()
            ]
            warnings = [
                f"{side}: {series.low_sample_warning}"
                for side, series in (("Hero", hero), ("Field", field))
                if series.total_opportunities and series.low_sample_warning
            ]
            percentage_is_distinct = hero.is_rate or field.is_rate
        else:
            series = build_distribution(
                result,
                dimension,
                min_sample=self.model.panel_minimum(),
                label_map=label_map,
            )
            chart.set_series(series)
            rows = series.as_rows()
            warnings = [series.low_sample_warning] if series.total_opportunities and series.low_sample_warning else []
            percentage_is_distinct = series.is_rate

        is_rate = percentage_is_distinct
        measure_column = "percentage" if is_rate else "share"
        display_columns = tuple(
            key
            for key in (
                "side",
                "label",
                "opportunities",
                "actions",
                measure_column,
            )
            if any(key in row for row in rows)
        )
        headers = {
            "label": self._column_label(dimension),
            "opportunities": "All decisions",
            "actions": "Matching actions",
            "percentage": "Action rate (%)",
            "share": "Decision share (%)",
        }
        self._populate_result_table(
            table,
            rows,
            filter_columns=(dimension,),
            display_columns=display_columns,
            header_labels=headers,
        )
        sample = self._sample_text(result)
        self.sample_label.setText(sample)
        note = self._sample_notes(result, self.model.panel_minimum(), include_low=False)
        warning_text = f" {' '.join(warnings)}" if warnings else ""
        status.setText(
            f"{warning_text}{note} Click a bar or double-click a data row to filter. "
            "The table keeps the exact numerator and denominator."
        )

    def _render_matrix(
        self,
        panel_id: str,
        result: Any,
        status: QLabel,
        table: QTableWidget,
    ) -> None:
        """Render a two-axis visual and keep all numeric cells in the fallback table."""
        group_by = self._group_by(panel_id)
        if len(group_by) != 2:
            status.setText("Matrix panels must group by exactly two dimensions.")
            table.setRowCount(0)
            return
        matrix = self._matrix_widgets[panel_id]
        if isinstance(result, DashboardComparison):
            hero = build_matrix(result.hero, group_by, min_sample=self.model.panel_minimum())
            field = build_matrix(result.field, group_by, min_sample=self.model.panel_minimum())
            matrix.set_comparison(hero, field)
            rows = [{"side": "Hero", **row} for row in hero.as_rows()] + [
                {"side": "Field", **row} for row in field.as_rows()
            ]
            low_sample = len(hero.low_sample_cells) + len(field.low_sample_cells)
        else:
            series = build_matrix(result, group_by, min_sample=self.model.panel_minimum())
            matrix.set_series(series)
            rows = series.as_rows()
            low_sample = len(series.low_sample_cells)

        metric_field = "frequency_bp" if any(row.get("frequency_bp") is not None for row in rows) else "value"
        units = {row.get("unit") for row in rows if row.get("unit") is not None}
        uniform_unit = next(iter(units)) if len(units) == 1 else None
        detail_fields = (
            *group_by,
            "side",
            metric_field,
            "opportunities",
            "actions",
            "sample_sufficient",
            "unit",
        )
        rows = [{key: row.get(key) for key in detail_fields if key in row} for row in rows]
        unit_labels = {"bp": "%", "cents": "¢", "count": "count", "bb": "BB", "bb/100": "BB/100"}
        metric_label = (
            "Frequency (%)"
            if metric_field == "frequency_bp"
            else f"Metric value ({unit_labels.get(uniform_unit, uniform_unit)})"
            if uniform_unit is not None
            else "Metric value"
        )
        display_columns = tuple(
            key
            for key in (
                *group_by,
                "side",
                metric_field,
                "opportunities",
                "actions",
                "sample_sufficient",
                *(() if uniform_unit is not None else ("unit",)),
            )
            if any(key in row for row in rows)
        )
        self._populate_result_table(
            table,
            rows,
            filter_columns=group_by,
            display_columns=display_columns,
            header_labels={
                metric_field: metric_label,
                "opportunities": "Decisions",
                "actions": "Actions",
                "sample_sufficient": "Sample status",
                "unit": "Unit",
            },
        )
        sample = self._sample_text(result)
        self.sample_label.setText(sample)
        warning = f" {low_sample} populated cells are below the minimum sample." if low_sample else ""
        status.setText(
            f"{sample}.{warning}{self._sample_notes(result, self.model.panel_minimum(), include_low=False)}"
            " Numeric labels include sample and numerator; click a cell to filter both axes."
        )

    def _distribution_bin_clicked(self, name: str, value: Any, label: str) -> None:
        self.add_cross_filter(name, value, f"{name.replace('_', ' ').title()}: {label}")

    def _matrix_cell_clicked(
        self,
        row_name: str,
        row_value: Any,
        column_name: str,
        column_value: Any,
        label: str,
    ) -> None:
        """Apply both axes in one refresh so the selected matchup stays atomic."""
        self._apply_filter_group(
            {row_name: row_value, column_name: column_value},
            expected_names=(row_name, column_name),
        )

    def _apply_filter_group(self, values: Mapping[str, Any], *, expected_names: tuple[str, ...]) -> None:
        """Apply all grouping dimensions together, or leave the study untouched."""
        if not expected_names or set(values) != set(expected_names) or any(value is None for value in values.values()):
            self.context_label.setText(
                "Unknown or unclassified values stay visible, but cannot create a partial filter."
            )
            return

        base_filters = self.model.state.base_filters
        for name, value in values.items():
            if name not in FILTERS:
                self.context_label.setText(f"Cannot filter unknown study dimension: {name}")
                return
            if name in base_filters and base_filters[name] != value:
                self.context_label.setText(f"Cannot filter {name}: it conflicts with the study population.")
                return

        for name, value in values.items():
            title = name.replace("_", " ").title()
            self.model.add_cross_filter(name, value, f"{title}: {value_label(name, value)}")
        self._results.clear()
        self._render_cross_filters()
        self._load_active_panel()

    def _hand_strength_dimension_changed(self, panel_id: str, dimension: str) -> None:
        try:
            self.model.set_panel_dimension(panel_id, dimension)
        except ValueError as exc:
            self.context_label.setText(f"Hand-state dimension error: {exc}")
            return
        self._results.clear()
        self._render_cross_filters()
        self._load_active_panel()

    def _render_hand_strength(
        self,
        panel_id: str,
        result: Any,
        status: QLabel,
        table: QTableWidget,
    ) -> None:
        from fpdb_3_legacy.research_hand_strength import build_hand_strength

        widget = self._hand_strength_widgets[panel_id]
        if isinstance(result, DashboardComparison):
            hero = build_hand_strength(result.hero)
            field = build_hand_strength(result.field)
            widget.set_distribution(hero, field)
            rows = [{"side": "Hero", **row} for row in hero.as_rows()] + [
                {"side": "Field", **row} for row in field.as_rows()
            ]
            warnings = [warning for warning in (hero.known_sample_warning, field.known_sample_warning) if warning]
            overlapping = hero.overlapping or field.overlapping
            notes = tuple(
                dict.fromkeys(
                    tuple(f"Hero: {note}" for note in hero.notes) + tuple(f"Field: {note}" for note in field.notes),
                ),
            )
        else:
            distribution = build_hand_strength(result)
            widget.set_distribution(distribution)
            rows = distribution.as_rows()
            warnings = [distribution.known_sample_warning] if distribution.known_sample_warning else []
            overlapping = distribution.overlapping
            notes = distribution.notes

        present = {key for row in rows for key in row}
        columns = [key for key in ("side", "category", "decisions", "share", "sample_sufficient") if key in present]
        table.setColumnCount(len(columns))
        table.setHorizontalHeaderLabels(
            ["Category share (%)" if column == "share" else self._column_label(column) for column in columns]
        )
        table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            filter_group = (
                {row["filter_name"]: row.get("filter_value")}
                if row.get("filter_name") and row.get("filter_value") is not None
                else {}
            )
            for column_index, column in enumerate(columns):
                value = row.get(column)
                if column == "sample_sufficient":
                    text = "Meets threshold" if value else "Low sample"
                else:
                    text = self._display(value, column, row)
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, filter_group)
                if isinstance(value, (int, float)):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    style_signed_measure(item, column, value, unit=row.get("unit"))
                table.setItem(row_index, column_index, item)
        table.resizeColumnsToContents()
        sample = self._sample_text(result)
        self.sample_label.setText(sample)
        dimension = self.model.panel(panel_id).dimension
        overlap = " Categories overlap; shares do not sum to 100%." if overlapping else ""
        warning_text = f" {' '.join(warnings)}" if warnings else ""
        notes_text = f" {'; '.join(notes)}" if notes else ""
        status.setText(
            f"{sample}.{warning_text}{overlap}{self._sample_notes(result, self.model.panel_minimum(), include_low=False)} "
            f"Dimension: {dimension}. Bars use classified decisions only; click a category to filter.{notes_text}",
        )

    def _render_range(
        self,
        panel_id: str,
        result: Any,
        status: QLabel,
        table: QTableWidget,
    ) -> None:
        """Render a starting-hand range with the shared 13x13 grid widget."""
        matrix = result.hero if isinstance(result, DashboardComparison) else result
        grid = self._range_widgets[panel_id]
        grid.set_matrix(matrix)
        rows = self._rows(result)
        present = {key for row in rows for key in row}
        columns = [
            key
            for key in (
                "side",
                "label",
                "opportunities",
                "hands",
                "actions",
                "frequency_bp",
                "realized_cents",
                "ev_adjusted_cents",
                "all_in_luck_cents",
                "sample_sufficient",
            )
            if key in present
        ]
        table.setColumnCount(len(columns))
        table.setHorizontalHeaderLabels(
            ["Starting hand" if column == "label" else self._column_label(column) for column in columns]
        )
        table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            filter_group = {"starting_hand": row.get("label")} if row.get("label") else {}
            for column_index, column in enumerate(columns):
                value = row.get(column)
                if column == "sample_sufficient":
                    text = "Meets threshold" if value else "Low sample"
                else:
                    text = self._display(value, column, row)
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, filter_group)
                if isinstance(value, (int, float)):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    style_signed_measure(item, column, value, unit=row.get("unit"))
                table.setItem(row_index, column_index, item)
        table.resizeColumnsToContents()
        sample = self._sample_text(result)
        self.sample_label.setText(sample)
        side_note = (
            " Grid shows Hero; use Hero only or Field only to inspect one side."
            if isinstance(result, DashboardComparison)
            else ""
        )
        note = self._sample_notes(result, self.model.panel_minimum(), include_low=False)
        status.setText(f"{sample}.{side_note}{note} Double-click a starting-hand row to add a filter.")

    def _hand_strength_category_clicked(self, name: str, value: Any, label: str) -> None:
        if not name:
            self.context_label.setText("This unclassified category has no safe query filter.")
            return
        self.add_cross_filter(name, value, f"{name.replace('_', ' ').title()}: {label}")

    def _range_cell_activated(self, panel_id: str, value: str) -> None:
        """Narrow the same study population as the range grid."""
        if not value:
            return
        self.add_cross_filter("starting_hand", value, f"Starting hand: {value}")

    def _row_double_clicked(self, item: QTableWidgetItem) -> None:
        group = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(group, dict) or not group:
            return
        panel_id = self.model.state.active_panel
        expected_names = (
            ("starting_hand",) if self.model.panel(panel_id).kind == "range_grid" else self._group_by(panel_id)
        )
        self._apply_filter_group(group, expected_names=expected_names)

    def _group_by(self, panel_id: str) -> tuple[str, ...]:
        return self.model.panel_query(panel_id).group_by

    @classmethod
    def _rows(cls, result: Any) -> list[dict[str, Any]]:
        if isinstance(result, DashboardComparison):
            return [{"side": "Hero", **row} for row in cls._single_rows(result.hero)] + [
                {"side": "Field", **row} for row in cls._single_rows(result.field)
            ]
        return cls._single_rows(result)

    @classmethod
    def _single_rows(cls, result: Any) -> list[dict[str, Any]]:
        if hasattr(result, "as_dicts"):
            return list(result.as_dicts())
        if hasattr(result, "every_cell"):
            return [cell.as_dict(total_opportunities=result.total_opportunities) for cell in result.every_cell()]
        if hasattr(result, "total") and hasattr(result.total, "as_dict"):
            rows = [row.as_dict() if hasattr(row, "as_dict") else dict(row) for row in result.rows]
            rows.append({"row": "total", **result.total.as_dict()})
            return rows
        if hasattr(result, "rows"):
            rows = result.rows
            return [row.as_dict() if hasattr(row, "as_dict") else dict(row) for row in rows]
        return []

    @staticmethod
    def _flatten_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Turn structured measures (notably rake breakdowns) into columns."""
        flattened = []
        for row in rows:
            flat = {}
            for key, value in row.items():
                if isinstance(value, Mapping):
                    flat.update({f"{key}.{part}": part_value for part, part_value in value.items()})
                else:
                    flat[key] = value
            flattened.append(flat)
        return flattened

    @classmethod
    def _result_columns(
        cls,
        rows: list[dict[str, Any]],
        *,
        preferred: tuple[str, ...] = (),
    ) -> list[str]:
        rows = cls._flatten_rows(rows)
        present = {key for row in rows for key in row}
        priority = (
            *preferred,
            "side",
            "label",
            "response",
            "metric_label",
            "opportunities",
            "actions",
            "frequency_bp",
            "percentage",
            "share",
            "value",
            "unit",
        )
        ordered = list(dict.fromkeys(key for key in priority if key in present))
        ordered.extend(sorted(present - set(ordered)))
        return ordered

    @classmethod
    def _populate_result_table(
        cls,
        table: QTableWidget,
        rows: list[dict[str, Any]],
        *,
        filter_columns: tuple[str, ...] = (),
        display_columns: tuple[str, ...] | None = None,
        header_labels: Mapping[str, str] | None = None,
    ) -> None:
        rows = cls._flatten_rows(rows)
        columns = (
            list(display_columns)
            if display_columns is not None
            else cls._result_columns(rows, preferred=filter_columns)
        )
        table.setSortingEnabled(False)
        table.setColumnCount(len(columns))
        labels = header_labels or {}
        table.setHorizontalHeaderLabels([labels.get(column, cls._column_label(column)) for column in columns])
        install_card_image_delegates(table, columns)
        table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            filter_values = {key: row.get(key) for key in filter_columns if key in row}
            for column_index, column in enumerate(columns):
                value = row.get(column)
                item = QTableWidgetItem(cls._display(value, column, row))
                if filter_values:
                    item.setData(Qt.ItemDataRole.UserRole, filter_values)
                if value is not None:
                    item.setToolTip(f"{cls._column_label(column)}: {cls._display(value, column, row, exact=True)}")
                if isinstance(value, (int, float)):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    style_signed_measure(item, column, value, unit=row.get("unit"))
                table.setItem(row_index, column_index, item)
        table.setSortingEnabled(True)
        table.resizeColumnsToContents()
        header_view = table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column_index, column in enumerate(columns):
            header = table.horizontalHeaderItem(column_index)
            if header is not None:
                header.setToolTip(labels.get(column, cls._column_label(column)))
                if table.columnWidth(column_index) > 240:
                    table.setColumnWidth(column_index, 240)
        # Keep the sizer alive with the header and reuse it on subsequent results.
        sizer = getattr(header_view, "_study_header_sizer", None)
        if sizer is None:
            sizer = _StudyHeaderSizer(header_view)
            header_view._study_header_sizer = sizer
        sizer.ensure_widths()

    @staticmethod
    def _column_label(column: str) -> str:
        labels = {
            "side": "Population",
            "opportunities": "Decisions",
            "actions": "Actions",
            "frequency_bp": "Frequency (%)",
            "percentage": "Response rate (%)",
            "share": "Decision share (%)",
            "metric_label": "Measure",
            "value": "Metric value",
            "coverage_bp": "Coverage (%)",
            "category": "Category",
            "decisions": "Decisions",
            "hands": "Hands",
            "sample_sufficient": "Sample status",
            "realized_cents": "Realized (¢)",
            "ev_adjusted_cents": "EV-adjusted (¢)",
            "all_in_luck_cents": "All-in luck (¢)",
            "bb_per_100": "Win rate (BB/100)",
            "ev_bb_per_100": "EV win rate (BB/100)",
            "starting_hand": "Starting hand",
            "hero_profit": "Hero profit (¢)",
            "playerProfit": "Player profit (¢)",
            "finalPot": "Final pot (¢)",
            "bigBlind": "Big blind (¢)",
        }
        if column in labels:
            return labels[column]
        if column in {"heroProfit", "playerProfit", "finalPot", "bigBlind"}:
            title = {
                "heroProfit": "Hero profit",
                "playerProfit": "Player profit",
                "finalPot": "Final pot",
                "bigBlind": "Big blind",
            }[column]
            return f"{title} (¢)"
        if column.startswith("rake."):
            detail = column.split(".", 1)[1].replace("_", " ").title()
            return f"Rake · {detail} (¢)"
        if column.endswith("_cents"):
            return f"{column.removesuffix('_cents').replace('_', ' ').title()} (¢)"
        return column.replace("_", " ").replace(".", " · ").title()

    @staticmethod
    def _hand_only(result: Any) -> bool:
        hands = getattr(result, "total_hands", None)
        return hasattr(result, "total_matches") and not (
            isinstance(hands, int) and not isinstance(hands, bool) and hands >= 0
        )

    @staticmethod
    def _sample_text(result: Any) -> str:
        if isinstance(result, DashboardComparison):
            return _("Hero: {hero} · Field: {field}").format(
                hero=GuiStudyDashboard._sample_text(result.hero),
                field=GuiStudyDashboard._sample_text(result.field),
            )
        sample = sample_status(result)
        if sample.opportunities is None:
            return _("Sample size unavailable")
        if sample.classified is not None and hasattr(result, "coverage_bp"):
            return _(
                "{classified}/{total} classified decisions "
                "({coverage}% coverage; {unclassified} without hand state)"
            ).format(
                classified=sample.classified,
                total=sample.opportunities,
                coverage=f"{result.coverage_bp / 100:.1f}",
                unclassified=sample.opportunities - sample.classified,
            )
        if hasattr(result, "total_matches"):
            hands = getattr(result, "total_hands", None)
            if isinstance(hands, int) and not isinstance(hands, bool) and hands >= 0:
                decisions = (_("{count} decision") if sample.opportunities == 1
                             else _("{count} decisions")).format(count=sample.opportunities)
                distinct = (_("{count} distinct hand") if hands == 1
                            else _("{count} distinct hands")).format(count=hands)
                return f"{decisions} · {distinct}"
            template = _("{count} matching hand") if sample.opportunities == 1 else _("{count} matching hands")
            return template.format(count=sample.opportunities)
        template = _("{count} decision") if sample.opportunities == 1 else _("{count} decisions")
        return template.format(count=sample.opportunities)

    @staticmethod
    def _sample_notes(result: Any, minimum: int, *, include_low: bool = True) -> str:
        """Describe each requested side using counts, independent of display text."""
        if isinstance(result, DashboardComparison):
            sides = [(_("Hero"), result.hero), (_("Field"), result.field)]
        else:
            sides = [("", result)]
        samples = [(side, value, sample_status(value, minimum)) for side, value in sides]
        if all(sample.state == "empty" for _, _, sample in samples):
            hands = all(GuiStudyDashboard._hand_only(value) for _, value, _ in samples)
            message = (_("No matching hands for this context.") if hands
                       else _("No matching decisions for this context."))
            return " " + message
        notes = []
        for side, value, sample in samples:
            message = ""
            hands = GuiStudyDashboard._hand_only(value)
            if sample.state == "unknown" and side:
                message = _("Sample size unavailable.")
            elif sample.state == "empty" and side:
                message = (_("No matching hands for this context.") if hands
                           else _("No matching decisions for this context."))
            elif sample.state == "low" and include_low and not hands:
                template = (_("Low sample: {count} decision (recommended minimum {minimum}).")
                            if sample.opportunities == 1
                            else _("Low sample: {count} decisions (recommended minimum {minimum})."))
                message = template.format(count=sample.opportunities, minimum=minimum)
            if sample.zero_actions and not hands:
                template = (_("0 matching actions in {count} decision.")
                            if sample.opportunities == 1 else _("0 matching actions in {count} decisions."))
                actions = template.format(count=sample.opportunities)
                message = f"{message} {actions}" if message else actions
            if message:
                notes.append(_("{side}: {message}").format(side=side, message=message) if side else message)
        return " " + " ".join(notes) if notes else ""

    @staticmethod
    def _display(value: Any, column: str = "", row: Mapping[str, Any] | None = None, *, exact: bool = False) -> str:
        if value is None:
            return "—"
        # A frequency without opportunities is undefined. Query rows retain the
        # action count in value, so formatting it as a percentage would imply 0%.
        if (row is not None and row.get("unit") == "bp" and row.get("opportunities") == 0
                and column in {"value", "metric_value", "frequency_bp"}):
            return "—"
        if isinstance(value, Mapping):
            return ", ".join(f"{key}: {item}" for key, item in value.items())
        if isinstance(value, bool):
            if column == "in_position":
                return "In position" if value else "Out of position"
            return "Yes" if value else "No"
        if isinstance(value, (int, float)):
            return GuiStudyDashboard._display_number(value, column, row or {}, exact=exact)
        return str(value)

    @staticmethod
    def _display_number(value: int | float, column: str, row: Mapping[str, Any], *, exact: bool) -> str:
        number = float(value)
        unit = row.get("unit")
        # Frequency query rows keep the numerator in value and the rate in
        # frequency_bp. Other bp metrics (such as sizing) already store bp in value.
        if column in {"value", "metric_value"} and unit == "bp" and row.get("frequency_bp") is not None:
            number = float(row["frequency_bp"])
        if column in {"position", "opponent_position", "opener_position", "defender_position", "in_position"}:
            return value_label(column, value)
        if column in {"frequency_bp", "coverage_bp"} or (column in {"value", "metric_value"} and unit == "bp"):
            return f"{number / 100:.2f}%" if exact else f"{number / 100:.1f}%"
        if column in {"percentage", "share"}:
            return f"{number:.2f}%" if exact else f"{number:.1f}%"
        if column in {"value", "metric_value"} and unit == "centi":
            return f"{number / 100:.2f}"
        is_cents = (
            column.endswith("_cents")
            or column.startswith("rake.")
            or (
                column in {"value", "total", "average", "profit", "heroProfit", "playerProfit", "finalPot", "bigBlind"}
                and (unit == "cents" or column in {"heroProfit", "playerProfit", "finalPot", "bigBlind"})
            )
        )
        if exact:
            formatted = f"{number:,.15g}" if isinstance(value, float) else f"{value:,}"
        else:
            formatted = f"{number:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else f"{value:,}"
        return f"{formatted} ¢" if is_cents else formatted


__all__ = ["GuiStudyDashboard"]
