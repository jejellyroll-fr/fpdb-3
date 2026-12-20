"""The applied-filter chips read whatever appearance the operating system has (#1385).

The chips, the fixed one naming the hero and the bar's own actions took their ground from
``palette(base)``, the system's palette, while their ink followed fpdb's theme. The two
agree only when fpdb and the system are both dark or both light: a dark theme on a light
system drew white on white, and a light theme on a dark system ``#555555`` on ``#171717``.

So every shipped theme is measured here under both appearances, on the pixels painted.
"""

from __future__ import annotations

import importlib.util
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.active_filter_bar import ActiveFilterBar
from fpdb_3_legacy.filter_chips import Chip
from fpdb_3_legacy.ThemeManager import BUNDLED_THEMES_DIR, ThemeManager
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]

#: What the system's palette gives a field under each appearance: ground, edge, as measured
#: on macOS. The offscreen plugin has one light palette whatever the colour scheme asked
#: for, so a dark system has to be handed to it.
SYSTEM_FIELDS = {
    Qt.ColorScheme.Light: ("#ffffff", "#a9a9a9"),
    Qt.ColorScheme.Dark: ("#171717", "#242424"),
}

#: The bar's drawn parts: a removable chip, the fixed one, and an action of the report.
PARTS = ("filterChip", "filterChipFixed", "filterBarAction")

#: Drawn this much larger, the stems of the label are whole pixels of its ink: at 1:1 a
#: thin glyph is antialiased and measures under the colour it is written in.
ZOOM = 4

#: Logical pixels left out at the sides, and at the top and bottom, of a part: its margin and
#: border, and at the sides the whole of a rounded corner, whose arc would pass for ink.
SIDES, ENDS = 14, 5


def _shipped_themes() -> list[str]:
    """The names of qt_material's themes and of fpdb's own, found without importing qt_material."""
    spec = importlib.util.find_spec("qt_material")
    assert spec is not None and spec.origin is not None
    stock = Path(spec.origin).parent / "themes"
    return sorted(path.name for folder in (stock, Path(BUNDLED_THEMES_DIR)) for path in folder.glob("*.xml"))


@pytest.fixture
def system(request: pytest.FixtureRequest) -> Iterator[Qt.ColorScheme]:
    """The operating system in the appearance asked for, put back as it was found."""
    scheme: Qt.ColorScheme = request.param
    with application_state():
        hints = QApplication.styleHints()
        try:
            hints.setColorScheme(scheme)
            palette = QApplication.palette()
            base, mid = SYSTEM_FIELDS[scheme]
            palette.setColor(QPalette.ColorRole.Base, QColor(base))
            palette.setColor(QPalette.ColorRole.Mid, QColor(mid))
            QApplication.setPalette(palette)
            yield scheme
        finally:
            hints.unsetColorScheme()


@pytest.fixture
def manager(system: Qt.ColorScheme) -> Iterator[ThemeManager]:
    """The theme manager, put back on its theme before the application is."""
    del system  # only its order matters: the theme is applied over the system's palette
    themes = ThemeManager()
    previous = themes.get_qt_material_theme()
    try:
        yield themes
    finally:
        themes.set_qt_material_theme(previous, save=False)


def _bar(qtbot) -> ActiveFilterBar:
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_chips([Chip("hero", "HERO MMM", removable=False), Chip("games", "Games: HHH MMM")])
    chips_bar.add_action("Export HHH MMM", "", lambda: None)
    chips_bar.resize(900, 80)
    chips_bar.show()
    QApplication.processEvents()
    return chips_bar


def _part(chips_bar: ActiveFilterBar, name: str) -> QWidget:
    part = chips_bar.findChild(QWidget, name)
    assert part is not None and part.isVisible(), f"the bar shows no {name}"
    return part


def _painted(part: QWidget) -> tuple[str, str]:
    """The ink and the ground of ``part``, read from its own pixels.

    The ground is the colour most of it is painted with, and the ink the one that stands
    out most from it inside the border.
    """
    image = QImage(part.size() * ZOOM, QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(ZOOM)
    image.fill(QColor("#ff00ff"))  # nothing of the part is transparent inside its border
    part.render(image, QPoint(0, 0))
    inside = QRect(QPoint(0, 0), image.size()).adjusted(SIDES * ZOOM, ENDS * ZOOM, -SIDES * ZOOM, -ENDS * ZOOM)
    cropped = image.copy(inside)
    pixels = memoryview(cropped.constBits()).cast("B").cast("I")  # one 0xffRRGGBB each
    colours = Counter({f"#{value & 0xFFFFFF:06x}": count for value, count in Counter(pixels).items()})
    ground = colours.most_common(1)[0][0]
    ink = max(colours, key=lambda colour: color_contrast.contrast_ratio(colour, ground))
    return ink, ground


def _point_at(part: QWidget) -> None:
    part.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)


def _leave(part: QWidget) -> None:
    part.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)


@pytest.mark.parametrize("system", SYSTEM_FIELDS, indirect=True, ids=lambda scheme: f"{scheme.name.lower()}-system")
@pytest.mark.parametrize("theme", _shipped_themes(), ids=lambda theme: Path(theme).stem)
def test_the_chips_read_on_either_system(qtbot, manager: ThemeManager, theme: str) -> None:
    """4.5:1 on every part of the bar, at rest, pointed at, pressed and focused."""
    assert manager.set_qt_material_theme(theme, save=False), f"{theme} was not applied"
    chips_bar = _bar(qtbot)

    failures = []

    def measure(name: str, state: str) -> None:
        ink, ground = _painted(_part(chips_bar, name))
        ratio = color_contrast.contrast_ratio(ink, ground)
        if ratio < color_contrast.TEXT_MIN:
            failures.append(f"{name} {state}: {ink} on {ground} is {ratio:.2f}:1")

    for name in PARTS:
        part = _part(chips_bar, name)
        measure(name, "at rest")
        _point_at(part)
        measure(name, "pointed at")
        _leave(part)
        if isinstance(part, QToolButton):  # the fixed chip is a label: no press, no focus
            part.setDown(True)
            measure(name, "pressed")
            part.setDown(False)
            chips_bar.activateWindow()
            part.setFocus(Qt.FocusReason.TabFocusReason)
            qtbot.waitUntil(part.hasFocus)
            measure(name, "focused")

    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("system", SYSTEM_FIELDS, indirect=True, ids=lambda scheme: f"{scheme.name.lower()}-system")
@pytest.mark.parametrize("theme", ("dark_teal.xml", "light_blue.xml"))
def test_the_chips_are_painted_with_the_theme(qtbot, manager: ThemeManager, theme: str) -> None:
    """The ground is the theme's own field, lighter or darker when pointed at, never the system's."""
    assert manager.set_qt_material_theme(theme, save=False)
    palette = manager.get_legacy_palette()
    chips_bar = _bar(qtbot)

    for name in PARTS:
        assert _painted(_part(chips_bar, name)) == (palette["text"], palette["input"]), name
    for name in ("filterChip", "filterBarAction"):
        part = _part(chips_bar, name)
        _point_at(part)
        assert _painted(part) == (palette["text"], palette["input_hover"]), f"{name} pointed at"
        _leave(part)
