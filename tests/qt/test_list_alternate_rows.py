"""Every row of a list widget reads under every theme, whatever its state (#1151).

``ThemeManager.apply_legacy_polish`` alternates the rows of every item view, but the
application stylesheet only gave tables and trees an alternate ground. Lists fell back
to the system palette's: ``#989898`` on macOS in dark mode, where white text read
2.88:1 under ``dark_teal`` and ``#555555`` read 2.58:1 under ``light_blue``, and
``#f7f7f7`` offscreen, where ``dark_teal`` read 1.07:1. Every other panel name of the
study dashboard's rail was lost that way.

The selection is pinned with it: qt_material tints a selected row with 20 % of the
accent, so ``#555555`` on a tinted alternate row falls to 4.45:1 under ``light_blue``,
and its focused selection read 2.77:1 on every row.

Grounds are the dominant pixel of the row, a solid theme fill. Inks are sampled on
glyphs drawn large and bold on purpose: a small label rasterises as blends that differ
from one platform to the next, a 40-pixel stem holds the solid ink everywhere.
"""

from __future__ import annotations

import importlib.util
from collections import Counter
from pathlib import Path
from typing import NamedTuple
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QFont, QHoverEvent, QImage
from PySide6.QtWidgets import QApplication, QListView, QListWidget, QListWidgetItem, QWidget

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.filter_multiselect import MultiSelect, Option
from fpdb_3_legacy.ThemeManager import BUNDLED_THEMES_DIR, ThemeManager
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]

THEMES = ("dark_teal.xml", "light_blue.xml")
STATES = ("normal", "hover", "selected", "selected hover", "selected focus")

#: A theme that silently failed to apply would measure the wrong colours.
THEME_TEXT = {"dark_teal.xml": "#ffffff", "light_blue.xml": "#555555"}

#: A street heading is drawn small by its delegate: this much larger, its stems are solid ink.
ZOOM = 4


def _shipped_themes() -> list[str]:
    """The names of qt_material's themes and of fpdb's own, found without importing qt_material."""
    spec = importlib.util.find_spec("qt_material")
    assert spec is not None and spec.origin is not None
    stock = Path(spec.origin).parent / "themes"
    return sorted(path.name for folder in (stock, Path(BUNDLED_THEMES_DIR)) for path in folder.glob("*.xml"))


#: The two themes above get every test; the two that measure text get every theme fpdb ships.
every_shipped_theme = pytest.mark.parametrize(
    "palette", _shipped_themes(), indirect=True, ids=lambda theme: Path(theme).stem
)


class Row(NamedTuple):
    ground: str
    ink: str

    @property
    def ratio(self) -> float:
        return color_contrast.contrast_ratio(self.ink, self.ground)


@pytest.fixture(params=THEMES)
def palette(request, monkeypatch):
    """The palette of each theme in turn, applied the way ``fpdb.pyw::change_theme`` does.

    The manager is one object for the whole run: its theme is patched, so that it is put
    back, and so that a list of themes another file left in it does not matter here.
    """
    with application_state():
        manager = ThemeManager()
        monkeypatch.setattr(manager, "_qt_material_theme", request.param)
        assert manager._apply_theme_to_application(request.param)
        colors = manager.get_legacy_palette()
        expected = THEME_TEXT.get(request.param, colors["text"].lower())
        assert colors["text"].lower() == expected, "the theme asked for is not the one applied"
        yield colors


def _solid_font() -> QFont:
    font = QFont()
    font.setPixelSize(40)
    font.setBold(True)
    return font


def _fill(view: QListWidget) -> None:
    for _ in range(3):
        item = QListWidgetItem("HHHHHH")
        item.setFont(_solid_font())
        item.setSizeHint(QSize(300, 60))
        view.addItem(item)


def _show(window: QWidget, qtbot) -> None:
    """Show the window, then polish it: alternation is set on the views alive at that time."""
    window.show()
    qtbot.waitExposed(window)
    assert ThemeManager().apply_legacy_polish()


def _hover(view: QListView, position: QPointF | None) -> None:
    kind = QEvent.Type.HoverLeave if position is None else QEvent.Type.HoverMove
    point = QPointF(-1, -1) if position is None else position
    QApplication.sendEvent(view.viewport(), QHoverEvent(kind, point, point, QPointF(0, 0)))


def _row(view: QListView, row: int, state: str, qtbot, *, left: int = 4) -> Row:
    """Put one row in ``state`` and read its ground and ink off the pixels, from ``left`` on.

    A checkable row passes the width of its box: read with it, the box and the mark
    are contrasted colours that hide a text nobody can read.
    """
    index = view.model().index(row, 0)
    view.selectionModel().clear()
    view.clearFocus()
    _hover(view, None)
    if "selected" in state:
        view.setCurrentIndex(index)
    if "hover" in state:
        _hover(view, QPointF(view.visualRect(index).center()))
    if "focus" in state:
        view.activateWindow()
        view.setFocus()
        qtbot.waitUntil(view.hasFocus)
    QApplication.processEvents()

    image = view.viewport().grab().toImage()
    scale = image.devicePixelRatio()
    rect = view.visualRect(index).adjusted(left, 4, -4, -4)
    counts = Counter(
        image.pixelColor(x, y).name()
        for y in range(int(rect.top() * scale), int(rect.bottom() * scale))
        for x in range(int(rect.left() * scale), int(rect.right() * scale))
    )
    assert len(counts) > 1, f"row {row} painted no text: its ink is its ground ({counts})"
    (ground, _), (ink, _) = counts.most_common(2)
    return Row(ground, ink)


@pytest.fixture
def plain_list(palette, qtbot) -> QListWidget:
    view = QListWidget()
    qtbot.addWidget(view)
    _fill(view)
    view.resize(420, 320)
    _show(view, qtbot)
    assert view.alternatingRowColors(), "the polish no longer alternates lists: this test measures nothing"
    assert ThemeManager().get_legacy_palette() == palette, "the theme changed before the list was measured"
    return view


def test_the_alternate_ground_is_the_theme_s(plain_list, palette, qtbot) -> None:
    alternate = _row(plain_list, 1, "normal", qtbot)

    assert alternate.ground == palette["panel"].lower()
    assert alternate.ground != _row(plain_list, 0, "normal", qtbot).ground, "the rows no longer alternate"


@every_shipped_theme
def test_every_row_reads_in_every_state(plain_list, qtbot) -> None:
    failures = []
    for state in STATES:
        for row in (0, 1):
            seen = _row(plain_list, row, state, qtbot)
            if seen.ratio < color_contrast.TEXT_MIN:
                failures.append(f"{state}, row {row}: {seen.ink} on {seen.ground} is {seen.ratio:.2f}:1")
    assert not failures, "; ".join(failures)


@pytest.mark.parametrize("state", ["selected", "selected focus"])
def test_a_selected_row_is_told_apart(plain_list, palette, state, qtbot) -> None:
    for row in (0, 1):
        assert _row(plain_list, row, state, qtbot).ground == palette["selection"].lower()


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("active", [True, False], ids=["active window", "inactive window"])
def test_a_check_mark_shows_on_every_row(active, qtbot) -> None:
    """qt_material draws it in the accent, or in the window's colour on a selection: neither shows on ours."""
    view, other = QListWidget(), QWidget()
    qtbot.addWidget(view)
    qtbot.addWidget(other)
    for _ in range(3):
        item = QListWidgetItem("")
        item.setCheckState(Qt.CheckState.Checked)
        view.addItem(item)
    other.show()
    _show(view, qtbot)
    front = view if active else other
    front.activateWindow()
    qtbot.waitUntil(front.isActiveWindow)

    for selected in (False, True):
        for row in (0, 1):
            view.selectionModel().clear()
            if selected:
                view.setCurrentRow(row)
            QApplication.processEvents()
            image = view.viewport().grab().toImage()
            scale = image.devicePixelRatio()
            rect = view.visualRect(view.model().index(row, 0))
            # A band inside the box, clear of the row around it: its ground, and the middle of the
            # stroke. Only the stroke differs from the ground there, its blended edges less than it.
            counts = Counter(
                image.pixelColor(x, y).name()
                for y in range(int((rect.center().y() - 5) * scale), int((rect.center().y() + 5) * scale))
                for x in range(int((rect.left() + 10) * scale), int((rect.left() + 26) * scale))
            )
            ground = counts.most_common(1)[0][0]
            ratio, mark = max((color_contrast.contrast_ratio(colour, ground), colour) for colour in counts)
            assert ratio >= color_contrast.GRAPHIC_MIN, f"row {row}, {selected=}: {mark} on {ground} is {ratio:.2f}:1"


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", STATES)
def test_the_swc_console_keeps_its_own_dark_list(state, qtbot, tmp_path, monkeypatch) -> None:
    """Its sheet is dark whatever the theme, so none of the theme's list colours may show in it."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    from fpdb_3_legacy.capture.swc_poker_console import SwCPokerConsoleDialog

    console = SwCPokerConsoleDialog()
    qtbot.addWidget(console)
    _fill(console.lst_hands)
    _show(console, qtbot)

    for row in (0, 1):
        seen = _row(console.lst_hands, row, state, qtbot)
        assert color_contrast.relative_luminance(seen.ground) < 0.2, f"row {row} is painted {seen.ground}"
        assert seen.ratio >= color_contrast.TEXT_MIN, f"row {row}: {seen.ink} on {seen.ground} is {seen.ratio:.2f}:1"


@pytest.mark.parametrize("switched", [False, True], ids=["built under it", "switched to it"])
def test_the_filter_popup_list_follows_the_theme(palette, switched, qtbot) -> None:
    """The popup carries its own sheet: drawn from the system palette, half its rows were not the theme's."""
    manager = ThemeManager()
    theme = manager.get_qt_material_theme()
    if switched:
        assert manager._apply_theme_to_application(next(other for other in THEMES if other != theme))
    owner = MultiSelect()
    qtbot.addWidget(owner)
    owner.set_options([Option(str(number), "HHHHHH") for number in range(3)])
    for item in owner._items.values():
        item.setFont(_solid_font())
        item.setSizeHint(QSize(300, 60))
    popup = owner._popup
    popup.resize(420, 420)
    if switched:
        assert manager._apply_theme_to_application(theme)
    _show(popup, qtbot)

    failures = []
    for state in STATES:
        for row, ground in enumerate((palette["base"], palette["panel"])):
            seen = _row(popup.list, row, state, qtbot, left=44)
            expected = ground if state == "normal" else palette["selection"]
            if seen.ground != expected.lower() or seen.ratio < color_contrast.TEXT_MIN:
                failures.append(f"{state}, row {row}: {seen.ink} on {seen.ground} is {seen.ratio:.2f}:1")
    assert not failures, "; ".join(failures)


@pytest.mark.usefixtures("palette")
def test_the_replay_timeline_rows_keep_the_panel_s_ground(qtbot) -> None:
    """Its delegate draws the street headings in the muted ink, which the replayer picks for the panel."""
    from fpdb_3_legacy.replay_inspector import ReplayInspector, TimelineRow

    panel = "#102030"  # no theme's colour: whatever else shows under a heading came from elsewhere
    inspector = ReplayInspector()
    qtbot.addWidget(inspector)
    inspector.apply_theme(
        {
            "panel": panel,
            "border": "#405060",
            "text": "#ffffff",
            "muted": "#c0c0c0",
            "accent": "#ffffff",
            "accent_soft": "#203040",
        }
    )
    inspector.set_timeline([TimelineRow(index, "street", "Flop") for index in range(3)], current_index=2)
    inspector.resize(360, 760)
    _show(inspector, qtbot)

    timeline = inspector.timeline
    for row in (0, 1):
        index = timeline.model().index(row, 0)
        timeline.scrollTo(index)
        QApplication.processEvents()
        rect = timeline.visualRect(index)
        beside_the_text = rect.center() + QPoint(rect.width() // 4, 0)
        assert timeline.viewport().rect().contains(beside_the_text), f"row {row} is out of sight"
        position = timeline.viewport().mapTo(inspector, beside_the_text)
        image = inspector.grab().toImage()
        scale = image.devicePixelRatio()
        assert image.pixelColor(int(position.x() * scale), int(position.y() * scale)).name() == panel, f"row {row}"


@every_shipped_theme
@pytest.mark.usefixtures("palette")
def test_the_replay_timeline_headings_read(qtbot) -> None:
    """In the colours the replayer hands its panel, which are not all the theme's own."""
    from fpdb_3_legacy.GuiReplayer import GuiReplayer
    from fpdb_3_legacy.replay_inspector import ReplayInspector, TimelineRow

    inspector = ReplayInspector()
    qtbot.addWidget(inspector)
    replayer = MagicMock(inspector=inspector, _is_dark_color=GuiReplayer._is_dark_color)
    GuiReplayer._apply_replayer_style(replayer)
    inspector.set_timeline([TimelineRow(index, "street", "HHHHHH") for index in range(3)], current_index=2)
    inspector.resize(360, 760)
    _show(inspector, qtbot)

    timeline = inspector.timeline
    for row in (0, 1):
        index = timeline.model().index(row, 0)
        timeline.scrollTo(index)
        QApplication.processEvents()
        rect = timeline.visualRect(index)
        assert timeline.viewport().rect().contains(rect), f"row {row} is out of sight"
        rect.moveTopLeft(timeline.viewport().mapTo(inspector, rect.topLeft()))
        image = QImage(inspector.size() * ZOOM, QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(ZOOM)
        inspector.render(image, QPoint(0, 0))
        counts = Counter(
            image.pixelColor(x, y).name()
            for y in range(rect.top() * ZOOM, rect.bottom() * ZOOM)
            for x in range(rect.left() * ZOOM, rect.center().x() * ZOOM)
        )
        ground = counts.most_common(1)[0][0]
        ratio, ink = max((color_contrast.contrast_ratio(colour, ground), colour) for colour in counts)
        assert ground == inspector.theme["panel"].lower(), f"row {row} is painted {ground}"
        assert ratio >= color_contrast.TEXT_MIN, f"row {row}: {ink} on {ground} is {ratio:.2f}:1"
