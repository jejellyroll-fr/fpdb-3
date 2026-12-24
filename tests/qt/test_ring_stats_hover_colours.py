"""Ring Player Stats: its tabs, hovered headers, and hovered or pressed buttons read (#1151).

The report's own stylesheet put white on the accent, 1.23:1 on ``dark_teal``. It sits on
the tabs, below the application's, so its rules are the ones painted: everything here
reads pixels, with both stylesheets applied.

No view of the tabs has a button of its own today. The rule reaches those of the dialogs
opened over them, such as the error box, so a plain button stands for them here.
"""

from __future__ import annotations

from collections import Counter

import pytest
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QHoverEvent, QImage, QMouseEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.ring_stats.base import ModernStatsWidget
from tests.helpers.qt_application_state import application_state
from tests.qt.test_report_table_colours import _ring_stats
from tests.qt.test_table_cell_colours import THEMES, Cell, _apply, _show

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]

#: Large glyphs, whose stems hold the solid ink on every platform.
LARGE = "QHeaderView::section, QPushButton, QTabBar::tab { font-size: 40px; }"


@pytest.fixture(params=THEMES)
def palette(request, monkeypatch):
    with application_state():
        yield _apply(request.param, monkeypatch)


def _enlarge(tabs: ModernStatsWidget) -> None:
    """After the window is shown: showing it installs the report's stylesheet again."""
    tabs.setStyleSheet(tabs.styleSheet() + LARGE)
    QApplication.processEvents()


def _read(image: QImage, rect: QRect) -> Cell:
    scale = image.devicePixelRatio()
    counts = Counter(
        image.pixelColor(x, y).name()
        for y in range(int(rect.top() * scale), int(rect.bottom() * scale))
        for x in range(int(rect.left() * scale), int(rect.right() * scale))
    )
    (ground, _), (ink, _) = counts.most_common(2)
    return Cell(ground, ink)


@pytest.mark.parametrize("table", ["summary_table", "hand_table"])
def test_a_hovered_header_reads(qtbot, palette, table) -> None:
    tabs, view, _column = _ring_stats(qtbot, table)
    tabs.resize(1100, 760)
    _show(tabs, qtbot)
    _enlarge(tabs)  # type: ignore[arg-type]
    header = view.horizontalHeader()
    section = QRect(header.sectionViewportPosition(0), 0, header.sectionSize(0), header.height()).adjusted(4, 4, -4, -4)

    plain = _read(header.viewport().grab().toImage(), section)
    at = QPointF(section.center())
    QApplication.sendEvent(header, QHoverEvent(QEvent.Type.HoverMove, at, at, QPointF(-1, -1)))
    QApplication.processEvents()
    hovered = _read(header.viewport().grab().toImage(), section)

    assert hovered.ground == palette["accent"].lower() != plain.ground, "the header is not painted hovered"
    for cell in (plain, hovered):
        assert cell.ratio >= color_contrast.TEXT_MIN, str(cell)


@pytest.mark.parametrize("state", ["hover", "hover pressed", "pressed", "hover focus", "focus pressed"])
def test_a_hovered_or_pressed_button_reads(qtbot, palette, state) -> None:
    tabs, page = ModernStatsWidget(), QWidget()
    qtbot.addWidget(tabs)
    elsewhere, button = QLineEdit(), QPushButton("HHHH")
    layout = QVBoxLayout(page)
    layout.addWidget(elsewhere)
    layout.addWidget(button)
    tabs.addTab(page, "page")
    tabs.resize(700, 400)
    _show(tabs, qtbot)
    _enlarge(tabs)

    (button if "focus" in state else elsewhere).setFocus()
    # Said and not acted: a pointer left there by the last test sends no event of its own.
    # A button shows itself hovered when it is under the pointer and has seen it move.
    hovered = "hover" in state
    button.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, hovered)
    if hovered:
        at, nothing = QPointF(button.rect().center()), Qt.MouseButton.NoButton
        move = QMouseEvent(
            QEvent.Type.MouseMove, at, button.mapToGlobal(at), nothing, nothing, Qt.KeyboardModifier.NoModifier
        )
        QApplication.sendEvent(button, move)
    button.setDown("pressed" in state)
    QApplication.processEvents()
    cell = _read(button.grab().toImage(), button.rect().adjusted(6, 6, -6, -6))

    assert cell.ground == palette["accent_hover" if "pressed" in state else "accent"].lower(), str(cell)
    assert cell.ratio >= color_contrast.TEXT_MIN, str(cell)


@pytest.mark.parametrize("hovered", [False, True], ids=["plain", "hovered"])
@pytest.mark.parametrize("selected", [False, True], ids=["other", "selected"])
def test_a_tab_reads_and_the_selected_one_is_underlined(qtbot, palette, selected, hovered) -> None:
    """The label was the raw accent, 1.93:1 on ``light_blue``; so was the line under it."""
    tabs = ModernStatsWidget()
    qtbot.addWidget(tabs)
    for _tab in range(2):
        tabs.addTab(QWidget(), "HHHH")
    tabs.resize(900, 400)
    _show(tabs, qtbot)
    _enlarge(tabs)
    tabs.setCurrentIndex(0 if selected else 1)

    bar = tabs.tabBar()
    bar.clearFocus()
    tab = bar.tabRect(0)
    at, away = QPointF(tab.center()), QPointF(-1, -1)
    # Left first: the bar holds the hovered tab as a rectangle, and the pointer may rest on
    # one measured before the text was enlarged.
    QApplication.sendEvent(bar, QHoverEvent(QEvent.Type.HoverLeave, away, away, at))
    if hovered:
        QApplication.sendEvent(bar, QHoverEvent(QEvent.Type.HoverEnter, at, QPointF(bar.mapToGlobal(at)), away))
    QApplication.processEvents()
    image = bar.grab().toImage()
    cell = _read(image, tab.adjusted(8, 4, -8, -6))

    if not selected:
        assert cell.ink == palette["text" if hovered else "muted_text"].lower(), f"not the state asked for: {cell}"
    assert cell.ratio >= color_contrast.TEXT_MIN, str(cell)
    if selected:
        # The last row of the tab.
        scale = image.devicePixelRatio()
        line = image.pixelColor(int(tab.center().x() * scale), int((tab.bottom() + 1) * scale) - 1).name()
        underline = Cell(cell.ground, line)
        assert underline.ratio >= color_contrast.GRAPHIC_MIN, f"underline {underline}"
