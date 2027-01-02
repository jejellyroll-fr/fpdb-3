"""Qt chart widgets for Research sizing and response distributions (#362)."""

from __future__ import annotations

from collections.abc import Mapping
from math import ceil
from typing import Any

import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from .color_contrast import theme_ink
from .research_distributions import DistributionBin, DistributionSeries
from .responsive_layout import refresh_theme_inks, set_theme_ink
from .ring_stats.styles import apply_plot_theme, get_theme_palette


class DistributionChartWidget(QWidget):
    """A clickable, side-by-side bar chart with a textual exact-data fallback."""

    bin_clicked = Signal(str, object, str)

    def __init__(self, parent: QWidget | None = None, *, adaptive_labels: bool = False) -> None:
        super().__init__(parent)
        self._adaptive_labels = adaptive_labels
        self._bins: tuple[DistributionBin, ...] = ()
        self._hero: DistributionSeries | None = None
        self._field: DistributionSeries | None = None
        self._bar_items: list[pg.BarGraphItem] = []
        # Theme-derived inks, registered so refresh_theme can re-derive them (#1335).
        self._ink_sites: list[tuple[QLabel, str, str, bool]] = []

        palette = get_theme_palette()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        self.summary_label = QLabel("No distribution loaded")
        self.summary_label.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.summary_label, "muted_text")
        layout.addWidget(self.summary_label)
        self.plot = pg.PlotWidget()
        self.plot.setMinimumHeight(220)
        self.plot.setMaximumHeight(340)
        apply_plot_theme(self.plot, palette)
        self.plot.setLabel("left", "Percent")
        self.plot.showGrid(x=False, y=True, alpha=0.2)
        self.plot.scene().sigMouseClicked.connect(self._scene_clicked)
        layout.addWidget(self.plot)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override  # pylint: disable=invalid-name
        super().resizeEvent(event)
        if self._adaptive_labels and self._bins:
            self._set_axis_labels()

    def _set_axis_labels(self) -> None:
        labels = [item.label for item in self._bins]
        indices = list(range(len(labels)))
        if self._adaptive_labels and len(labels) > 1:
            # Reserve space for the left axis and plot margins. Keep the
            # endpoints and thin only the labels, leaving every bar active.
            width = max(1, self.width() - 85)
            label_width = max(self.plot.fontMetrics().horizontalAdvance(label) for label in labels) + 10
            stride = max(1, ceil(label_width * (len(labels) - 1) / width))
            indices = list(range(0, len(labels), stride))
            if indices[-1] != len(labels) - 1:
                if len(indices) > 1 and len(labels) - 1 - indices[-1] < stride:
                    indices.pop()
                indices.append(len(labels) - 1)
        self.plot.getAxis("bottom").setTicks([[(i, labels[i]) for i in indices]])

    def set_series(self, series: DistributionSeries) -> None:
        self._hero = series
        self._field = None
        self._bins = series.bins
        self._render()

    def set_comparison(self, hero: DistributionSeries, field: DistributionSeries) -> None:
        self._hero = hero
        self._field = field
        self._bins = self._comparison_bins(hero, field)
        self._render()

    def clear_distribution(self) -> None:
        self._hero = None
        self._field = None
        self._bins = ()
        self.plot.clear()
        self.summary_label.setText("No distribution loaded")

    def click_bin(self, index: int) -> None:
        """Activate a bar programmatically; useful for keyboard/UI tests too."""
        if 0 <= index < len(self._bins):
            item = self._bins[index]
            self.bin_clicked.emit(item.filter_name, item.filter_value, item.label)

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        """Follow a theme switch; apply_legacy_polish calls this (#1335).

        The bars are recoloured in place: drawing them again would reset the range
        the reader zoomed to.
        """
        refresh_theme_inks(self._ink_sites, colors)
        palette = colors or get_theme_palette()
        apply_plot_theme(self.plot, palette)
        if self._bins:
            for bars, color in zip(self._bar_items, self._series_colors(palette), strict=False):
                bars.setOpts(brush=pg.mkBrush(color=color), pen=pg.mkPen(color=color))
            self._describe(palette)

    @staticmethod
    def _series_colors(palette: Mapping[str, str]) -> tuple[str, str]:
        """The Hero (or only) bars' colour, then the Field bars'.

        Held to the text floor, since the legend writes both names in them: the light
        theme's raw accent is 2.19:1 on the plot, under what even a bar needs.
        """
        return theme_ink(palette, "accent"), theme_ink(palette, "graph_ev")

    def _render(self) -> None:
        self.plot.clear()
        self._bar_items = []
        if not self._bins:
            self.summary_label.setText("No distribution data for this context.")
            return

        palette = get_theme_palette()
        hero_color, field_color = self._series_colors(palette)
        labels = [item.label for item in self._bins]
        x = list(range(len(labels)))
        max_value = 0.0

        if self._field is None:
            values = [item.percentage for item in self._bins]
            bars = pg.BarGraphItem(
                x=x,
                height=values,
                width=0.68,
                brush=pg.mkBrush(color=hero_color),
                pen=pg.mkPen(color=hero_color),
                name="Value",
            )
            self.plot.addItem(bars)
            self._bar_items.append(bars)
            max_value = max(values, default=0.0)
        else:
            hero_by_label = {item.label: item for item in self._hero.bins} if self._hero else {}
            field_by_label = {item.label: item for item in self._field.bins}
            hero_values = [hero_by_label.get(item.label, _zero_bin(item)).percentage for item in self._bins]
            field_values = [field_by_label.get(item.label, _zero_bin(item)).percentage for item in self._bins]
            width = 0.34
            hero_bars = pg.BarGraphItem(
                x=[value - width / 2 for value in x],
                height=hero_values,
                width=width,
                brush=pg.mkBrush(color=hero_color),
                pen=pg.mkPen(color=hero_color),
                name="Hero",
            )
            field_bars = pg.BarGraphItem(
                x=[value + width / 2 for value in x],
                height=field_values,
                width=width,
                brush=pg.mkBrush(color=field_color),
                pen=pg.mkPen(color=field_color),
                name="Field",
            )
            self.plot.addItem(hero_bars)
            self.plot.addItem(field_bars)
            self._bar_items.extend((hero_bars, field_bars))
            max_value = max([*hero_values, *field_values], default=0.0)
        self._set_axis_labels()
        self.plot.setYRange(0, max(100.0, max_value * 1.15), padding=0)
        self._describe(palette)

    def _describe(self, palette: Mapping[str, str]) -> None:
        """Caption the chart, naming each population in the colour of its bars."""
        hero_color, field_color = self._series_colors(palette)
        if self._field is None:
            series = self._hero
            unit = series.chart_unit if series is not None else ""
            warning = f" — {series.low_sample_warning}" if series and series.low_sample_warning else ""
            self.summary_label.setText(f"{unit.capitalize()}{warning}")
        else:
            hero_warning = f" — {self._hero.low_sample_warning}" if self._hero and self._hero.low_sample_warning else ""
            field_warning = f" — {self._field.low_sample_warning}" if self._field and self._field.low_sample_warning else ""
            self.summary_label.setText(
                f"<span style='color:{hero_color}'>● Hero</span> &nbsp; "
                f"<span style='color:{field_color}'>● Field</span>"
                f"<br>{self._hero.chart_unit.capitalize() if self._hero else 'Distribution'}"
                f"{hero_warning}{field_warning}"
            )

    @staticmethod
    def _comparison_bins(hero: DistributionSeries, field: DistributionSeries) -> tuple[DistributionBin, ...]:
        """Use one x-axis even when one side has an unobserved category."""
        bins = list(hero.bins)
        seen = {item.label for item in bins}
        bins.extend(item for item in field.bins if item.label not in seen)
        return tuple(bins)

    def _scene_clicked(self, event: Any) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._bins:
            return
        point = self.plot.getViewBox().mapSceneToView(event.scenePos())
        index = int(round(point.x()))
        if 0 <= index < len(self._bins) and abs(point.x() - index) <= 0.55:
            self.click_bin(index)


def _zero_bin(template: DistributionBin) -> DistributionBin:
    return DistributionBin(
        key=template.key,
        label=template.label,
        opportunities=0,
        actions=0,
        value=None,
        unit=template.unit,
        frequency_bp=0 if template.frequency_bp is not None else None,
        share_bp=0,
        filter_name=template.filter_name,
        filter_value=template.filter_value,
    )


__all__ = ["DistributionChartWidget"]
