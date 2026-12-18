"""Every starting-hands cell's declared ink reads on the ground that cell paints (#1151).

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
not, aiming a margin above the floor so the pair survives antialiasing.

What is pinned here is the **declared pair**: the ink the cell's stylesheets
declare for its label, read back off the widgets, against the ground the cell's
stylesheet carries. That is a pure function of the theme files and the gradient
-- identical on every OS -- and it is the real guarantee: if the declared ink
clears the floor on every ground the widget can paint, the fix works everywhere.
It is pinned for

* every cell of the grid, driven through the widget's real update paths (profit
  and VPIP), in both bundled themes;
* every ground the widget can paint -- the whole gradient family, including the
  filtered-range views that interpolate the same colours;
* the ink not being one literal for the grid: the lightest and the darkest ground
  carry different inks, each clearing the floor.

Rendered pixels are a **diagnostic print only, never a gate**. How a font
rasterises a 10 px label differs per platform -- CI's ubuntu leg found no
pure-ink pixels where macOS finds plenty, and a pixel instrument then returns a
near-ground blend as the "ink" (measured 1.00:1) -- so any pass/fail that depends
on rendered glyph pixels fails on one OS and passes on another, which is worse
than no test. The gradient's colours and the grid's geometry are not touched;
this is the ink only. Over the gradient family below, no ground is unpaintable:
the best ink available (black or white) reaches 4.58:1 on the worst ground of
``light_blue`` and 4.59:1 on the worst of ``dark_teal``, so the floor is
reachable everywhere and the test can hold every cell to it.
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

#: The palette each bundled theme must be seen carrying. ``get_theme_palette()``
#: falls back to defaults when a theme does not apply, and a silent fallback would
#: measure the wrong theme while failing nothing, so the tests assert these first.
#: The values are the bundled theme files' own (dark_teal.xml, light_blue.xml).
THEME_PALETTE = {
    "dark_teal.xml": {"text": "#ffffff", "sidebar": "#2a2f33"},
    "light_blue.xml": {"text": "#555555", "sidebar": "#f4f4f4"},
}

#: What a cell's label needs against the ground that cell paints: WCAG 1.4.3.
CONTRAST_MIN = color_contrast.TEXT_MIN

#: A colour must cover this many pixels to count as ink in the diagnostic print.
INK_PIXELS = 2

COLOUR = re.compile(r"color:\s*(#[0-9a-fA-F]{6})")
GROUND = re.compile(r"background-color:\s*(#[0-9a-fA-F]{6})")
INK_RULE = re.compile(r"QLabel#handCellText\s*\{\s*color:\s*(#[0-9a-fA-F]{6})")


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


def _use_theme(manager: ThemeManager, theme: str) -> dict[str, str]:
    """Switch to ``theme`` and prove the palette read back is really that theme.

    ``get_theme_palette()`` silently falls back to defaults when a theme does not
    apply; asserting the palette makes that fallback fail loudly instead of
    measuring the wrong theme.
    """
    manager.set_qt_material_theme(theme, save=False)
    palette = get_theme_palette()
    for key, expected in THEME_PALETTE[theme].items():
        assert palette.get(key) == expected, (
            f"{theme}: the palette in force carries {key}={palette.get(key)!r}, not {expected!r}: "
            "the theme did not apply and every measurement would be of the wrong theme"
        )
    return palette


def _declared_ink(cell: HoldemGridCell) -> str | None:
    """The ink the cell's stylesheets declare for its label, wherever they carry it.

    The label's own stylesheet wins in Qt's cascade, so it is read first; the ink
    may instead live in a rule of the cell's stylesheet that targets the label
    (one write per repaint instead of two -- see :meth:`HoldemGridCell.set_color`).
    ``None`` when nothing declares an ink, which is the defect itself.
    """
    own = COLOUR.search(cell.label.styleSheet())
    if own is not None:
        return own.group(1)
    rule = INK_RULE.search(cell.styleSheet())
    return rule.group(1) if rule is not None else None


def _declared_pair(cell: HoldemGridCell) -> tuple[float, str, str] | None:
    """The pair the cell's stylesheets declare -- its ink on its ground -- and the ratio.

    Read back off the widgets, so it pins what the fix wrote rather than what the
    code meant to write. ``None`` when nothing declares an ink for the label.
    """
    ink = _declared_ink(cell)
    ground = GROUND.search(cell.styleSheet())
    if ink is None or ground is None:
        return None
    second = ground.group(1)
    return color_contrast.contrast_ratio(ink, second), ink, second


def _declared_pairs(cells: dict[str, HoldemGridCell]) -> dict[str, tuple[float, str, str]]:
    """Each cell's declared pair, keyed by hand, for the cells that declare one."""
    pairs = {}
    for hand, cell in cells.items():
        pair = _declared_pair(cell)
        if pair is not None:
            pairs[hand] = pair
    return pairs


def _check_declared(cells: dict[str, HoldemGridCell], theme: str, mode: str) -> None:
    """The gate: every cell's declared ink clears the floor on its declared ground.

    Read back off the widgets after the real update path ran, so it is a pure
    function of the theme files and the gradient -- identical on every OS, which
    a pixel measurement of rendered glyphs is not.
    """
    pairs = _declared_pairs(cells)
    missing = sorted(set(cells) - set(pairs))
    assert not missing, f"{theme}: {mode}: cells with no ink declared for the label: {missing[:5]}"
    failures = sorted(
        f"{hand}: {pair[0]:.2f}:1 (ink {pair[1]} on ground {pair[2]})"
        for hand, pair in pairs.items()
        if pair[0] < CONTRAST_MIN
    )
    assert not failures, (
        f"{theme}: {mode} gradient, {len(failures)} declared pairs under the {CONTRAST_MIN}:1 floor: {failures[:5]}"
    )
    grounds = {pair[2] for pair in pairs.values()}
    assert len(grounds) > 50, (
        f"{theme}: {mode} gradient painted only {len(grounds)} distinct grounds: "
        "update_stats has stopped colouring the cells"
    )


def _hex(packed: int) -> str:
    return f"#{(packed >> 16) & 255:02x}{(packed >> 8) & 255:02x}{packed & 255:02x}"


def _measured_pair(image, label, root) -> tuple[float, str, str] | None:
    """The contrast the label's pixels show, for the diagnostic print only.

    The ground is the region's dominant colour; the ink is the colour that reads
    best against it among those covering at least ``INK_PIXELS`` pixels. Never
    asserted: see the module docstring for why rendered glyph pixels cannot gate
    anything. Coordinates are clamped so a layout that differs per platform
    degrades to ``None`` rather than raising.
    """
    frame = image.toImage().convertToFormat(QImage.Format.Format_RGB32)
    scale = image.devicePixelRatio()
    origin = label.mapTo(root, QPoint(0, 0))
    rect = label.contentsRect()
    left = max(0, round(origin.x() * scale))
    top = max(0, round(origin.y() * scale))
    right = min(frame.width(), round((origin.x() + rect.width()) * scale))
    bottom = min(frame.height(), round((origin.y() + rect.height()) * scale))
    if right - left < 2 or bottom - top < 2:
        return None
    crop = frame.copy(left, top, right - left, bottom - top)
    raw = np.frombuffer(crop.constBits(), dtype=np.uint8).reshape(crop.height(), crop.bytesPerLine() // 4, 4)
    rgb = raw[:, : crop.width(), 2::-1].astype(np.int32)
    packed = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
    colours, counts = np.unique(packed.ravel(), return_counts=True)
    if colours.size == 0:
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


def _diagnostic(host: QWidget, items, theme: str, mode: str) -> None:
    """Print the worst rendered pair, for the record; asserts nothing."""
    image = host.grab()
    worst = None
    for name, cell in items:
        measured = _measured_pair(image, cell.label, host)
        if measured is None:
            continue
        if worst is None or measured[0] < worst[0]:
            worst = (measured[0], name, measured[1], measured[2])
    if worst is not None:
        print(
            f"[diagnostic] {theme} {mode}: worst rendered pair {worst[1]} {worst[0]:.2f}:1 "
            f"(ink {worst[2]} on {worst[3]}) -- printed, not asserted"
        )


def _grid() -> tuple[QWidget, dict[str, HoldemGridCell]]:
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


def _sweep(palette: dict[str, str]) -> tuple[QWidget, list[tuple[str, HoldemGridCell]]]:
    """Every ground the widget can paint, through the setter both readings use.

    The filtered-range views interpolate the same family -- sidebar toward
    graph_up, graph_down or accent -- so sweeping it covers them too.
    """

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
    _use_theme(themed, theme)
    host, cells = _grid()
    hands = list(cells)

    for index, hand in enumerate(hands):
        fraction = index / (len(hands) - 1)
        cells[hand].update_stats(n=100, profit=-20.0 + 40.0 * fraction, vpip=25.0, color_by="profit")
    QApplication.processEvents()
    _check_declared(cells, theme, "profit")
    _diagnostic(host, cells.items(), theme, "profit")

    for index, hand in enumerate(hands):
        fraction = index / (len(hands) - 1)
        cells[hand].update_stats(n=100, profit=0.0, vpip=100.0 * fraction, color_by="vpip")
    QApplication.processEvents()
    _check_declared(cells, theme, "vpip")
    _diagnostic(host, cells.items(), theme, "vpip")
    host.hide()


@pytest.mark.parametrize("theme", THEMES)
def test_every_ground_the_widget_can_paint_clears_the_floor(themed, theme) -> None:
    """The whole gradient family, not only the values one database happened to hold."""
    palette = _use_theme(themed, theme)
    host, cells = _sweep(palette)

    failures = []
    for ground, cell in cells:
        pair = _declared_pair(cell)
        if pair is None:
            failures.append(f"{ground}: no ink declared for the label")
            continue
        ratio, ink, declared_ground = pair
        if declared_ground != ground:
            failures.append(f"{ground}: set_color painted {declared_ground} instead")
        elif ratio < CONTRAST_MIN:
            failures.append(f"{ground} -> declared {ratio:.2f}:1 (ink {ink} on {declared_ground})")
    assert not failures, (
        f"{theme}: {len(failures)} grounds under the floor or mispainted, worst first: {sorted(failures)[:5]}"
    )
    _diagnostic(host, cells, theme, "sweep")
    host.hide()


@pytest.mark.parametrize("theme", THEMES)
def test_the_ink_follows_the_ground_and_not_one_literal(themed, theme) -> None:
    """The defect was one ink for the grid; the lightest and darkest grounds differ."""
    palette = _use_theme(themed, theme)
    host, cells = _sweep(palette)

    inks = {}
    for ground, cell in cells:
        pair = _declared_pair(cell)
        assert pair is not None, f"{theme}: {ground}: no ink declared for the label"
        ratio, ink, _declared_ground = pair
        assert ratio >= CONTRAST_MIN, f"{theme}: {ground} declares {ratio:.2f}:1 with ink {ink}"
        inks[ground] = ink

    lightest = max(inks, key=color_contrast.relative_luminance)
    darkest = min(inks, key=color_contrast.relative_luminance)
    assert inks[lightest] != inks[darkest], (
        f"{theme}: one ink ({inks[lightest]}) for grounds from {darkest} to {lightest}; "
        f"the theme's text is {palette['text']}"
    )
    host.hide()
