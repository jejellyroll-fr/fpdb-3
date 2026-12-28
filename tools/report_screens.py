"""Assemble any of the eight report screens on the corpus, and measure what it shows (#1086).

The reports are eight windows written at eight different times, and the rules they share
were only visible once they were measured together: a filter sidebar on the left, an
applied-filter bar above the results, and the results taking whatever height is left
(#1084). This module is where that is expressed once, so the geometry tests
(``tests/qt/test_report_matrix.py``), the data tests (``tests/qt/test_report_data.py``)
and the screenshots (``tools/render_report_screens.py``) build the same screens, load the
same fixtures and measure the same things.

Three ideas keep it honest:

* a screen is *assembled* -- the window, its sidebar, its bar and its results -- from the
  report's own constructor and the corpus, never from a mock standing in for the widget;
* a *measurement* records what a reader would complain about: the height the bar takes
  against the height its chips need, the chip rows it shows, where the content starts,
  whether its last row or its axes are reachable, and which labels it cut off;
* :func:`stack_problems` says what is wrong with a measurement in sentences, so a failing
  test names the defect and a screenshot run can report it rather than only draw it.
"""

from __future__ import annotations

import contextlib
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:  # a tool run as a script imports fpdb before anything else
    sys.path.insert(0, str(REPO))

# pylint: disable=wrong-import-position
from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QSizePolicy, QStyle, QTableView, QWidget  # noqa: E402

from fpdb_3_legacy.report_layout import ReportLayout  # noqa: E402
from tools.report_corpus import Corpus, select_hero  # noqa: E402

#: The window sizes a report is measured at, in logical pixels.
SIZES: Final[tuple[tuple[int, int], ...]] = ((1024, 768), (1280, 800), (1600, 1000))

#: The sidebar widths the reports are measured with, where the tab splits its two sides.
SIDEBAR_WIDTHS: Final[tuple[int, ...]] = (240, 320)

#: A canvas shorter than this cannot show its axes, let alone a curve.
PLOT_MIN_HEIGHT: Final = 120

#: The chips the geometry checks put above the results.
CHIPS: Final[tuple[tuple[str, str], ...]] = (
    ("Player1 on PokerStars", "hero"),
    ("Games: Texas Holdem", "games"),
    ("Stakes: NL 0.50/1.00", "stakes"),
    ("Currency: USD", "currencies"),
)

GRAPH_COLORS: Final[dict[str, str]] = {
    "background": "#1e1e1e",
    "foreground": "#ffffff",
    "grid": "#444444",
    "line_down": "red",
    "line_up": "green",
    "line_showdown": "blue",
    "line_nonshowdown": "magenta",
    "line_ev": "orange",
    "line_hands": "green",
}

#: Where each report's empty state lives, so a screen records it instead of blocking on it.
POPUP_TARGETS: Final[dict[str, str]] = {
    "graph viewer": "fpdb_3_legacy.GuiGraphViewer.gui_empty_state.show_no_data",
    "hand viewer": "fpdb_3_legacy.GuiHandViewer.gui_empty_state.show_no_data",
    "opponents report": "fpdb_3_legacy.GuiOpponentsReport.gui_empty_state.show_no_data",
    "ring player stats": "fpdb_3_legacy.ring_stats.gui_empty_state.show_no_data",
    "session viewer": "fpdb_3_legacy.GuiSessionViewer.gui_empty_state.show_no_data",
    "tournament graph viewer": "fpdb_3_legacy.GuiTourneyGraphViewer.gui_empty_state.show_no_data",
    "tournament hand viewer": "fpdb_3_legacy.GuiTourHandViewer.gui_empty_state.show_no_data",
    "tournament player stats": "fpdb_3_legacy.GuiTourneyPlayerStats.gui_empty_state.show_no_data",
}

#: Reports whose results are a canvas: their growth goes to a plot, not to a table.
CURVES: Final[tuple[str, ...]] = ("graph viewer", "session viewer", "tournament graph viewer")

#: Reports with a control of their own between the bar and the results.
CONTROLLED: Final[tuple[str, ...]] = ("tournament graph viewer",)

#: Reports that read a hero profile; the hand viewers resolve a hero per room instead,
#: because they render each row's hole cards for the hero of that room.
ALIAS_HEROES: Final[dict[str, str]] = {"hand viewer": "PokerStars", "tournament hand viewer": "PokerStars"}

#: What to wait for on the reports whose results widget exists before its content does.
#:
#: Ring Player Stats builds its tabs, and Tournament Player Stats its stacked pages, in the
#: constructor; Session Viewer's curve is drawn by the thread its refresh starts. Reading
#: those containers says nothing about the load, so each is asked for the value it fills.
READY: Final[dict[str, Callable[[QWidget], bool]]] = {
    # A mixed-currency graph intentionally renders an explanatory TextItem and
    # no PlotDataItem, so its successful load is tracked by the filter state.
    "graph viewer": lambda page: page.filters.controller.displayed is not None,
    "ring player stats": lambda page: page.dashboard_tab.card_hands.value_label.text() not in ("", "0"),
    "session viewer": lambda page: page.liststore is not None and page.liststore.rowCount() > 0,
    "tournament player stats": lambda page: page.model.rowCount() > 0,
}


def application() -> QApplication:
    """The QApplication, created when a screen is first assembled."""
    return QApplication.instance() or QApplication([])


def settle(predicate: Callable[[], bool] = lambda: True, timeout_ms: int = 5000) -> None:
    """Drain the event loop until ``predicate`` holds or the time is up.

    The reports load synchronously, but four of them hand the query to a QThread and the
    bars wrap on a deferred layout pass: a caller outside pytest has to let the queue
    drain, or it measures a window that has not been laid out yet.
    """
    app = application()
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        app.processEvents()
        if predicate() or time.monotonic() >= deadline:
            break
        time.sleep(0.01)
    app.processEvents()


@dataclass
class Assembly:  # pylint: disable=too-many-instance-attributes
    """One report screen built on the corpus, with the ways to drive and read it."""

    name: str
    page: QWidget
    chips_bar: QWidget
    pane: ReportLayout
    sidebar: QWidget
    results: Callable[[], QWidget | None]
    reload: Callable[[], None]
    hero: str = "profile"
    controls_between: bool = False
    popups: list[str] = field(default_factory=list)
    loaded: bool = False

    def set_chips(self, chips: tuple[tuple[str, str], ...] = CHIPS) -> None:
        """Show the chips a resolved population leaves behind, as a load does."""
        from fpdb_3_legacy.filter_chips import Chip

        setter = getattr(self.chips_bar, "set_chips", None)
        if callable(setter):
            setter([Chip(criterion=criterion, text=text) for text, criterion in chips])

    def show(self, width: int, height: int) -> None:
        """Show the screen at ``width`` x ``height`` logical pixels and let it settle."""
        self.page.resize(width, height)
        self.page.show()
        settle()

    def set_sidebar_width(self, width: int) -> None:
        """Give the sidebar ``width`` logical pixels, where the tab splits its two sides."""
        page = self.page
        if not hasattr(page, "setSizes"):
            raise TypeError(f"{self.name} is not a splitter: its sidebar has no width of its own")
        total = page.width() - page.handleWidth() * (page.count() - 1)
        page.setSizes([width, max(1, total - width)])
        settle()


def is_loaded(assembly: Assembly) -> bool:
    """Whether a screen shows what its last load produced, rather than only its containers.

    Waiting for the results widget alone returns before the data is in: the tabs of Ring
    Player Stats and the pages of Tournament Player Stats exist from the constructor, and
    the hand tables exist from the moment the window is built. A report that says it found
    nothing has loaded too -- there is nothing more coming, and the empty state is what a
    capture or a measurement should then record.
    """
    if assembly.popups:
        return True
    results = assembly.results()
    if results is None:
        return False
    ready = READY.get(assembly.name)
    if ready is not None:
        return ready(assembly.page)
    if assembly.name in {"hand viewer", "tournament hand viewer"}:
        model = assembly.page.view.model()
        return model is not None and model.rowCount() > 0
    if isinstance(results, QTableView):
        model = results.model()
        return model is not None and model.rowCount() > 0
    items = getattr(results, "listDataItems", None)
    if callable(items):
        return bool(items())
    return results.isVisible() and results.height() > 0


def wait_loaded(assembly: Assembly, timeout_ms: int = 5000) -> bool:
    """Let a load finish, and record on the assembly whether it did.

    The load is synchronous in four reports and on a QThread in the others, so the wait is
    a drained event loop rather than a fixed sleep; a load that never arrives is reported
    as not loaded by whoever measures or captures the screen, instead of passing for an
    empty result.
    """
    settle(lambda: is_loaded(assembly), timeout_ms=timeout_ms)
    assembly.loaded = is_loaded(assembly)
    return assembly.loaded


@dataclass(frozen=True)
class Measurement:  # pylint: disable=too-many-instance-attributes
    """What a report screen shows, in the numbers its layout promise is made of."""

    page_width: int
    page_height: int
    bar_height: int
    bar_content_height: int
    chip_rows: int
    content_top: int
    content_bottom: int
    pane_bottom: int
    gap_above_content: int
    gap_below_content: int
    rows_visible: int
    results_height: int
    label_cut: tuple[str, ...]

    @property
    def bar_grew(self) -> bool:
        """True when the bar took room its chips do not need."""
        return self.bar_height != self.bar_content_height


def chip_rows(chips_bar: QWidget) -> int:
    """How many rows of chips the bar lays out at its current width."""
    rows = {
        widget.mapTo(chips_bar, QPoint(0, 0)).y()
        for widget in chips_bar.findChildren(QWidget)
        if widget.objectName() in ("filterChip", "filterChipFixed", "filterSidebarToggle") and widget.isVisible()
    }
    return len(rows)


def cut_labels(root: QWidget) -> tuple[str, ...]:
    """The visible labels the layout squeezes narrower than their text needs."""
    cut = []
    for label in root.findChildren(QLabel):
        if not label.isVisible() or not label.text() or label.wordWrap():
            continue
        if label.width() + 1 < label.sizeHint().width():
            cut.append(label.text())
    return tuple(cut)


def rows_visible(results: QWidget | None) -> int:
    """How many whole rows of a table fit in its viewport."""
    table = results if isinstance(results, QTableView) else None
    if table is None and results is not None:
        tables = [child for child in results.findChildren(QTableView) if child.isVisible()]
        table = tables[0] if tables else None
    if table is None or table.model() is None:
        return 0
    return table.viewport().height() // max(table.verticalHeader().defaultSectionSize(), 1)


def measure(assembly: Assembly) -> Measurement:
    """Measure the assembled screen: the bar, the gap it leaves, and the footer."""
    page = assembly.page
    chips_bar = assembly.chips_bar
    results = assembly.results()
    bar_bottom = chips_bar.mapTo(page, QPoint(0, 0)).y() + chips_bar.height()
    results_top = results.mapTo(page, QPoint(0, 0)).y() if results is not None else bar_bottom
    results_height = results.height() if results is not None else 0
    pane_widget = chips_bar.parentWidget() or page
    pane_bottom = pane_widget.mapTo(page, QPoint(0, 0)).y() + pane_widget.height()
    return Measurement(
        page_width=page.width(),
        page_height=page.height(),
        bar_height=chips_bar.height(),
        bar_content_height=chips_bar.heightForWidth(chips_bar.width()),
        chip_rows=chip_rows(chips_bar),
        content_top=results_top,
        content_bottom=results_top + results_height,
        pane_bottom=pane_bottom,
        gap_above_content=results_top - bar_bottom,
        gap_below_content=pane_bottom - (results_top + results_height),
        rows_visible=rows_visible(results),
        results_height=results_height,
        label_cut=cut_labels(results) if results is not None else (),
    )


def _rect(widget: QWidget, relative_to: QWidget) -> list[int]:
    """The actual rectangle in a common coordinate system."""
    origin = widget.mapTo(relative_to, QPoint())
    return [origin.x(), origin.y(), widget.width(), widget.height()]


def viewport_observation(
    assembly: Assembly, size: tuple[int, int], sidebar_width: int, *, preset_in_viewport: bool = True
) -> dict[str, Any]:
    """Measure the assembled sidebar and results after the caller has settled Qt."""
    from fpdb_3_legacy import text_scale
    from fpdb_3_legacy.filter_model.state import Selection
    from fpdb_3_legacy.ThemeManager import ThemeManager

    page = assembly.page
    scroll = assembly.sidebar.findChild(QScrollArea, "filterSidebar")
    if scroll is None or scroll.widget() is None:
        raise AssertionError(f"{assembly.name}: missing filter scroll area")
    viewport = scroll.viewport()
    content = scroll.widget()
    horizontal_scrollbar = scroll.horizontalScrollBar()
    controls = []
    for widget in content.findChildren(QWidget):
        if widget.isVisible() and widget.objectName() in ("presetActions",):
            controls.append({"name": widget.objectName(), "rect": _rect(widget, viewport), "enabled": widget.isEnabled()})
    manager = ThemeManager()
    font = page.font()
    style = page.style()
    layout = assembly.pane._layout
    margins = layout.contentsMargins()
    measured = measure(assembly)
    footer = getattr(page.filters, "_footer", None)
    footer_rect = _rect(footer, page) if footer is not None else None
    sidebar_rect = QRect(assembly.sidebar.mapTo(page, QPoint()), assembly.sidebar.size())
    footer_geometry = QRect(footer.mapTo(page, QPoint()), footer.size()) if footer is not None else QRect()
    footer_visible = bool(
        footer is not None and footer.isVisible()
        and page.rect().contains(footer_geometry) and sidebar_rect.contains(footer_geometry)
    )
    displayed = page.filters.controller.displayed
    selection = None
    if displayed is not None:
        selection = {
            "scope": displayed.scope.value,
            "generation": displayed.generation,
            "criteria": list(displayed.state.criteria()),
            "multi": {
                key: {"mode": value.mode.value, "count": len(value.values)}
                for key, value in displayed.state.as_dict().items() if isinstance(value, Selection)
            },
        }
    advanced = []
    for key in ("startingHandButton", "exactCard1", "exactCard2", "preflopFilter", "postflopFilter",
                "potMinBB", "potMaxBB", "netMinBB", "netMaxBB", "stackMinBB", "stackMaxBB",
                "playersMin", "playersMax", "sizingBucketFilter"):
        widget = getattr(page, key, None)
        if isinstance(widget, QWidget) and widget.isVisible():
            advanced.append({"name": key, "rect": _rect(widget, content)})
    results = assembly.results()
    canvas = results.viewport() if results is not None and hasattr(results, "viewport") else results
    return {
        "view": assembly.name,
        "requested": [*size, sidebar_width],
        "actual": [page.width(), page.height(), assembly.sidebar.width()],
        "viewport": [viewport.width(), viewport.height()],
        "content": [content.width(), content.height()],
        "horizontal_range": [horizontal_scrollbar.minimum(), horizontal_scrollbar.maximum()],
        "horizontal_visible": horizontal_scrollbar.isVisible(),
        "vertical_range": [scroll.verticalScrollBar().minimum(), scroll.verticalScrollBar().maximum()],
        "controls": controls,
        "preset_in_viewport": preset_in_viewport,
        "sidebar_collapsed": bool(page.filters.sidebar_collapse and page.filters.sidebar_collapse.collapsed),
        "advanced_controls": advanced,
        "density": manager.get_filter_density(),
        "theme": manager.get_qt_material_theme(),
        "style": style.objectName() or style.metaObject().className(),
        "qt_vertical_metric": style.pixelMetric(QStyle.PixelMetric.PM_LayoutVerticalSpacing, None, page),
        "qt_vertical_spacing": style.layoutSpacing(
            QSizePolicy.ControlType.Label, QSizePolicy.ControlType.PushButton, Qt.Orientation.Vertical, None, page
        ),
        "font": [font.family(), font.pointSizeF(), font.pixelSize()],
        "text_scale": text_scale.current(),
        "dpr": page.devicePixelRatioF(),
        "margins": [margins.left(), margins.top(), margins.right(), margins.bottom()],
        "spacing": assembly.pane.spacing,
        "chip_rows": measured.chip_rows,
        "bar_height": measured.bar_height,
        "results_height": measured.results_height,
        "rows_visible": measured.rows_visible,
        "plot_height": canvas.height() if assembly.name in CURVES and canvas is not None else None,
        "footer_rect": footer_rect,
        "footer_visible": footer_visible,
        "selection": selection,
        "dirty": page.filters.controller.is_dirty,
        "status": page.filters.controller.status.value,
    }


def viewport_problems(observation: dict[str, Any]) -> list[str]:
    """Check independent requested dimensions and horizontal accessibility."""
    problems = []
    if observation["actual"][:2] != observation["requested"][:2]:
        problems.append("window dimensions differ from request")
    if observation["actual"][2] != observation["requested"][2]:
        problems.append("sidebar width differs from request")
    # The report's collapse controller defines this state independently of
    # whether the preset button happened to be found.
    if observation.get("sidebar_collapsed", False):
        return problems
    if observation["horizontal_range"][1] > observation["horizontal_range"][0] or observation["horizontal_visible"]:
        problems.append("sidebar has horizontal overflow")
    problems.extend(_preset_problems(observation))
    # Advanced controls may be below the viewport until the reader scrolls.
    # Their horizontal extent must still fit the scroll area's content.
    content_width = observation["content"][0]
    for control in observation["advanced_controls"]:
        x, _, w, _ = control["rect"]
        if x < 0 or x + w > content_width:
            problems.append(f"{control['name']} is outside the sidebar horizontally")
    if not observation["footer_visible"]:
        problems.append("sidebar footer is outside the window")
    return problems


def _preset_problems(observation: dict[str, Any]) -> list[str]:
    """Validate the preset control, including its position when the top is expected."""
    problems = []
    width, height = observation["viewport"]
    if not any(control["name"] == "presetActions" for control in observation["controls"]):
        problems.append("presetActions is missing or hidden")
    for control in observation["controls"]:
        x, y, w, h = control["rect"]
        if w <= 0 or h <= 0:
            problems.append(f"{control['name']} has no usable area")
            continue
        if not control.get("enabled", True):
            problems.append(f"{control['name']} is disabled")
        vertical_overflow = observation.get("preset_in_viewport", True) and (y < 0 or y + h > height)
        if x < 0 or x + w > width or vertical_overflow:
            problems.append(f"{control['name']} is outside the viewport")
    return problems


def stack_problems(assembly: Assembly, measurement: Measurement) -> list[str]:
    """What breaks the shared layout rules, as sentences a failing test can print.

    * the bar keeps the height its chips need -- a taller bar is the band of blank space
      above the results that #1084 fixed;
    * the results follow the bar after the pane's own spacing, or after a control of the
      report when it has one, never after a stretch of empty space;
    * the results stay inside the pane's bottom -- a results widget that runs past it has
      pushed the footer out of reach;
    * a table shows at least one whole row, and a canvas at least a readable height.

    Truncated labels are measured (``Measurement.label_cut``) and reported by the render
    tool, but they are not a broken rule: a card title that a long translation overflows is
    a cosmetic defect of that tile, and its width depends on the font of the platform. The
    caller that cares -- the long-label case of the matrix -- asserts on the measurement.
    """
    problems = []
    if assembly.results() is None:
        # Nothing loaded yet (an empty population, or a report still on its placeholder):
        # the bar still owes its content height, and nothing else can be measured.
        if measurement.bar_grew:
            problems.append(
                f"the bar is {measurement.bar_height}px tall for {measurement.bar_content_height}px of chips: "
                "it takes the height the results should have"
            )
        return problems
    if measurement.bar_grew:
        problems.append(
            f"the bar is {measurement.bar_height}px tall for {measurement.bar_content_height}px of chips: "
            "it takes the height the results should have"
        )
    if not measurement.chip_rows:
        problems.append("no chip row is visible: the bar holds height it does not fill")
    if measurement.gap_above_content != assembly.pane.spacing and not assembly.controls_between:
        problems.append(
            f"the results start {measurement.gap_above_content}px below the bar, not the "
            f"{assembly.pane.spacing}px the pane documents"
        )
    if measurement.gap_below_content < 0:
        problems.append(
            f"the results run {abs(measurement.gap_below_content)}px past the bottom of their pane: "
            "the footer is out of reach"
        )
    results = assembly.results()
    if isinstance(results, QTableView) and measurement.rows_visible < 1:
        problems.append(f"the table shows no whole row: {measurement.results_height}px of viewport")
    if results is not None and not isinstance(results, QTableView) and measurement.results_height < PLOT_MIN_HEIGHT:
        problems.append(
            f"the results are {measurement.results_height}px tall, under the {PLOT_MIN_HEIGHT}px a plot needs"
        )
    problems.extend(f"label cut off: {text!r}" for text in measurement.label_cut)
    return problems


def _graph(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Graph Viewer, which adds its own plot at each load."""
    from fpdb_3_legacy.GuiGraphViewer import GuiGraphViewer

    page = GuiGraphViewer(corpus.db.sql, corpus.config, None, colors=GRAPH_COLORS)
    return page, lambda: page.generateGraph(None), lambda: page.plot_widget


def _tourney_graph(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Tournament Graph Viewer, whose ICM checkbox sits between the bar and the canvas."""
    from fpdb_3_legacy.GuiTourneyGraphViewer import GuiTourneyGraphViewer

    page = GuiTourneyGraphViewer(corpus.db.sql, corpus.config, None, colors=GRAPH_COLORS)
    return page, lambda: page.generateGraph(None), lambda: page.plot_widget


def _session_viewer(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Session Viewer, whose results side is its own splitter of a canvas and a table."""
    from fpdb_3_legacy.GuiSessionViewer import GuiSessionViewer

    page = GuiSessionViewer(corpus.config, corpus.db.sql, None, None, colors=GRAPH_COLORS)
    return page, lambda: page.refreshStats(None), lambda: page.plot_widget


def _hand_viewer(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Hand Viewer, which reads the hands of the hero named in its sidebar."""
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    page = GuiHandViewer(corpus.config, corpus.db.sql, None)
    return page, lambda: page.loadHands(False), lambda: page.hand_list_pane


def _tour_hand_viewer(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Tournament Hand Viewer, the same shape over tournament hands."""
    from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

    page = TourHandViewer(corpus.config, corpus.db.sql, None)
    return page, lambda: page.loadHands(False), lambda: page.hand_list_pane


def _opponents(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Opponents Report, with its minimum-hands selector lowered to the corpus' one hand."""
    from fpdb_3_legacy.GuiOpponentsReport import GuiOpponentsReport

    page = GuiOpponentsReport(corpus.config, corpus.db.sql, None)
    page.minhands_spin.setValue(1)
    return page, lambda: page.refreshStats(None), lambda: page.view


def _ring_stats(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Ring Player Stats, whose four views sit in the stacked widget that takes the growth."""
    from fpdb_3_legacy.GuiRingPlayerStats import GuiRingPlayerStats

    page = GuiRingPlayerStats(corpus.config, corpus.db.sql, None)

    def results_tabs() -> QWidget | None:
        """The tabs the refresh fills; the report replaces their contents, not the widget."""
        return page.stats_tabs

    return page, lambda: page.refreshStats(None), results_tabs


def _tourney_stats(corpus: Corpus) -> tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]:
    """Tournament Player Stats, whose placeholder page is what an unloaded report shows."""
    from fpdb_3_legacy.GuiTourneyPlayerStats import GuiTourneyPlayerStats

    page = GuiTourneyPlayerStats(corpus.config, corpus.db, corpus.db.sql, None)

    def refresh_pages() -> None:
        """Ask the report to load again, as its own refresh button does."""
        page.refreshStats()

    def results_pages() -> QWidget | None:
        """The stacked pages a load fills: the placeholder first, the results after."""
        return page._pages  # noqa: SLF001 - the pages are the results

    return page, refresh_pages, results_pages


#: The eight reports of the filters, and how to assemble each one on the corpus.
SCREENS: Final[dict[str, Callable[[Corpus], tuple[QWidget, Callable[[], None], Callable[[], QWidget | None]]]]] = {
    "graph viewer": _graph,
    "hand viewer": _hand_viewer,
    "opponents report": _opponents,
    "ring player stats": _ring_stats,
    "session viewer": _session_viewer,
    "tournament graph viewer": _tourney_graph,
    "tournament hand viewer": _tour_hand_viewer,
    "tournament player stats": _tourney_stats,
}


class _Recording:
    """Patch a report's empty state so a screen records it instead of blocking on a dialog."""

    def __init__(self, assembly: Assembly) -> None:
        from unittest.mock import patch

        def record(*args: Any, **_kwargs: Any) -> None:
            assembly.popups.append(str(args[1] if len(args) > 1 else args))

        self._patch = patch(POPUP_TARGETS[assembly.name], record)

    def __enter__(self) -> None:
        self._patch.start()

    def __exit__(self, *_exc: object) -> None:
        self._patch.stop()


def assemble(
    name: str,
    corpus: Corpus,
    *,
    chips: tuple[tuple[str, str], ...] | None = CHIPS,
    load: bool = True,
) -> Assembly:
    """Build one report screen on the corpus, select its hero, and load its results.

    ``chips`` replaces what the load put in the bar: the geometry checks need a bar of a
    known width whatever the corpus resolves to. ``None`` keeps the chips the load
    published, which is what a screenshot has to show -- a fixed "Currency: USD" above a
    population holding euros too is a picture that contradicts its own numbers.
    """
    application()  # every report builds widgets: the application has to exist first
    page, reload_page, results = SCREENS[name](corpus)
    assembly = Assembly(
        name=name,
        page=page,
        chips_bar=page.report_layout.chips_bar,
        pane=page.report_layout,
        sidebar=page.widget(0),
        results=results,
        reload=reload_page,
        hero=ALIAS_HEROES.get(name, "profile"),
        controls_between=name in CONTROLLED,
    )
    _select_hero(assembly)
    if load:
        with _Recording(assembly):
            assembly.reload()
        wait_loaded(assembly)
    if chips is not None:
        assembly.set_chips(chips)
    return assembly


def shown_chips(assembly: Assembly) -> list[str]:
    """The text of the chips the bar shows now, in their order."""
    return [chip.text for chip in getattr(assembly.chips_bar, "chips", ())]


def _select_hero(assembly: Assembly) -> None:
    """Resolve the corpus' hero in the screen's own filters."""
    filters = assembly.page.filters
    if assembly.hero == "profile":
        select_hero(filters)
        return
    room = ALIAS_HEROES[assembly.name]
    for index in range(filters.heroList.count()):
        data = filters.heroList.itemData(index)
        if isinstance(data, tuple) and data[:2] == ("site_alias", room):
            filters.heroList.setCurrentIndex(index)
            return
    raise LookupError(f"{assembly.name}: these filters offer no hero on {room}")


def reload(assembly: Assembly) -> None:
    """Apply again what the sidebar says, the way the report's own button does."""
    with _Recording(assembly):
        assembly.reload()
    wait_loaded(assembly)


@contextlib.contextmanager
def long_translations(suffix: str = " — traduction nettement plus longue"):
    """Make every translated string longer, as a real catalogue can.

    The sidebar, the bar and the page titles are laid out from their text, so a language
    whose words are longer than English is the case a width budget breaks on. Rather than
    depend on one catalogue being installed, the builtin ``_`` that
    :func:`fpdb_3_legacy.i18n.gettext` reads gets a translator that lengthens every string.
    """
    import builtins

    previous = getattr(builtins, "_", None)
    setattr(builtins, "_", lambda message: message + suffix if isinstance(message, str) and message else message)
    try:
        yield
    finally:
        if previous is None:
            with contextlib.suppress(AttributeError):
                delattr(builtins, "_")
        else:
            setattr(builtins, "_", previous)


def select_currency(filters: Any, currency: str) -> None:
    """Keep one currency checked, so a money total is not a sum of two currencies."""
    for name, checkbox in filters.cbCurrencies.items():
        checkbox.setChecked(name == currency)


def close(assembly: Assembly) -> None:
    """Let a screen go without leaving its windows or its workers behind."""
    page = assembly.page
    with contextlib.suppress(Exception):
        page.close()
    shutdown = getattr(page, "shutdown_workers", None)
    if callable(shutdown):
        with contextlib.suppress(Exception):
            shutdown()
    with contextlib.suppress(Exception):
        page.deleteLater()
    application().processEvents()


__all__ = [
    "ALIAS_HEROES",
    "Assembly",
    "CHIPS",
    "CONTROLLED",
    "CURVES",
    "Measurement",
    "PLOT_MIN_HEIGHT",
    "SCREENS",
    "SIDEBAR_WIDTHS",
    "SIZES",
    "application",
    "assemble",
    "chip_rows",
    "close",
    "cut_labels",
    "long_translations",
    "measure",
    "reload",
    "rows_visible",
    "select_currency",
    "settle",
    "stack_problems",
    "viewport_observation",
    "viewport_problems",
]
