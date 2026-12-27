"""The chip graphs of the tournament replayer: a small one in the inspector, a full one in a window (#1013).

Both plot a :class:`~fpdb_3_legacy.replay_chip_series.ChipSeries` (the hero's
stack, the table's average and its largest, hand after hand) with a dashed
cursor on the hand being replayed. A click on a curve asks for the hand under
it; whoever owns the replayer decides what to do with the request.
"""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.replay_chip_series import ChipSeries

BACKGROUND = "#14181d"
HERO_COLOR = "#22c55e"
AVERAGE_COLOR = "#3b82f6"
LARGEST_COLOR = "#8b949e"
CURSOR_COLOR = "#facc15"
MIN_OPACITY_PERCENT = 35  # below this the graph can no longer be read
MIN_WINDOW_SIZE = (520, 320)


def supports_window_opacity(platform_name: str) -> bool:
    """Whether a window of this Qt platform can be made translucent.

    Wayland compositors may ignore the request, so the control is not offered there.
    """
    return not platform_name.lower().startswith("wayland")


def _cursor() -> pg.InfiniteLine:
    return pg.InfiniteLine(
        angle=90, movable=False, pen=pg.mkPen(color=CURSOR_COLOR, width=1.5, style=Qt.PenStyle.DashLine)
    )


def _x_of_event(plot: pg.PlotWidget, event) -> float:
    """The x position, in hand numbers, of a mouse event of the plot's scene."""
    return float(plot.getPlotItem().vb.mapSceneToView(event.scenePos()).x())


class MiniChipGraph(QWidget):
    """The graph shown in the inspector: three curves, no axes, a click opens the full graph."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("inspectorMiniChipGraph")
        self.setMinimumHeight(110)
        self.setMaximumHeight(165)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._series: ChipSeries | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(2)
        title = QLabel(_("Table chip graph (click to expand)"))
        title.setObjectName("inspectorSection")
        layout.addWidget(title)
        self.plot = pg.PlotWidget()
        self.plot.setBackground(BACKGROUND)
        self.plot.showGrid(x=True, y=True, alpha=0.2)
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.hideButtons()
        self.plot.getPlotItem().setMenuEnabled(False)
        for axis in ("bottom", "left"):
            self.plot.getAxis(axis).setStyle(showValues=False)
        self.plot.getAxis("left").setWidth(6)
        self.plot.getAxis("bottom").setHeight(6)
        self.largest_curve = self.plot.plot(pen=pg.mkPen(color=LARGEST_COLOR, width=1.1))
        self.average_curve = self.plot.plot(pen=pg.mkPen(color=AVERAGE_COLOR, width=1.4))
        self.hero_curve = self.plot.plot(pen=pg.mkPen(color=HERO_COLOR, width=2.0))
        self.hand_cursor = _cursor()
        self.plot.addItem(self.hand_cursor, ignoreBounds=True)
        self.plot.scene().sigMouseClicked.connect(self._plot_clicked)
        layout.addWidget(self.plot, 1)
        self.setVisible(False)

    def _plot_clicked(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def mousePressEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def set_series(self, series: ChipSeries | None, active_hand_id: int | None = None) -> None:
        """Plot the curves; a tournament of a single hand has no progression to draw, so none is shown."""
        self._series = series
        if series is None or len(series) <= 1:
            self.setVisible(False)
            return
        numbers = list(series.hand_numbers)
        self.largest_curve.setData(numbers, list(series.max_stacks))
        self.average_curve.setData(numbers, list(series.avg_stacks))
        self.hero_curve.setData(numbers, list(series.hero_stacks))
        self.setVisible(True)
        self.set_active_hand(active_hand_id)

    def set_active_hand(self, hand_id: int | None) -> None:
        """Put the cursor on a hand; a hand the hero did not play leaves it where it was."""
        if self._series is None or hand_id is None:
            return
        number = self._series.number_for(hand_id)
        if number is not None:
            self.hand_cursor.setPos(number)


class _WrappingControls(QWidget):
    """Arrange controls using their Qt size hints and the available width."""

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.stack = QVBoxLayout(self)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.items: list[QWidget] = []
        self.rows: list[QHBoxLayout] = []
        self._columns: tuple[int, ...] = ()

    def add_control(self, widget: QWidget) -> None:
        widget.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self.items.append(widget)

    def reflow(self, width: int) -> None:
        rows: list[list[int]] = [[]]
        used = 0
        for index, widget in enumerate(self.items):
            widget.ensurePolished()
            size = max(widget.sizeHint().width(), widget.minimumSizeHint().width())
            widget.setMinimumWidth(size)
            if rows[-1] and used + 8 + size > width:
                rows.append([])
                used = 0
            rows[-1].append(index)
            used += size + (8 if len(rows[-1]) > 1 else 0)
        signature = tuple(len(row) for row in rows)
        if signature == self._columns:
            return
        self._columns = signature
        for row_layout in self.rows:
            for widget in self.items:
                row_layout.removeWidget(widget)
            self.stack.removeItem(row_layout)
            row_layout.deleteLater()
        self.rows = []
        for row in rows:
            row_layout = QHBoxLayout()
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            for index in row:
                row_layout.addWidget(self.items[index])
            row_layout.addStretch()
            self.stack.addLayout(row_layout)
            self.rows.append(row_layout)
        self.updateGeometry()


class ChipGraphWindow(QWidget):  # pylint: disable=too-many-instance-attributes
    """The full graph, in a window of its own: zoomable, with a legend and a toggle per curve."""

    hand_requested = Signal(int)  # the id of the hand under a click

    def __init__(self, series: ChipSeries, parent: QWidget | None = None) -> None:  # noqa: PLR0915
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(_("Tournament chip graph — %s") % series.hero)
        self.setMinimumSize(*MIN_WINDOW_SIZE)
        self.resize(1100, 640)
        self.series = series
        self._unlocked_constraints: tuple[QSize, QSize] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        hint = QLabel(_("Click a point to jump the replayer to that hand. Drag or scroll to zoom."))
        hint.setObjectName("chipGraphHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.options = self._build_options()
        layout.addWidget(self.options)

        self.plot = pg.PlotWidget()
        self.plot.setBackground(BACKGROUND)
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setLabel("bottom", _("Hand #"))
        self.plot.setLabel("left", _("Chips"))
        self.plot.setMinimumSize(120, 100)
        self._peak = max(max(series.max_stacks), max(series.hero_stacks), 1.0)
        self._last_x = max(series.hand_numbers[-1], 2)
        self.view = self.plot.getViewBox()
        self.view.setLimits(xMin=1, xMax=self._last_x, yMin=0, yMax=self._peak * 1.15)
        self.reset_zoom()
        legend = self.plot.addLegend(offset=(12, 12))
        legend.setBrush(pg.mkBrush("#1c2229"))
        legend.setPen(pg.mkPen("#3b4450"))
        numbers = list(series.hand_numbers)
        self.largest_curve = self.plot.plot(
            numbers,
            list(series.max_stacks),
            pen=pg.mkPen(color=LARGEST_COLOR, width=1.6),
            name=_("Table largest (peak: %s)") % format_number(max(series.max_stacks), 0),
        )
        self.average_curve = self.plot.plot(
            numbers,
            list(series.avg_stacks),
            pen=pg.mkPen(color=AVERAGE_COLOR, width=2.0),
            name=_("Table average (last: %s)") % format_number(series.avg_stacks[-1], 0),
        )
        self.hero_curve = self.plot.plot(
            numbers,
            list(series.hero_stacks),
            pen=pg.mkPen(color=HERO_COLOR, width=2.8),
            name=_("%(hero)s (last: %(last)s, peak: %(peak)s)")
            % {
                "hero": series.hero,
                "last": format_number(series.hero_stacks[-1], 0),
                "peak": format_number(max(series.hero_stacks), 0),
            },
        )
        self.hand_cursor = _cursor()
        self.plot.addItem(self.hand_cursor, ignoreBounds=True)
        layout.addWidget(self.plot, 1)

        self.controls = _WrappingControls()
        for label, curve in (
            (_("Largest stack (table)"), self.largest_curve),
            (_("Average stack (table)"), self.average_curve),
            (series.hero, self.hero_curve),
        ):
            box = QCheckBox(label)
            box.setChecked(True)
            box.toggled.connect(curve.setVisible)
            self.controls.add_control(box)
        reset = QPushButton(_("Reset zoom"))
        reset.clicked.connect(self.reset_zoom)
        self.controls.add_control(reset)
        layout.addWidget(self.controls)
        self.hover_label = QLabel("")
        self.hover_label.setWordWrap(True)
        self.hover_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.hover_label)
        self._reflow_controls()

        self.plot.scene().sigMouseMoved.connect(self._hovered)
        self.plot.scene().sigMouseClicked.connect(self._clicked)

    def _reflow_controls(self) -> None:
        layout = self.layout()
        if layout is None:
            raise RuntimeError("Graph layout is not initialized")
        margins = layout.contentsMargins()
        width = self.contentsRect().width() - margins.left() - margins.right()
        self.options.reflow(width)
        self.controls.reflow(width)

    def resizeEvent(self, event) -> None:  # pylint: disable=invalid-name  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "controls"):
            self._reflow_controls()

    def _build_options(self) -> _WrappingControls:
        options = _WrappingControls()
        self.pin_box = QCheckBox(_("Pin on top"))
        self.pin_box.setToolTip(_("Keep the graph above the replayer, to click on it while the replayer is behind"))
        self.pin_box.toggled.connect(self.set_pinned)
        options.add_control(self.pin_box)
        self.lock_box = QCheckBox(_("Lock size"))
        self.lock_box.setToolTip(_("Keep the window at its current size"))
        self.lock_box.toggled.connect(self.set_size_locked)
        options.add_control(self.lock_box)
        if supports_window_opacity(QGuiApplication.platformName()):
            self.opacity_controls = QWidget()
            opacity_layout = QHBoxLayout(self.opacity_controls)
            opacity_layout.setContentsMargins(0, 0, 0, 0)
            self.opacity_caption = QLabel(_("Opacity:"))
            self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
            self.opacity_caption.setBuddy(self.opacity_slider)
            self.opacity_slider.setAccessibleName(_("Opacity:"))
            self.opacity_slider.setRange(MIN_OPACITY_PERCENT, 100)
            self.opacity_slider.setValue(100)
            self.opacity_slider.setToolTip(_("Opacity of the graph window"))
            self.opacity_label = QLabel("100%")
            self.opacity_label.setMinimumWidth(self.opacity_label.sizeHint().width())
            self.opacity_slider.valueChanged.connect(self.set_opacity_percent)
            for widget in (self.opacity_caption, self.opacity_slider, self.opacity_label):
                opacity_layout.addWidget(widget)
            options.add_control(self.opacity_controls)
        return options

    def set_pinned(self, pinned: bool) -> None:
        """Keep the window above the others, or release it; its place and size stay."""
        geometry = self.geometry()
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, pinned)  # Qt hides the window to apply it
        self.setGeometry(geometry)
        if was_visible:
            self.show()

    def set_size_locked(self, locked: bool) -> None:
        """Fix the window at its current size, or give back the freedom to resize it."""
        if locked and self._unlocked_constraints is None:
            self._unlocked_constraints = (self.minimumSize(), self.maximumSize())
            self.setFixedSize(self.size())
        elif not locked and self._unlocked_constraints is not None:
            minimum, maximum = self._unlocked_constraints
            self.setMinimumSize(minimum)
            self.setMaximumSize(maximum)
            self._unlocked_constraints = None

    def set_opacity_percent(self, percent: int) -> None:
        """Make the window translucent, from 35 % to fully opaque."""
        percent = max(MIN_OPACITY_PERCENT, min(100, percent))
        self.setWindowOpacity(percent / 100)
        if hasattr(self, "opacity_slider"):
            if self.opacity_slider.value() != percent:
                self.opacity_slider.setValue(percent)
            self.opacity_label.setText(f"{percent}%")

    def reset_zoom(self) -> None:
        """Show the whole tournament."""
        self.view.setRange(xRange=(1, self._last_x), yRange=(0, self._peak * 1.06), padding=0)

    def set_active_hand(self, hand_id: int | None) -> None:
        """Put the cursor on the hand being replayed; a hand the hero did not play leaves it where it was."""
        if hand_id is None:
            return
        number = self.series.number_for(hand_id)
        if number is not None:
            self.hand_cursor.setPos(number)

    def _hand_under(self, event_or_pos) -> int | None:
        scene_pos = event_or_pos.scenePos() if hasattr(event_or_pos, "scenePos") else event_or_pos
        if not self.plot.sceneBoundingRect().contains(scene_pos):
            return None
        return self.series.hand_id_at(self.view.mapSceneToView(scene_pos).x())

    def _hovered(self, scene_pos) -> None:
        hand_id = self._hand_under(scene_pos)
        if hand_id is None:
            self.hover_label.setText("")
            return
        number = self.series.number_for(hand_id)
        index = self.series.hand_ids.index(hand_id)
        self.hover_label.setText(
            _("Hand #%(number)s: %(stack)s")
            % {"number": number, "stack": format_number(self.series.hero_stacks[index], 0)}
        )

    def _clicked(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hand_id = self._hand_under(event)
        if hand_id is not None:
            self.hand_requested.emit(hand_id)
