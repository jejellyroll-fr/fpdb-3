"""The reports' tables paint the colours their code gives them, under every theme (#1151).

The second half of ``test_table_cell_colours.py``, on the windows that fill a model
rather than a ``QTableWidget``: the Hand Viewer, the Opponents Report, Ring Player Stats,
the Results Calendar and the Log Viewer. Same cause, same delegate, and the same way of
measuring: the pixels, not ``item.foreground()``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, NamedTuple
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QColor, QFont, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QTableView, QTableWidget, QTableWidgetItem, QWidget

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy import period_results as pr
from fpdb_3_legacy.cell_colors import install_cell_colors, set_muted, set_tint, set_tone
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tests.qt.test_results_calendar import COLORS
from tests.qt.test_table_cell_colours import (
    THEMES,
    Cell,
    _apply,
    _cell,
    _is_gain,
    _is_loss,
    _pixels,
    _show,
    _solid_font,
)
from tests.qt.test_table_columns_and_export import _hand, _Layouts

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]


@pytest.fixture(params=THEMES)
def palette(request, monkeypatch):
    with application_state():
        yield _apply(request.param, monkeypatch)


def _without_antialiasing(font: QFont) -> QFont:
    """For the tests that compare the shape of a text written in two inks.

    A smoothed edge can be a single unit off the ground: FreeType leaves such pixels, which
    one ink shows and another rounds away. Without smoothing, a pixel is ink or ground.
    """
    font.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
    return font


class Report(NamedTuple):
    """A window of the application, and where its table shows two gains then two losses."""

    window: QWidget
    view: QTableView
    column: int


def _enlarge(view: QTableView, columns: tuple[int, ...]) -> None:
    """Large glyphs in the measured columns: see ``test_table_cell_colours`` on sampling."""
    model = view.model()
    for row in range(model.rowCount()):
        view.setRowHeight(row, 60)
        for column in columns:
            model.setData(model.index(row, column), _solid_font(), Qt.ItemDataRole.FontRole)
    for column in columns:
        view.setColumnWidth(column, 260)


def _hand_viewer(qtbot, _config=None) -> Report:
    """Two hands won, two lost, and one that ends even."""
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    config, layouts = MagicMock(), _Layouts()
    config.get_hand_viewer_preferences.return_value = (100, None)
    config.get_table_layout = layouts.get_table_layout
    config.set_table_layout = layouts.set_table_layout
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        page = GuiHandViewer(config, MagicMock(), None)
    qtbot.addWidget(page)
    page.filters = MagicMock()
    page.filters.getCards.return_value = {}
    page._hand_flags = lambda _hand: "AI SD"
    for number, net in enumerate((685, 685, -685, -685, 0)):
        page.addHandRow(40 + number, _hand(net_collected={"alice": Decimal(net)}))
    _enlarge(page.view, tuple(page.colnum[name] for name in ("Net", "Flags", "Pos")))
    return Report(page, page.view, page.colnum["Net"])


def _opponents(qtbot, config) -> Report:
    from fpdb_3_legacy.GuiOpponentsReport import GuiOpponentsReport, compute_metrics
    from tests.qt.test_report_geometry import _sql

    page = GuiOpponentsReport(config, _sql(), None)
    qtbot.addWidget(page)
    page.opp_rows = [
        compute_metrics({"opp_id": number, "pname": f"player{number}", "hds": 50, "hero_net_bb": net})
        for number, net in enumerate((77, 77, -77, -77, 0))
    ]
    with patch.object(page, "_sorted_rows", return_value=page.opp_rows):
        page.populate_table()
    page.view.sortByColumn(0, Qt.SortOrder.AscendingOrder)  # by name: the order above
    _enlarge(page.view, (2, 3))
    return Report(page, page.view, 2)


def _ring_model() -> QStandardItemModel:
    from fpdb_3_legacy.ring_stats.controller import RingStatsController

    model = QStandardItemModel(0, 2)
    for column, alias in enumerate(("pname", "net")):
        header = QStandardItem(alias)
        header.setData(alias, Qt.ItemDataRole.UserRole + 10)
        model.setHorizontalHeaderItem(column, header)
    columns = [
        ("pname", "Name", True, True, "%s", "str", 0.0),
        ("net", "Net", True, True, "%6.2f", "cash", 1.0),
    ]
    rows = [(f"player{number}", net) for number, net in enumerate((77, 77, -77, -77, 0))]
    RingStatsController._populate_model(SimpleNamespace(), model, rows, ["pname", "net"], columns, False)
    return model


def _ring_stats(qtbot, table: str) -> Report:
    from fpdb_3_legacy.ring_stats.base import ModernStatsWidget
    from fpdb_3_legacy.ring_stats.views.table_view import StatsTableView

    tabs = ModernStatsWidget()
    qtbot.addWidget(tabs)
    # The report around the tabs restyles them when the theme changes; here, they do.
    tabs.refresh_theme = lambda *_colors: tabs.apply_theme_stylesheet()  # type: ignore[attr-defined]
    page = StatsTableView(config=_Layouts())
    tabs.addTab(page, "Tables")
    page.set_summary_model(_ring_model())
    page.set_hand_model(_ring_model())
    view = getattr(page, table)
    view.setSortingEnabled(False)
    _enlarge(view, (0, 1))
    return Report(tabs, view, 1)


DAYS = [
    (1, datetime(2026, 11, 9, 20, 0), 100, 60, True, 10, "USD"),
    (2, datetime(2026, 11, 10, 20, 0), 100, 60, True, 10, "USD"),
    (3, datetime(2026, 11, 11, 20, 0), -100, -60, True, 10, "USD"),
    (4, datetime(2026, 11, 12, 20, 0), -100, -60, True, 10, "USD"),
]


def _calendar(qtbot, _config=None) -> Any:
    from fpdb_3_legacy.results_calendar import ResultsCalendar

    config, sql, owner = MagicMock(), MagicMock(), MagicMock()
    config.get_db_parameters.return_value = {"db-server": "sqlite", "db-backend": 4}
    config.get_import_parameters.return_value = {}
    config.get_default_paths.return_value = {}
    owner.threads = []
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        page = ResultsCalendar(config, sql, owner, colors=dict(COLORS))
    qtbot.addWidget(page)
    page.show_results(pr.build_results(DAYS))
    return page


def _period_table(qtbot, _config=None) -> Report:
    page = _calendar(qtbot)
    page.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    _enlarge(page.table, (2,))
    return Report(page, page.table, 2)


INKED: dict[str, Callable[..., Report]] = {
    "hand viewer": _hand_viewer,
    "opponents": _opponents,
    "ring stats, limits": lambda qtbot, _config: _ring_stats(qtbot, "summary_table"),
    "ring stats, hands": lambda qtbot, _config: _ring_stats(qtbot, "hand_table"),
}


@pytest.fixture(params=INKED)
def report(request, qtbot, legacy_config) -> Callable[[], Report]:
    """The builder and not the window: a test chooses the theme it is filled under."""

    def build() -> Report:
        built = INKED[request.param](qtbot, legacy_config)
        built.window.resize(1500, 760)
        _show(built.window, qtbot)
        return built

    return build


# -- results ------------------------------------------------------------------


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", ["normal", "hover"])
def test_a_report_s_gains_and_losses_are_painted_and_read(report, state) -> None:
    _window, view, column = report()
    cells = [_cell(view, row, column, state) for row in range(4)]

    for cell in cells[:2]:
        assert _is_gain(cell.ink), f"a gain is painted {cell}"
    for cell in cells[2:]:
        assert _is_loss(cell.ink), f"a loss is painted {cell}"
    assert not [str(cell) for cell in cells if cell.ratio < color_contrast.TEXT_MIN]


@pytest.mark.usefixtures("palette")
def test_a_result_of_zero_is_neither(report) -> None:
    _window, view, column = report()
    cell = _cell(view, 4, column)
    red, green, blue = color_contrast.rgb(cell.ink)
    assert max(red, green, blue) - min(red, green, blue) <= 20, f"zero is painted {cell}"
    assert cell.ratio >= color_contrast.TEXT_MIN, str(cell)


@pytest.mark.parametrize("state", ["selected", "selected hover", "selected focus"])
def test_a_report_s_selected_result_takes_the_selection_s_ink(report, palette, state) -> None:
    _window, view, column = report()
    for row in (0, 3):
        cell = _cell(view, row, column, state)
        assert cell.ground == palette["selection"].lower(), str(cell)
        assert cell.ratio >= color_contrast.TEXT_MIN, str(cell)
        assert not _is_gain(cell.ink) and not _is_loss(cell.ink), str(cell)


@pytest.mark.parametrize("themes", [THEMES, THEMES[::-1]], ids=["to light", "to dark"])
def test_a_report_s_results_follow_a_live_theme_switch(report, themes, monkeypatch) -> None:
    with application_state():
        _apply(themes[0], monkeypatch)
        _window, view, column = report()
        before = [_cell(view, row, column) for row in range(4)]
        _apply(themes[1], monkeypatch)
        after = [_cell(view, row, column) for row in range(4)]

    for old, new in zip(before, after, strict=True):
        assert old.ink != new.ink
        assert new.ratio >= color_contrast.TEXT_MIN, str(new)
    assert _is_gain(after[0].ink) and _is_loss(after[3].ink), after


# -- the hand viewer ----------------------------------------------------------


def _viewer(qtbot) -> Report:
    built = _hand_viewer(qtbot)
    built.window.resize(1500, 760)
    _show(built.window, qtbot)
    return built


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", ["normal", "hover"])
def test_the_flags_are_painted_in_their_amber(qtbot, state) -> None:
    window, view, _column = _viewer(qtbot)
    for row in range(5):
        cell = _cell(view, row, window.colnum["Flags"], state)  # type: ignore[attr-defined]
        red, green, blue = color_contrast.rgb(cell.ink)
        assert red > green > blue + 20, f"the flags are painted {cell}"
        assert cell.ratio >= color_contrast.TEXT_MIN, str(cell)


def _lean(color: str, plain: str) -> int:
    """How far ``color`` leans to green, or to red below zero, against ``plain``."""
    (red, green, _), (plain_red, plain_green, _) = color_contrast.rgb(color), color_contrast.rgb(plain)
    return (green - red) - (plain_green - plain_red)


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", ["normal", "hover"])
def test_a_hand_s_row_is_tinted_by_its_result(qtbot, state) -> None:
    window, view, _column = _viewer(qtbot)
    column = window.colnum["Pos"]  # type: ignore[attr-defined]  # a cell with no colour of its own
    won, won_alternate, lost, lost_alternate, even = (_cell(view, row, column, state) for row in range(5))

    for cell in (won, won_alternate):
        assert _lean(cell.ground, even.ground) >= 6, f"a hand won is painted {cell}, an even one {even}"
    for cell in (lost, lost_alternate):
        assert _lean(cell.ground, even.ground) <= -6, f"a hand lost is painted {cell}, an even one {even}"
    if state == "normal":
        assert won.ground != won_alternate.ground, "the tint hides the alternate rows"
    assert not [str(c) for c in (won, won_alternate, lost, lost_alternate, even) if c.ratio < color_contrast.TEXT_MIN]


def _card_pixels(view: QTableView, index: QModelIndex) -> dict[tuple[int, int], str]:
    image = view.viewport().grab().toImage()
    rect = view.visualRect(index)
    pixmap = index.data(Qt.ItemDataRole.DecorationRole)
    size = pixmap.deviceIndependentSize().toSize()
    scale = image.devicePixelRatio()
    return {
        (x, y): image.pixelColor(int((rect.left() + x) * scale), int((rect.top() + y) * scale)).name()
        for x in range(size.width() + 12)
        for y in range(rect.height())
    }


@pytest.mark.usefixtures("palette")
def test_the_cards_of_a_tinted_or_selected_row_stay_drawn(qtbot) -> None:
    """The cards are images over an empty text: neither the tint nor the selection may cover them."""
    window, view, _column = _viewer(qtbot)
    column = window.colnum["Street0"]  # type: ignore[attr-defined]
    view.setColumnWidth(column, 160)
    model = view.model()

    def grounds(row: int) -> set[str]:
        """The two colours around the cards, which the cards do not draw."""
        return {_pixels(view, model.index(row, column)).most_common(1)[0][0]}

    view.selectionModel().clear()
    QApplication.processEvents()
    shown = {row: _card_pixels(view, model.index(row, column)) for row in (0, 4)}
    won, even = grounds(0), grounds(4)
    assert won != even, "the cell of the cards is not tinted"
    cards = {point for point, color in shown[4].items() if color not in even}
    assert cards, "an even hand shows no cards"
    kept = {point for point in cards if shown[0][point] == shown[4][point]}
    assert len(kept) > 0.8 * len(cards), "the tint covers the cards"

    view.selectRow(0)
    QApplication.processEvents()
    selected = _card_pixels(view, model.index(0, column))
    kept = {point for point in cards if selected[point] == shown[4][point]}
    assert len(kept) > 0.8 * len(cards), "the selection covers the cards"


# -- every theme --------------------------------------------------------------


def test_every_shipped_theme_reads_the_tints_and_the_secondary_inks(qtbot, monkeypatch) -> None:
    """What the reports add to the results: tints, flags, log levels and muted cells."""
    from fpdb_3_legacy.GuiHandViewer import FLAGS_COLOR, ROW_TINT
    from fpdb_3_legacy.log_view_model import LEVEL_COLOURS
    from fpdb_3_legacy.results_calendar import PERIOD_TINT

    paints: list[Callable[[QTableWidgetItem], None]] = [set_muted]
    for value in (1, -1):
        paints.append(lambda item, value=value: set_tint(item, value, PERIOD_TINT))
        paints.append(lambda item, value=value: (set_tint(item, value, ROW_TINT), set_tone(item, value)))
    for color in (FLAGS_COLOR, *LEVEL_COLOURS.values()):
        paints.append(lambda item, color=color: item.setForeground(QColor(color)))
    table = QTableWidget(2, len(paints))  # a plain row and an alternate one
    qtbot.addWidget(table)
    install_cell_colors(table)
    for row in range(2):
        table.setRowHeight(row, 50)
        for column, paint in enumerate(paints):
            item = QTableWidgetItem("H")  # small cells: each one is read pixel by pixel
            item.setFont(_solid_font())
            paint(item)
            table.setItem(row, column, item)
            table.setColumnWidth(column, 50)
    table.resize(700, 240)

    manager, failures = ThemeManager(), []
    with application_state():
        table.show()
        qtbot.waitExposed(table)
        for theme in sorted({*manager._get_builtin_qt_themes(), *manager._get_bundled_themes()}):
            monkeypatch.setattr(manager, "_qt_material_theme", theme)
            assert manager._apply_theme_to_application(theme), theme
            for state in ("normal", "hover"):
                for row in range(2):
                    for column in range(len(paints)):
                        cell = _cell(table, row, column, state)
                        if cell.ratio < color_contrast.TEXT_MIN:
                            failures.append(f"{theme}, {state}, row {row}, column {column}: {cell}")
    assert not failures, "\n".join(failures)


# -- low rows -----------------------------------------------------------------


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("height", [14, 18, 22, 28, 40])
def test_a_coloured_cell_of_a_low_row_shows_its_text_whole(qtbot, height) -> None:
    """The calendar's rows get lower than a line and its padding: Qt still draws the line whole."""
    texts = ("26", "9\n+10.00")
    table = QTableWidget(len(texts), 2)
    qtbot.addWidget(table)
    install_cell_colors(table)
    table.verticalHeader().setMinimumSectionSize(1)
    for row, text in enumerate(texts):
        for column in (0, 1):
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setFont(_without_antialiasing(QFont()))
            table.setItem(row, column, item)
            table.setColumnWidth(column, 90)
        set_tone(table.item(row, 1), 1)
        table.setRowHeight(row, height)
    table.resize(300, 240)
    _show(table, qtbot)

    image = table.viewport().grab().toImage()
    for row, text in enumerate(texts):
        shapes = []
        for column in (0, 1):
            rect = table.visualItemRect(table.item(row, column))
            ground = image.pixelColor(rect.left() + 2, rect.top() + 1)
            shapes.append({
                (x, y)
                for y in range(rect.height())
                for x in range(1, rect.width() - 1)
                if image.pixelColor(rect.left() + x, rect.top() + y) != ground
            })
        assert shapes[0], f"{text!r} painted nothing"
        assert shapes[0] == shapes[1], f"{text!r} is not drawn as a plain cell draws it"


# -- the results calendar -----------------------------------------------------


def _day_cell(page, day: date) -> Cell:
    from fpdb_3_legacy.results_calendar import PERIOD_ROLE

    calendar = page.calendar
    for row in range(calendar.rowCount()):
        for column in range(calendar.columnCount()):
            if calendar.item(row, column).data(PERIOD_ROLE) == (pr.DAY, day):
                return _cell(calendar, row, column)
    raise AssertionError(day)


def _shown_calendar(qtbot) -> Any:
    page = _calendar(qtbot)
    for row in range(page.calendar.rowCount()):
        for column in range(page.calendar.columnCount()):
            item = page.calendar.item(row, column)
            font = _solid_font()
            font.setItalic(item.font().italic())
            item.setFont(font)
    # Room for the grid: the filters and the curves are not what is measured.
    page.widget(0).hide()
    page.graph_frame.hide()
    page.table.hide()
    page.resize(1700, 1000)
    _show(page, qtbot)
    return page


WON, LOST, UNPLAYED, OUTSIDE = date(2026, 11, 9), date(2026, 11, 11), date(2026, 11, 18), date(2026, 10, 28)


def _assert_calendar_reads(page) -> None:
    won, lost, unplayed, outside = (_day_cell(page, day) for day in (WON, LOST, UNPLAYED, OUTSIDE))
    assert _is_gain(won.ground), f"a day won is painted {won}"
    assert _is_loss(lost.ground), f"a day lost is painted {lost}"
    assert not _is_gain(unplayed.ground) and not _is_loss(unplayed.ground), str(unplayed)
    assert not [str(cell) for cell in (won, lost, unplayed, outside) if cell.ratio < color_contrast.TEXT_MIN]


@pytest.mark.usefixtures("palette")
def test_the_calendar_tints_the_days_won_and_lost(qtbot) -> None:
    _assert_calendar_reads(_shown_calendar(qtbot))


@pytest.mark.usefixtures("palette")
def test_the_days_of_another_month_are_told_apart(qtbot) -> None:
    """Muted where the theme's grey leaves room for it, and italic everywhere."""
    from fpdb_3_legacy.results_calendar import PERIOD_ROLE

    page = _shown_calendar(qtbot)
    calendar = page.calendar
    for row in range(calendar.rowCount()):
        for column in range(7):
            item = calendar.item(row, column)
            assert item.font().italic() is (item.data(PERIOD_ROLE)[1].month != 11), item.text()


@pytest.mark.parametrize("themes", [THEMES, THEMES[::-1]], ids=["to light", "to dark"])
def test_the_calendar_follows_a_live_theme_switch(qtbot, themes, monkeypatch) -> None:
    """Without a refill: the day selected before the switch still is."""
    with application_state():
        _apply(themes[0], monkeypatch)
        page = _shown_calendar(qtbot)
        before = _day_cell(page, WON)
        page.calendar.setCurrentCell(2, 3)
        _apply(themes[1], monkeypatch)
        assert (page.calendar.currentRow(), page.calendar.currentColumn()) == (2, 3)
        assert _day_cell(page, WON).ground != before.ground
        _assert_calendar_reads(page)


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", ["normal", "hover"])
def test_the_periods_won_and_lost_are_tinted(qtbot, state) -> None:
    window, view, column = _period_table(qtbot)
    window.resize(1700, 1000)
    _show(window, qtbot)
    cells = [_cell(view, row, column, state) for row in range(4)]

    assert all(_is_gain(cell.ground) for cell in cells[:2]), [str(cell) for cell in cells]
    assert all(_is_loss(cell.ground) for cell in cells[2:]), [str(cell) for cell in cells]
    assert not [str(cell) for cell in cells if cell.ratio < color_contrast.TEXT_MIN]


# -- the log viewer -----------------------------------------------------------

LEVELS = ("DEBUG", "WARNING", "ERROR", "INFO")


@pytest.fixture
def log_view(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.GuiLogView import GuiLogView, LogTableModel

    data = LogTableModel.data

    def large(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.FontRole:
            return _without_antialiasing(_solid_font())
        return data(self, index, role)

    monkeypatch.setattr(LogTableModel, "data", large)
    records = [
        {"asctime": f"2026-10-31 18:00:0{number}", "levelname": level, "module": "HHHH", "funcName": "run", "message": "HHHH"}
        for number, level in enumerate(LEVELS)
    ]
    (tmp_path / "fpdb-log.txt").write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")

    def build() -> Any:
        page = GuiLogView(SimpleNamespace(dir_log=str(tmp_path)), None, None)
        qtbot.addWidget(page)
        qtbot.waitUntil(lambda: page.proxy_model.rowCount() == len(LEVELS))
        page.listview.sortByColumn(1, Qt.SortOrder.AscendingOrder)  # by time: the order above
        for row in range(len(LEVELS)):
            page.listview.setRowHeight(row, 60)
        page.resize(1700, 700)
        _show(page, qtbot)
        return page

    return build


def _levels(page) -> dict[str, Cell]:
    return {level: _cell(page.listview, row, 2) for row, level in enumerate(LEVELS)}


def _assert_levels_read(cells: dict[str, Cell]) -> None:
    assert _is_gain(cells["DEBUG"].ink), f"DEBUG is painted {cells['DEBUG']}"
    assert _is_loss(cells["ERROR"].ink), f"ERROR is painted {cells['ERROR']}"
    red, green, blue = color_contrast.rgb(cells["WARNING"].ink)
    assert red > green > blue, f"WARNING is painted {cells['WARNING']}"
    assert len({cell.ink for cell in cells.values()}) == len(LEVELS), cells
    assert not [f"{level}: {cell}" for level, cell in cells.items() if cell.ratio < color_contrast.TEXT_MIN]


@pytest.mark.usefixtures("palette")
def test_the_log_paints_each_level_s_colour(log_view) -> None:
    _assert_levels_read(_levels(log_view()))


@pytest.mark.parametrize("themes", [THEMES, THEMES[::-1]], ids=["to light", "to dark"])
def test_the_log_follows_a_live_theme_switch(log_view, themes, monkeypatch) -> None:
    with application_state():
        _apply(themes[0], monkeypatch)
        page = log_view()
        _apply(themes[1], monkeypatch)
        _assert_levels_read(_levels(page))


@pytest.mark.usefixtures("palette")
def test_the_level_keeps_its_icon_and_its_place(log_view) -> None:
    """The delegate draws the icon and the text apart: both stay where Qt puts them."""
    from PySide6.QtWidgets import QStyledItemDelegate

    page = log_view()
    view = page.listview

    def shape() -> set[tuple[int, int]]:
        QApplication.processEvents()
        image = view.viewport().grab().toImage()
        rect = view.visualRect(view.model().index(0, 0)).adjusted(1, 1, -2, -2)
        ground = image.pixelColor(rect.topLeft())
        return {
            (x, y)
            for y in range(rect.height())
            for x in range(rect.width())
            if image.pixelColor(rect.left() + x, rect.top() + y) != ground
        }

    _cell(view, 0, 2)  # clears the selection and the hover
    painted = shape()
    view.setItemDelegate(QStyledItemDelegate(view))
    assert painted and painted == shape()


# -- the selected rows of Ring Player Stats -----------------------------------


@pytest.mark.usefixtures("palette")
@pytest.mark.parametrize("state", ["selected", "selected hover"])  # the focus frame is the platform's
def test_ring_stats_own_sheet_reads_without_the_application_s(qtbot, state) -> None:
    """The application's rule for the selected rows hid the report's: white on the accent."""
    window, view, _column = _ring_stats(qtbot, "summary_table")
    window.resize(900, 700)
    _show(window, qtbot)
    QApplication.setStyleSheet(QApplication.instance(), "")
    cell = _cell(view, 0, 0, state)
    assert cell.ratio >= color_contrast.TEXT_MIN, str(cell)


def test_ring_stats_selected_rows_read_under_every_theme(qtbot, monkeypatch) -> None:
    manager = ThemeManager()
    failures = []
    with application_state():
        _apply(THEMES[0], monkeypatch)
        window, view, _column = _ring_stats(qtbot, "summary_table")
        window.resize(900, 700)
        _show(window, qtbot)
        for theme in sorted({*manager._get_builtin_qt_themes(), *manager._get_bundled_themes()}):
            monkeypatch.setattr(manager, "_qt_material_theme", theme)
            assert manager._apply_theme_to_application(theme), theme
            colors = manager.get_legacy_palette()
            pair = (colors["selection"].lower(), colors["highlighted_text"].lower())
            for state in ("selected", "selected hover", "selected focus"):
                cell = _cell(view, 0, 0, state)
                if cell != pair or cell.ratio < color_contrast.TEXT_MIN:
                    failures.append(f"{theme}, {state}: {cell}")
    assert not failures, "\n".join(failures)
