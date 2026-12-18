"""Every starting-hands cell's ink reads on the ground that cell paints (#1151).

The 13x13 grid is a heat map: the cell's ground carries the number (a red-to-green
gradient over the theme's sidebar), and until now the label's ink was one colour
for the whole grid -- the theme's ``text``. On ``light_blue`` that is ``#555555``,
which measures 2.9:1 on the red middle of the scale and 1.2:1 at its end, so the
cells that say the most were the hardest to read; on ``dark_teal`` the white ink
measures 1.2:1 on the accent end of the VPIP gradient. The audit counted 636
findings on this one widget.

The fix chooses the ink per cell from that cell's own ground, with
:func:`fpdb_3_legacy.color_contrast.readable_on`, which keeps the theme's ink
where it already reads and moves it toward black or white only where it does
not, aiming a margin above the floor so the pair survives antialiasing. What is
pinned here, measured on the pixels a grabbed grid really shows rather than on
the colours the code asked for:

* every cell of the grid clears WCAG's 4.5:1 text floor against its own ground,
  in both bundled themes, driven through the widget's real update paths -- both
  in the pair the cell's stylesheets declare (renderer-independent) and in the
  pair the grabbed pixels measure;
* every ground the widget can paint -- the whole gradient family, including the
  filtered-range views that interpolate the same colours -- clears it too;
* the ink is not one literal for the grid: the lightest and the darkest ground
  carry different inks, each clearing the floor.

The gradient's colours and the grid's geometry are not touched; this is the ink
only. No ground in either bundled theme is unpaintable: the best ink available
(black or white) reaches 4.58:1 on the worst ground of ``light_blue`` and 4.59:1
on the worst of ``dark_teal``, so the floor is reachable everywhere and the test
can hold every cell to it.
"""

from __future__ import annotations

import re

import numpy as np
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QGridLayout, QWidget

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.holdem_classes import grid_labels
from fpdb_3_legacy.ring_stats.styles import get_modern_qss, get_theme_palette
from fpdb_3_legacy.ring_stats.views.starting_hands_view import HoldemGridCell
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

#: The two themes every visual review compares (#950): one dark, one light, both shipped.
THEMES = ("dark_teal.xml", "light_blue.xml")

#: What a cell's label needs against the ground that cell paints: WCAG 1.4.3.
CONTRAST_MIN = color_contrast.TEXT_MIN

#: A colour must cover this many pixels to count as ink rather than antialiasing.
INK_PIXELS = 2


@pytest.fixture
def themed():
    """The application on each bundled theme in turn, put back as it was found.

    A theme is global -- :mod:`tests.helpers.qt_application_state` records what a
    switch writes -- so the restore is the fixture's, not this file's.
    """
    manager = ThemeManager()
    previous = manager.get_qt_material_theme()
    with application_state():
        try:
            yield manager
        finally:
            manager.set_qt_material_theme(previous, save=False)


def _hex(packed: int) -> str:
    return f"#{(packed >> 16) & 255:02x}{(packed >> 8) & 255:02x}{packed & 255:02x}"


def _measured_pair(image, label, root) -> tuple[float, str, str] | None:
    """The contrast the label's pixels really show: its ink against its own ground.

    The ground is the region's dominant colour; the ink is the colour that reads
    best against it among those covering at least ``INK_PIXELS`` pixels, so
    antialiasing cannot drag the measurement toward the ground. Both are read off
    the grab, not off the stylesheets, so a rule that fails to apply is caught.
    """
    frame = image.toImage().convertToFormat(QImage.Format.Format_RGB32)
    scale = image.devicePixelRatio()
    origin = label.mapTo(root, QPoint(0, 0))
    rect = label.contentsRect()
    left, top = round(origin.x() * scale), round(origin.y() * scale)
    width, height = round(rect.width() * scale), round(rect.height() * scale)
    if width < 2 or height < 2:
        return None
    crop = frame.copy(left, top, width, height)
    raw = np.frombuffer(crop.constBits(), dtype=np.uint8).reshape(crop.height(), crop.bytesPerLine() // 4, 4)
    rgb = raw[:, : crop.width(), 2::-1].astype(np.int32)
    packed = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
    colours, counts = np.unique(packed.ravel(), return_counts=True)
    if not len(colours):
        return None
    ground = _hex(int(colours[counts.argmax()]))
    best = None
    for colour, count in zip(colours, counts):
        if count < INK_PIXELS:
            continue
        ink = _hex(int(colour))
        ratio = color_contrast.contrast_ratio(ink, ground)
        if best is None or ratio > best[0]:
            best = (ratio, ink, ground)
    return best


def _declared_pair(cell: HoldemGridCell) -> tuple[float, str, str] | None:
    """The pair the cell's own stylesheets declare -- its ink on its ground -- and the ratio.

    Renderer-independent: the stylesheets are what the fix writes, so this pins the
    choice itself, while :func:`_measured_pair` pins what the cascade really paints.
    ``None`` when the label carries no ink of its own, which is the defect itself.
    """
    ink = re.search(r"color:\s*(#[0-9a-fA-F]{6})", cell.label.styleSheet())
    ground = re.search(r"background-color:\s*(#[0-9a-fA-F]{6})", cell.styleSheet())
    if ink is None or ground is None:
        return None
    first, second = ink.group(1), ground.group(1)
    return color_contrast.contrast_ratio(first, second), first, second


def _declared_failures(cells: dict[str, HoldemGridCell]) -> list[str]:
    """Every cell whose declared ink does not clear the floor on its declared ground."""
    failures = []
    for hand, cell in cells.items():
        pair = _declared_pair(cell)
        if pair is None:
            failures.append(f"{hand}: the label declares no ink of its own")
        elif pair[0] < CONTRAST_MIN:
            failures.append(f"{hand}: {pair[0]:.2f}:1 (ink {pair[1]} on ground {pair[2]})")
    return failures


def _grid(host_theme) -> tuple[QWidget, dict[str, HoldemGridCell]]:
    """The 169 cells in the stylesheet cascade the stats windows give them."""
    host = QWidget()
    host.setStyleSheet(get_modern_qss())  # what ModernStatsWidget applies to its window
    grid = QGridLayout(host)
    grid.setSpacing(1)
    cells: dict[str, HoldemGridCell] = {}
    for row, labels in enumerate(grid_labels()):
        for column, hand in enumerate(labels):
            cell = HoldemGridCell(hand)
            grid.addWidget(cell, row, column)
            cells[hand] = cell
    host.resize(780, 620)
    host.show()
    QApplication.processEvents()
    QApplication.processEvents()
    return host, cells


def _worst(host: QWidget, cells: dict[str, HoldemGridCell]) -> tuple[float, str, str, str]:
    """The weakest cell of the grid, as (ratio, hand, ink, ground), from its pixels."""
    image = host.grab()
    worst = None
    for hand, cell in cells.items():
        measured = _measured_pair(image, cell.label, host)
        if measured is None:
            continue
        ratio, ink, ground = measured
        if worst is None or ratio < worst[0]:
            worst = (ratio, hand, ink, ground)
    assert worst is not None, "no cell could be measured on the grabbed grid"
    return worst


def _sweep(host_theme) -> list[tuple[str, HoldemGridCell]]:
    """Every ground the widget can paint, through the setter both readings use.

    The filtered-range views interpolate the same family -- sidebar toward
    graph_up, graph_down or accent -- so sweeping it covers them too.
    """
    palette = get_theme_palette()

    def interpolate(first: str, second: str, factor: float) -> str:
        a = [int(first.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4)]
        b = [int(second.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4)]
        mixed = [int(x + factor * (y - x)) for x, y in zip(a, b)]
        return f"#{mixed[0]:02x}{mixed[1]:02x}{mixed[2]:02x}"

    grounds = [palette["sidebar"], palette["border"]]
    for target in ("graph_up", "graph_down", "accent"):
        for step in range(51):
            grounds.append(interpolate(palette["sidebar"], palette[target], step / 50))

    host = QWidget()
    host.setStyleSheet(get_modern_qss())
    grid = QGridLayout(host)
    grid.setSpacing(1)
    cells = []
    # Real hand labels, not digits: a one-character cell has too few pure-ink
    # pixels for the measurement to see the ink the style actually paints.
    labels = [hand for row in grid_labels() for hand in row]
    for index, ground in enumerate(grounds):
        cell = HoldemGridCell(labels[index % len(labels)])
        cell.set_color(ground)
        grid.addWidget(cell, index // 13, index % 13)
        cells.append((ground, cell))
    host.resize(780, 40 * (len(grounds) // 13 + 1))
    host.show()
    QApplication.processEvents()
    QApplication.processEvents()
    return host, cells


@pytest.mark.parametrize("theme", THEMES)
def test_every_cell_clears_the_floor_on_its_own_ground(themed, theme) -> None:
    """The grid the report draws, driven through its real update paths."""
    themed.set_qt_material_theme(theme, save=False)
    host, cells = _grid(themed)
    hands = list(cells)

    for index, hand in enumerate(hands):
        fraction = index / (len(hands) - 1)
        cells[hand].update_stats(n=100, profit=-20.0 + 40.0 * fraction, vpip=25.0, color_by="profit")
    QApplication.processEvents()
    ratio, hand, ink, ground = _worst(host, cells)
    assert ratio >= CONTRAST_MIN, (
        f"{theme}: the profit gradient's worst cell {hand} reads {ratio:.2f}:1 "
        f"(ink {ink} on its own ground {ground}), under the {CONTRAST_MIN}:1 floor"
    )
    declared = _declared_failures(cells)
    assert not declared, f"{theme}: profit gradient, declared pairs under the floor: {declared[:5]}"

    for index, hand in enumerate(hands):
        fraction = index / (len(hands) - 1)
        cells[hand].update_stats(n=100, profit=0.0, vpip=100.0 * fraction, color_by="vpip")
    QApplication.processEvents()
    ratio, hand, ink, ground = _worst(host, cells)
    assert ratio >= CONTRAST_MIN, (
        f"{theme}: the VPIP gradient's worst cell {hand} reads {ratio:.2f}:1 "
        f"(ink {ink} on its own ground {ground}), under the {CONTRAST_MIN}:1 floor"
    )
    declared = _declared_failures(cells)
    assert not declared, f"{theme}: VPIP gradient, declared pairs under the floor: {declared[:5]}"
    host.hide()


@pytest.mark.parametrize("theme", THEMES)
def test_every_ground_the_widget_can_paint_clears_the_floor(themed, theme) -> None:
    """The whole gradient family, not only the values one database happened to hold."""
    themed.set_qt_material_theme(theme, save=False)
    host, cells = _sweep(themed)
    image = host.grab()

    failures = []
    for ground, cell in cells:
        measured = _measured_pair(image, cell.label, host)
        if measured is None:
            continue
        ratio, ink, painted = measured
        if ratio < CONTRAST_MIN:
            failures.append(f"{ground} -> {ratio:.2f}:1 (ink {ink} on {painted})")
        pair = _declared_pair(cell)
        if pair is None:
            failures.append(f"{ground}: the label declares no ink of its own")
        elif pair[0] < CONTRAST_MIN:
            failures.append(f"{ground} -> declared {pair[0]:.2f}:1 (ink {pair[1]} on {pair[2]})")

    assert not failures, f"{theme}: {len(failures)} grounds under the floor, worst first: {sorted(failures)[:5]}"
    host.hide()


@pytest.mark.parametrize("theme", THEMES)
def test_the_ink_follows_the_ground_and_not_one_literal(themed, theme) -> None:
    """The defect was one ink for the grid; the lightest and darkest grounds differ."""
    themed.set_qt_material_theme(theme, save=False)
    host, cells = _sweep(themed)
    image = host.grab()
    palette = get_theme_palette()

    inks = {}
    for ground, cell in cells:
        measured = _measured_pair(image, cell.label, host)
        if measured is None:
            continue
        ratio, ink, _painted = measured
        assert ratio >= CONTRAST_MIN, f"{theme}: {ground} reads {ratio:.2f}:1 with ink {ink}"
        inks[ground] = ink

    lightest = max(inks, key=lambda ground: color_contrast.relative_luminance(ground))
    darkest = min(inks, key=lambda ground: color_contrast.relative_luminance(ground))
    assert inks[lightest] != inks[darkest], (
        f"{theme}: one ink ({inks[lightest]}) for grounds from {darkest} to {lightest}; "
        f"the theme's text is {palette['text']}"
    )
    host.hide()
