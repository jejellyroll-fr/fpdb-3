"""Table cells paint the colours the code gives them, and selected rows read, under every theme (#1151).

qt_material's ``QTableView::item { color: ...; border-color: ... }`` rule replaces the
foreground and the background of an item when it is painted. The gains and losses of the
Research and Study tables, the heat of their matrices and the action colours of the
replayer's history were declared for years and never drawn: the earlier tests read
``item.foreground()``, which is what the code asked for and not what the screen shows.
Everything here reads pixels.

The fixed colours were not fit to be shown either: ``#68d391`` is 1.37:1 on the alternate
rows of ``light_blue``. So each colour is checked against the ground it is painted on.

Grounds are the dominant pixel of a cell, a solid fill. Inks are sampled on glyphs drawn
large and bold on purpose: a small label rasterises as blends that differ from one
platform to the next, a 40-pixel stem holds the solid ink everywhere.
"""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace
from typing import NamedTuple

import pytest
from PySide6.QtCore import QEvent, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QHoverEvent, QImage
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.analytics_query import QueryRow
from fpdb_3_legacy.cell_colors import TONE_ROLE, install_cell_colors, set_tone
from fpdb_3_legacy.GuiDrillDown import SIDE_DRILL_COLUMNS, SourceHandsPane, style_signed_measure
from fpdb_3_legacy.GuiResearchMatrices import MatrixHeatmapWidget
from fpdb_3_legacy.GuiResearchViews import MoneyWidget
from fpdb_3_legacy.replay_history import ACTION, ACTION_STYLES, ReplayHistoryEntry
from fpdb_3_legacy.replay_history_dialog import ReplayHistoryDialog
from fpdb_3_legacy.research_matrices import build_matrix
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]

THEMES = ("dark_teal.xml", "light_blue.xml")

#: A theme that silently failed to apply would measure the wrong colours.
THEME_TEXT = {"dark_teal.xml": "#ffffff", "light_blue.xml": "#555555"}


class Cell(NamedTuple):
    ground: str
    ink: str

    @property
    def ratio(self) -> float:
        return color_contrast.contrast_ratio(self.ink, self.ground)

    def __str__(self) -> str:
        return f"{self.ink} on {self.ground} is {self.ratio:.2f}:1"


def _apply(theme: str, monkeypatch) -> dict[str, str]:
    manager = ThemeManager()
    monkeypatch.setattr(manager, "_qt_material_theme", theme)
    assert manager._apply_theme_to_application(theme)
    colors = manager.get_legacy_palette()
    assert colors["text"].lower() == THEME_TEXT[theme], "the theme asked for is not the one applied"
    return colors


@pytest.fixture(params=THEMES)
def palette(request, monkeypatch):
    """The palette of each theme in turn, applied the way ``fpdb.pyw::change_theme`` does."""
    with application_state():
        yield _apply(request.param, monkeypatch)


def _solid_font() -> QFont:
    font = QFont()
    font.setPixelSize(40)
    font.setBold(True)
    return font


def _show(window: QWidget, qtbot) -> None:
    """Show the window, then polish it: alternation is set on the views alive at that time."""
    window.show()
    qtbot.waitExposed(window)
    assert ThemeManager().apply_legacy_polish()


def _enlarge(table: QTableWidget, width: int = 260, height: int = 60) -> None:
    """Large glyphs in every cell: see the module's note on sampling."""
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            if (item := table.item(row, column)) is not None:
                item.setFont(_solid_font())
        table.setRowHeight(row, height)
    for column in range(table.columnCount()):
        table.setColumnWidth(column, width)


def _hover(view: QAbstractItemView, position: QPointF | None) -> None:
    kind = QEvent.Type.HoverLeave if position is None else QEvent.Type.HoverMove
    point = QPointF(-1, -1) if position is None else position
    QApplication.sendEvent(view.viewport(), QHoverEvent(kind, point, point, QPointF(0, 0)))


def _pixels(view: QAbstractItemView, index, *, left: int = 4, ratio: float | None = None) -> Counter[str]:
    if ratio is None:
        image = view.viewport().grab().toImage()
    else:
        image = QImage(view.viewport().size() * ratio, QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(ratio)
        view.viewport().render(image)
    scale = image.devicePixelRatio()
    rect = view.visualRect(index).adjusted(left, 4, -4, -4).intersected(view.viewport().rect())
    return Counter(
        image.pixelColor(x, y).name()
        for y in range(int(rect.top() * scale), int(rect.bottom() * scale))
        for x in range(int(rect.left() * scale), int(rect.right() * scale))
    )


def _cell(
    view: QAbstractItemView, row: int, column: int = 0, state: str = "normal", *, ratio: float | None = None
) -> Cell:
    """Put one cell in ``state`` and read its ground and ink off the pixels."""
    index = view.model().index(row, column)
    view.selectionModel().clear()
    view.clearFocus()
    _hover(view, None)
    view.scrollTo(index)
    if "selected" in state:
        view.setCurrentIndex(index)
    if "hover" in state:
        _hover(view, QPointF(view.visualRect(index).center()))
    if "focus" in state:
        view.activateWindow()
        view.setFocus()
        assert view.hasFocus()
    QApplication.processEvents()
    counts = _pixels(view, index, ratio=ratio)
    assert len(counts) > 1, f"row {row}, column {column} painted no text: {counts}"
    (ground, _), (ink, _) = counts.most_common(2)
    return Cell(ground, ink)


def _is_gain(color: str) -> bool:
    red, green, _blue = color_contrast.rgb(color)
    return green > red + 20


def _is_loss(color: str) -> bool:
    red, green, blue = color_contrast.rgb(color)
    return red > green + 20 and red > blue + 20


# -- gains and losses ---------------------------------------------------------


def _drill_pane(qtbot) -> tuple[QWidget, QTableWidget, int]:
    pane = SourceHandsPane(object())
    qtbot.addWidget(pane)
    page = SimpleNamespace(
        rows=[
            {column.key: ((-1) ** (row // 2) * 77 if column.key == "playerProfit" else 77) for column in SIDE_DRILL_COLUMNS}
            for row in range(4)
        ],
        page_note="",
        card_coverage_note="",
        has_previous=False,
        has_more=False,
    )
    pane._page_done(page, pane._serial)
    return pane, pane.table, [column.key for column in SIDE_DRILL_COLUMNS].index("playerProfit")


def _money_widget(qtbot) -> tuple[QWidget, QTableWidget, int]:
    def entry(cents: int) -> SimpleNamespace:
        return SimpleNamespace(
            group={}, opportunities=7, hands=7, realized_cents=cents, ev_adjusted_cents=cents,
            all_in_luck_cents=cents, bb_per_100=1.0, ev_bb_per_100=1.0,
        )

    widget = MoneyWidget()
    qtbot.addWidget(widget)
    widget.set_report(SimpleNamespace(total=entry(77), rows=[entry(77), entry(77), entry(-77), entry(-77)], notes=[]))
    return widget, widget.table, [key for key, _heading in MoneyWidget.COLUMNS].index("realized")


def _differences_page(qtbot, tmp_path) -> tuple[QWidget, QTableWidget, int]:
    from fpdb_3_legacy.GuiStudyDifferences import GuiStudyDifferences
    from fpdb_3_legacy.research_differences import DifferenceReport, DifferenceRow
    from fpdb_3_legacy.research_studies import builtin_studies

    page = GuiStudyDifferences(registry=builtin_studies(), db=object(), state_path=tmp_path / "history.json")
    qtbot.addWidget(page)
    # The page sorts by score, highest first: the order here is the order shown.
    rows = tuple(
        DifferenceRow(
            candidate_id="c", study_id="s", panel_id="p", spot="spot", context="context", hero_value_bp=5000,
            field_value_bp=4000, gap_bp=gap, hero_sample=40, field_sample=100, score=100 - number, unit="frequency",
            context_filters={}, cross_filters={}, focus_filters={},
        )
        for number, gap in enumerate((1300, 1300, -1300, -1300))
    )
    page._render_report(DifferenceReport(rows=rows, candidates_evaluated=4, panels_executed=1, low_sample_groups=0))
    return page, page.table, 4


@pytest.fixture(params=["drill-down", "money", "differences"])
def results(request, palette, qtbot, tmp_path):
    """A table of the application with two gains then two losses, on a plain and an alternate row each."""
    if request.param == "drill-down":
        window, table, column = _drill_pane(qtbot)
    elif request.param == "money":
        window, table, column = _money_widget(qtbot)
    else:
        window, table, column = _differences_page(qtbot, tmp_path)
    window.resize(1100, 640)
    _enlarge(table)
    _show(window, qtbot)
    assert table.alternatingRowColors()
    assert ThemeManager().get_legacy_palette() == palette, "the window changed the theme it is measured under"
    yield table, column  # not returned: the window must outlive the test


@pytest.mark.parametrize("state", ["normal", "hover"])
def test_gains_and_losses_are_painted_and_read(results, state) -> None:
    table, column = results
    cells = [_cell(table, row, column, state) for row in range(4)]

    if state == "normal":
        assert cells[0].ground != cells[1].ground, "the rows no longer alternate"
    for cell in cells[:2]:
        assert _is_gain(cell.ink), f"a gain is painted {cell}"
    for cell in cells[2:]:
        assert _is_loss(cell.ink), f"a loss is painted {cell}"
    assert not [str(cell) for cell in cells if cell.ratio < color_contrast.TEXT_MIN]


@pytest.mark.parametrize("state", ["selected", "selected hover", "selected focus"])
def test_a_selected_result_takes_the_selection_s_ink(results, palette, state) -> None:
    table, column = results
    for row in (0, 3):
        cell = _cell(table, row, column, state)
        assert cell == (palette["selection"].lower(), palette["highlighted_text"].lower()), str(cell)


def test_a_result_follows_a_live_theme_switch(qtbot, monkeypatch) -> None:
    """The table is filled once: the colours cannot be the ones of the day it was filled."""
    with application_state():
        _apply("dark_teal.xml", monkeypatch)
        window, table, column = _drill_pane(qtbot)
        window.resize(1100, 640)
        _enlarge(table)
        _show(window, qtbot)
        dark = [_cell(table, row, column) for row in range(4)]
        _apply("light_blue.xml", monkeypatch)
        light = [_cell(table, row, column) for row in range(4)]

    for before, after in zip(dark, light, strict=True):
        assert before.ink != after.ink
        assert after.ratio >= color_contrast.TEXT_MIN, str(after)
    assert _is_gain(light[0].ink) and _is_loss(light[3].ink)


def test_an_amount_that_cannot_be_lost_keeps_the_text_colour(palette, qtbot) -> None:
    """The size of the blinds and of the pot are amounts too, not results."""
    window, table, _column = _drill_pane(qtbot)
    window.resize(1100, 640)
    _enlarge(table)
    _show(window, qtbot)
    keys = [column.key for column in SIDE_DRILL_COLUMNS]

    for key in ("bigBlind", "finalPot"):
        assert _cell(table, 0, keys.index(key)).ink == palette["text"].lower(), key


@pytest.mark.parametrize(
    ("key", "unit", "metric", "toned"),
    [
        ("value", "cents", None, True),
        ("value", "cents", "total_profit", True),
        ("comparison_value", "cents", "all_in_ev", True),
        ("realized_cents", None, None, True),
        ("value", "bp", None, False),
        # The unit is the row's: its counts are not money.
        ("opportunities", "cents", None, False),
        ("hands", "cents", None, False),
        # Money that is neither won nor lost, under its own name or in a measure column.
        ("rake_cents", None, None, False),
        ("rake.attributed", "cents", None, False),
        ("value", "cents", "average_pot", False),
        ("comparison_value", "cents", "average_pot", False),
        ("value", "cents", "total_rake", False),
        ("comparison_value", "cents", "total_rake", False),
    ],
)
def test_only_results_are_toned(key, unit, metric, toned) -> None:
    item = QTableWidgetItem("77")
    style_signed_measure(item, key, 77, unit=unit, metric=metric)
    assert (item.data(TONE_ROLE) is not None) is toned


def test_the_delegate_draws_text_where_a_plain_cell_does(palette, qtbot) -> None:
    """In the same ink, so that only the place can differ: two inks do not blend alike on every platform."""
    texts = ("12,345 ¢", "H 84% · F 20%\nΔ +64 pp", "a text much too long for the width of its column")
    table = QTableWidget(len(texts), 2)
    qtbot.addWidget(table)
    install_cell_colors(table)
    for row, text in enumerate(texts):
        side = Qt.AlignmentFlag.AlignHCenter if row == 1 else Qt.AlignmentFlag.AlignRight
        for column in (0, 1):
            item = QTableWidgetItem(text)
            item.setTextAlignment(side | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(row, column, item)
            table.setColumnWidth(column, 160)
        # The second cell goes through the delegate's own painting, the first through Qt's.
        table.item(row, 1).setForeground(QColor(palette["text"]))
        table.setRowHeight(row, 54)
    table.resize(420, 320)
    _show(table, qtbot)

    image = table.viewport().grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    for row in range(len(texts)):
        plain, painted = (
            image.copy(table.visualItemRect(table.item(row, column)).adjusted(1, 1, -2, -2)) for column in (0, 1)
        )
        assert _inked(plain), f"row {row} painted nothing"
        moved = _inked(plain) ^ _inked(painted)
        assert plain == painted, f"row {row}: {len(moved)} pixels are not where the plain text has them"


def _inked(image: QImage) -> set[tuple[int, int]]:
    """The pixels that are not the ground, which the first corner shows."""
    ground = image.pixelColor(0, 0)
    return {
        (x, y) for y in range(image.height()) for x in range(image.width()) if image.pixelColor(x, y) != ground
    }


# -- the heat of a matrix -----------------------------------------------------


def _series(rows: list[tuple[int, int, int]]):
    """A matrix of frequencies in basis points, over 100 decisions a cell."""
    return build_matrix(
        SimpleNamespace(
            rows=[
                QueryRow({"position": row, "opponent_position": column}, 100, bp // 100, bp // 100, "bp", bp)
                for row, column, bp in rows
            ],
            compiled=SimpleNamespace(metric="opportunities"),
        ),
        ("position", "opponent_position"),
    )


def _matrix(qtbot, fill) -> MatrixHeatmapWidget:
    """The widget and not its table, which would not outlive it."""
    widget = MatrixHeatmapWidget()
    qtbot.addWidget(widget)
    fill(widget)
    widget.resize(1200, 620)
    # Two lines to a cell: tall rows, so that both are drawn whole.
    _enlarge(widget.table, 500, 150)
    _show(widget, qtbot)
    return widget


def _saturation(color: str) -> int:
    return max(color_contrast.rgb(color)) - min(color_contrast.rgb(color))


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", ["normal", "hover"])
def test_a_heatmap_s_cells_are_heated_and_read(state, qtbot) -> None:
    widget = _matrix(qtbot, lambda widget: widget.set_series(_series([(0, 1, 500), (0, 2, 3500), (1, 1, 6500), (1, 2, 9500)])))
    cells = [_cell(widget.table, row, column, state) for row in (0, 1) for column in (0, 1)]

    heats = [_saturation(cell.ground) for cell in cells]
    assert heats == sorted(set(heats)), f"the heat does not grow with the value: {cells}"
    assert heats[-1] - heats[0] > 20, f"the heat is not visible: {cells}"
    assert not [str(cell) for cell in cells if cell.ratio < color_contrast.TEXT_MIN]


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", ["normal", "hover"])
def test_a_comparison_s_gaps_are_heated_and_read(state, qtbot) -> None:
    hero = [(0, 1, 8400), (0, 2, 2000), (1, 1, 5000), (1, 2, 4500)]
    field = [(0, 1, 2000), (0, 2, 8400), (1, 1, 4500), (1, 2, 5000)]
    widget = _matrix(qtbot, lambda widget: widget.set_comparison(_series(hero), _series(field)))
    gain, loss, small_gain, small_loss = (_cell(widget.table, row, column, state) for row in (0, 1) for column in (0, 1))

    assert _is_gain(gain.ground) and _is_gain(small_gain.ground), f"{gain}; {small_gain}"
    assert _is_loss(loss.ground) and _is_loss(small_loss.ground), f"{loss}; {small_loss}"
    assert _saturation(gain.ground) > _saturation(small_gain.ground)
    assert not [str(cell) for cell in (gain, loss, small_gain, small_loss) if cell.ratio < color_contrast.TEXT_MIN]


def test_a_selected_heat_cell_shows_the_selection(palette, qtbot) -> None:
    widget = _matrix(qtbot, lambda widget: widget.set_series(_series([(0, 1, 500), (0, 2, 9500)])))
    for state in ("selected", "selected focus"):
        cell = _cell(widget.table, 0, 1, state)
        assert cell == (palette["selection"].lower(), palette["highlighted_text"].lower()), f"{state}: {cell}"


# -- the replayer's history ---------------------------------------------------


@pytest.mark.usefixtures("palette")
def test_the_history_paints_each_action_s_colour(qtbot) -> None:
    dialog = ReplayHistoryDialog(None, lambda _index: None)
    qtbot.addWidget(dialog)
    # Every other row only: this is about the ink, and the alternate ground is not the dialog's.
    entries = [ReplayHistoryEntry(0, "phase", "HHHH")]
    for action in ACTION_STYLES:
        entries += [ReplayHistoryEntry(len(entries), ACTION, "HHHH", action=action) for _ in range(2)]
    dialog.set_entries(entries, 0)
    for row in range(dialog.list.count()):
        dialog.list.item(row).setFont(_solid_font())
        dialog.list.item(row).setSizeHint(QSize(260, 60))
    dialog.resize(420, 700)
    _show(dialog, qtbot)

    cells = {action: _cell(dialog.list, 2 * (number + 1)) for number, action in enumerate(ACTION_STYLES)}
    assert len({cell.ink for cell in cells.values()}) == len(ACTION_STYLES), f"actions share a colour: {cells}"
    for action, cell in cells.items():
        declared, painted = QColor(ACTION_STYLES[action].foreground).hsvHue(), QColor(cell.ink).hsvHue()
        assert abs((painted - declared + 180) % 360 - 180) <= 12, f"{action} lost its hue: {cell}"
        assert cell.ratio >= color_contrast.TEXT_MIN, f"{action}: {cell}"


# -- selected rows ------------------------------------------------------------


def _plain_view(kind: str) -> QTableWidget | QTreeWidget:
    if kind == "table":
        table = QTableWidget(3, 1)
        for row in range(3):
            table.setItem(row, 0, QTableWidgetItem("HHHH"))
        _enlarge(table, 300)
        return table
    tree = QTreeWidget()
    for _ in range(3):
        item = QTreeWidgetItem(["HHHH"])
        item.setFont(0, _solid_font())
        item.setSizeHint(0, QSize(300, 60))
        tree.addTopLevelItem(item)
    return tree


@pytest.mark.parametrize("state", ["selected", "selected hover", "selected focus"])
@pytest.mark.parametrize("kind", ["table", "tree"])
def test_a_selected_row_is_painted_in_the_theme_s_selection_pair(palette, kind, state, qtbot) -> None:
    view = _plain_view(kind)
    qtbot.addWidget(view)
    view.resize(420, 320)
    _show(view, qtbot)

    for row in (0, 1):
        cell = _cell(view, row, 0, state)
        assert cell == (palette["selection"].lower(), palette["highlighted_text"].lower()), f"row {row}: {cell}"
        assert cell.ratio >= color_contrast.TEXT_MIN, f"row {row}: {cell}"


def _results_view(kind: str) -> QTableWidget | QTreeWidget:
    """A gain on a plain and an alternate row, then a loss on each."""
    if kind == "table":
        table = QTableWidget(4, 1)
        for row in range(4):
            table.setItem(row, 0, QTableWidgetItem("HHHH"))
            set_tone(table.item(row, 0), 1 if row < 2 else -1)
        _enlarge(table, 300)
        install_cell_colors(table)
        return table
    tree = _plain_view(kind)
    assert isinstance(tree, QTreeWidget)
    return tree


def _unreadable(view: QTableWidget | QTreeWidget, states: tuple[str, ...], ratio: float | None = None) -> list[str]:
    cells = {
        (state, row): _cell(view, row, 0, state, ratio=ratio)
        for state in states
        for row in range(view.model().rowCount())
    }
    return [f"{state}, row {row}: {cell}" for (state, row), cell in cells.items() if cell.ratio < color_contrast.TEXT_MIN]


ALL_STATES = ("normal", "hover", "selected", "selected hover", "selected focus")


@pytest.mark.parametrize("kind", ["table", "tree"])
def test_every_shipped_theme_reads(kind, qtbot, monkeypatch) -> None:
    """The other tests look closely at two themes; this one takes every theme fpdb offers."""
    manager = ThemeManager()
    themes = sorted({*manager._get_builtin_qt_themes(), *manager._get_bundled_themes()})
    assert set(THEMES) < set(themes)
    failures = []
    with application_state():
        view = _results_view(kind)
        qtbot.addWidget(view)
        view.resize(420, 360)
        view.show()
        qtbot.waitExposed(view)
        for theme in themes:
            monkeypatch.setattr(manager, "_qt_material_theme", theme)
            assert manager._apply_theme_to_application(theme), theme
            failures += [f"{theme}, {failure}" for failure in _unreadable(view, ALL_STATES)]
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("ratio", [1.25, 1.5, 2.0])
@pytest.mark.parametrize("kind", ["table", "tree"])
@pytest.mark.usefixtures("palette")
def test_a_scaled_screen_reads_too(kind, ratio, qtbot) -> None:
    view = _results_view(kind)
    qtbot.addWidget(view)
    view.resize(420, 360)
    _show(view, qtbot)
    if kind == "table":
        assert _is_gain(_cell(view, 0, ratio=ratio).ink) and _is_loss(_cell(view, 3, ratio=ratio).ink)
    assert not _unreadable(view, ALL_STATES, ratio)


CHECKS = (Qt.CheckState.Checked, Qt.CheckState.Unchecked, Qt.CheckState.PartiallyChecked)


@pytest.mark.parametrize("active", [True, False], ids=["active window", "inactive window"])
@pytest.mark.parametrize("kind", ["table", "tree"])
def test_a_check_box_shows_on_a_selected_row(palette, kind, active, qtbot) -> None:
    """Each box differs from its ground, and the three states from one another, as on a plain row."""
    view: QTableWidget | QTreeWidget
    if kind == "table":
        view = QTableWidget(3, 1)
        for row, check in enumerate(CHECKS):
            item = QTableWidgetItem("")
            item.setCheckState(check)
            view.setItem(row, 0, item)
    else:
        view = QTreeWidget()
        for check in CHECKS:
            entry = QTreeWidgetItem([""])
            entry.setCheckState(0, check)
            view.addTopLevelItem(entry)
    other = QWidget()
    qtbot.addWidget(view)
    qtbot.addWidget(other)
    other.show()
    _show(view, qtbot)
    front = view if active else other
    front.activateWindow()
    qtbot.waitUntil(front.isActiveWindow)
    if active:
        view.setFocus()

    amounts = []
    for row in range(3):
        view.setCurrentIndex(view.model().index(row, 0))
        QApplication.processEvents()
        counts = _pixels(view, view.model().index(row, 0))
        # The box carries its own ground, the rows' own: the strongest colour on it is the icon.
        ground = palette["base"].lower()
        assert counts[ground], f"row {row}: the box has no ground of its own ({counts.most_common(4)})"
        marks = {colour: n for colour, n in counts.items() if colour != palette["selection"].lower()}
        ratio, mark = max((color_contrast.contrast_ratio(colour, ground), colour) for colour in marks)
        assert ratio >= color_contrast.GRAPHIC_MIN, f"row {row}: {mark} on {ground} is {ratio:.2f}:1"
        amounts.append(counts[ground])
    checked, unchecked, partial = amounts
    assert checked < partial < unchecked, f"the three states look alike: {amounts}"
