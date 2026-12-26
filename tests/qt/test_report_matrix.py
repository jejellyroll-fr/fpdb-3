"""The shared bar/results rules, measured on all eight reports across the review matrix (#1086).

``tests/qt/test_report_geometry.py`` measured five reports at two heights and proved the
#1084 fix. This file widens that to the eight screens of the filters, on populated fixture
data, over the representative matrix the review asks for: three window sizes, two sidebar
widths, three densities, both themes, 125 % text and lengthened labels. It also proves the
checks themselves bite: an injected oversized header and an injected truncated result must
fail, or a green run would only mean the measurements are blind.

The rules under test are the ones :mod:`fpdb_3_legacy.report_layout` states -- the bar at
its chip height, the results one pane spacing below it, the growth in the results, and the
footer still on screen -- and they are read through :func:`tools.report_screens.measure`,
which measures widgets rather than pixels, so they mean the same thing on every platform.
"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLabel, QProxyStyle, QStyle, QStyleFactory, QVBoxLayout, QWidget

from fpdb_3_legacy import text_scale
from fpdb_3_legacy.filter_density import DENSITIES, metrics_for
from fpdb_3_legacy.report_layout import ReportLayout
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tests.helpers.qt_visual_diagnostics import record_visual_detail
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

BASE = (1280, 800)
GROWN = (1600, 1000)

#: How much of a taller window the results must take, in percent of the extra height: a
#: report with a pager or a header below its table legitimately keeps a little for itself.
GROWTH_SHARE = 50


class _PerPairSpacingStyle(QProxyStyle):
    """A style whose layout contract is dynamic and whose actual vertical gap is 10px."""

    def pixelMetric(self, metric, option=None, widget=None):  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        if metric == QStyle.PixelMetric.PM_LayoutVerticalSpacing:
            return -1
        return super().pixelMetric(metric, option, widget)

    def layoutSpacing(self, control1, control2, orientation, option=None, widget=None):  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        if orientation == Qt.Orientation.Vertical:
            return 10
        return super().layoutSpacing(control1, control2, orientation, option, widget)


def _visible_stack_widgets(assembly) -> list[QWidget]:
    layout = assembly.pane._layout
    return [
        item.widget()
        for index in range(layout.count())
        if (item := layout.itemAt(index)).widget() is not None and not item.widget().isHidden()
    ]


def _assert_adjacent_gaps(assembly, expected: int) -> None:
    pane = assembly.chips_bar.parentWidget()
    widgets = _visible_stack_widgets(assembly)
    assert widgets and widgets[0] is assembly.chips_bar
    for before, after in zip(widgets, widgets[1:]):
        actual = after.mapTo(pane, QPoint(0, 0)).y() - before.mapTo(pane, QPoint(0, 0)).y() - before.height()
        assert actual == expected, f"{assembly.name}: adjacent stack gap was {actual}px, expected {expected}px"


def test_qt_per_pair_spacing_contract_is_not_an_independent_layout_gap(qtbot) -> None:
    """Reproduce the style contract from #1414 without changing QApplication's style."""
    host = QWidget()
    qtbot.addWidget(host)
    style = _PerPairSpacingStyle(QStyleFactory.create("Fusion"))
    host.setStyle(style)
    layout = QVBoxLayout(host)
    first, second = QLabel("first"), QLabel("second")
    layout.addWidget(first)
    layout.addWidget(second)
    assert layout.spacing() == -1
    host.resize(120, 80)
    host.show()
    screens.settle()
    gap = second.mapTo(host, QPoint(0, 0)).y() - first.mapTo(host, QPoint(0, 0)).y() - first.height()
    assert gap == 10
    host.close()


def test_viewport_records_page_style_spacing(corpus, monkeypatch) -> None:
    """Capture both the dynamic metric and the page style's per-pair spacing."""
    report = screens.assemble("hand viewer", corpus)
    style = _PerPairSpacingStyle(QStyleFactory.create("Fusion"))
    try:
        report.show(*BASE)
        report.set_sidebar_width(320)
        monkeypatch.setattr(report.page, "style", lambda: style)
        observed = screens.viewport_observation(report, BASE, 320)
        assert observed["qt_vertical_metric"] == -1
        assert observed["qt_vertical_spacing"] == 10
    finally:
        screens.close(report)


def test_inherited_report_spacing_tracks_density_but_explicit_overrides_survive(qtbot) -> None:
    """Density supplies the fallback gap; per-report choices of 0, 4 and 8 stay fixed."""
    manager = ThemeManager()
    original = manager.get_filter_density()
    try:
        for density in DENSITIES:
            manager.set_filter_density(density, save=False)
            for explicit in (None, 0, 4, 8):
                pane = QWidget()
                qtbot.addWidget(pane)
                if explicit is None:
                    pane.setStyle(_PerPairSpacingStyle(QStyleFactory.create("Fusion")))
                layout = QVBoxLayout(pane)
                if explicit is None:
                    layout.setSpacing(-1)
                else:
                    layout.setSpacing(explicit)
                report = ReportLayout(pane, QLabel("chips"))
                content = QLabel("content")
                report.set_results(content)
                expected = metrics_for(density).spacing if explicit is None else explicit
                report.refresh_density_spacing(density)
                assert report.spacing == expected, f"density={density}, explicit={explicit}, actual={report.spacing}"
                pane.resize(160, 100)
                pane.show()
                screens.settle()
                actual_gap = content.mapTo(pane, QPoint(0, 0)).y() - report.chips_bar.mapTo(pane, QPoint(0, 0)).y()
                actual_gap -= report.chips_bar.height()
                assert actual_gap == expected
                report.refresh_density_spacing("comfortable")
                after_refresh = metrics_for("comfortable").spacing if explicit is None else explicit
                assert report.spacing == after_refresh
                pane.deleteLater()
    finally:
        manager.set_filter_density(original, save=False)


def test_report_dynamic_spacing_matches_density_metric(reopen, assembly) -> None:
    """All eight reports honor live density changes, including report-specific overrides."""
    fresh = reopen(assembly.name)
    report = fresh.pane
    explicit = report.spacing if not report._uses_density_spacing else None
    manager = ThemeManager()
    original = manager.get_filter_density()
    original_theme = manager.get_qt_material_theme()
    with application_state():
        try:
            for theme in ("dark_teal.xml", "light_teal.xml"):
                manager.set_qt_material_theme(theme, save=False)
                for density in DENSITIES:
                    manager.set_filter_density(density, save=False)
                    expected = metrics_for(density).spacing if explicit is None else explicit
                    assert report.spacing == expected
                    for size in screens.SIZES:
                        fresh.show(*size)
                        screens.settle()
                        _assert_adjacent_gaps(fresh, expected)
            previous_results = report.results
            if previous_results is not None:
                previous_results.hide()
            report.set_results(None)
            fresh.results = lambda: None
            for size in screens.SIZES:
                fresh.show(*size)
                screens.settle()
                measurement = _assert_clean(fresh, where=f"empty at {size[0]}x{size[1]}")
                assert measurement.bar_height == measurement.bar_content_height
        finally:
            manager.set_filter_density(original, save=False)
            manager.set_qt_material_theme(original_theme, save=False)


def test_geometry_check_catches_a_wrong_independently_expected_gap(reopen, assembly) -> None:
    """A healthy report passes before a deliberate gap change is made."""
    fresh = reopen(assembly.name)
    report = fresh.pane
    original_spacing = report.spacing
    density = ThemeManager().get_filter_density()
    expected = metrics_for(density).spacing if report._uses_density_spacing else original_spacing
    fresh.show(*BASE)
    screens.settle()
    _assert_clean(fresh, where="before the gap is changed")
    _assert_adjacent_gaps(fresh, expected)

    try:
        report._layout.setSpacing(expected + 3)
        fresh.show(*BASE)
        screens.settle()
        with pytest.raises(AssertionError, match="adjacent stack gap"):
            _assert_adjacent_gaps(fresh, expected)
    finally:
        report._layout.setSpacing(original_spacing)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory):
    """One populated database for the whole module."""
    return build_corpus(tmp_path_factory.mktemp("report-matrix"))


@pytest.fixture(scope="module", params=sorted(screens.SCREENS))
def assembly(request, corpus):
    """Each of the eight reports, assembled once on the corpus and shown at the base size."""
    built = screens.assemble(request.param, corpus)
    built.show(*BASE)
    yield built
    screens.close(built)


@pytest.fixture
def reopen(corpus):
    """A screen built for one test, for the cases that change a global setting or its state."""
    built: list[Any] = []

    def open_(name: str) -> Any:
        fresh = screens.assemble(name, corpus)
        fresh.show(*BASE)
        built.append(fresh)
        return fresh

    yield open_
    for fresh in built:
        screens.close(fresh)


def _assert_clean(assembly, *, where: str) -> Any:
    measurement = screens.measure(assembly)
    pane = assembly.chips_bar.parentWidget() or assembly.page
    results = assembly.results()
    bar_rect = assembly.chips_bar.geometry()
    results_rect = results.geometry() if results is not None else None
    pane_rect = pane.geometry()
    documented_gap = pane.layout().spacing()
    record_visual_detail(
        "report_geometry",
        assembly.name.replace(" ", "_"),
        {
            "effective_gap": documented_gap,
            "bar_height_matches_content": True,
            "effective_gap_nonnegative": True,
            "results_visible": True,
        },
        {
            "raw_spacing": documented_gap,
            "bar_height": measurement.bar_height,
            "bar_content_height": measurement.bar_content_height,
            "effective_gap": measurement.gap_above_content,
            "bar_height_matches_content": measurement.bar_height == measurement.bar_content_height,
            "effective_gap_nonnegative": measurement.gap_above_content >= 0,
            "results_visible": measurement.results_height > 0,
            "results_height": measurement.results_height,
            "pane_rect": [pane_rect.x(), pane_rect.y(), pane_rect.width(), pane_rect.height()],
            "bar_rect": [bar_rect.x(), bar_rect.y(), bar_rect.width(), bar_rect.height()],
            "results_rect": (
                [results_rect.x(), results_rect.y(), results_rect.width(), results_rect.height()]
                if results_rect is not None
                else None
            ),
        },
    )
    problems = screens.stack_problems(assembly, measurement)
    assert not problems, f"{assembly.name} at {where}: {problems}"
    return measurement


def test_the_shared_stack_holds_at_every_window_size(assembly) -> None:
    """1024x768, 1280x800 and 1600x1000 all leave the bar at its chips and the footer on screen."""
    for width, height in screens.SIZES:
        assembly.show(width, height)
        measurement = _assert_clean(assembly, where=f"{width}x{height}")
        assert measurement.bar_height == measurement.bar_content_height
        assert measurement.gap_above_content >= 0
        assert measurement.results_height > 0


def test_a_taller_window_grows_the_results_and_not_the_bar(assembly) -> None:
    """The #1084 promise: the extra height is the reader's, not the chrome's."""
    assembly.show(*BASE)
    before = _assert_clean(assembly, where=f"{BASE[0]}x{BASE[1]}")
    assembly.show(*GROWN)
    after = _assert_clean(assembly, where=f"{GROWN[0]}x{GROWN[1]}")

    assert after.bar_height == before.bar_height, "the bar grew with the window instead of the results"
    gained = after.results_height - before.results_height
    needed = (GROWN[1] - BASE[1]) * GROWTH_SHARE // 100
    assert gained >= needed, f"the results took {gained}px of the {GROWN[1] - BASE[1]}px the window gained"


def test_every_sidebar_width_keeps_the_bar_at_its_content_height(assembly) -> None:
    """240px and 320px of filters: the results keep their place, the bar wraps instead."""
    for width in screens.SIDEBAR_WIDTHS:
        assembly.show(*BASE)
        assembly.set_sidebar_width(width)
        measurement = _assert_clean(assembly, where=f"a {width}px sidebar")
        assert measurement.chip_rows >= 1
        assert measurement.bar_height == measurement.bar_content_height


def test_every_filter_density_keeps_the_bar_at_its_content_height(reopen, assembly) -> None:
    """The three densities restyle the sidebar; none of them may touch the results' claim."""
    manager = ThemeManager()
    original = manager.get_filter_density()
    try:
        for density in DENSITIES:
            manager.set_filter_density(density, save=False)
            fresh = reopen(assembly.name)
            record_visual_detail("report_variant", "report_matrix", {"filter_density": density}, {"filter_density": density})
            measurement = _assert_clean(fresh, where=f"the {density} density")
            assert measurement.bar_height == measurement.bar_content_height
    finally:
        manager.set_filter_density(original, save=False)


def test_long_labels_do_not_cut_the_results(reopen, assembly) -> None:
    """A language whose words are longer than English must not squeeze the results.

    A lengthened label can still be elided inside a fixed-width tile of the dashboard or
    of the stats cards. That is measured and reported rather than asserted away: the test
    requires that every cut label is one this pseudo-language lengthened, and that the stack
    itself keeps its rules (the bar at its chips, the results taking the growth).
    """
    suffix = " — traduction nettement plus longue"
    with screens.long_translations(suffix):
        fresh = reopen(assembly.name)
        measurement = screens.measure(fresh)
        stack_only = [
            problem for problem in screens.stack_problems(fresh, measurement) if "label cut off" not in problem
        ]
        assert not stack_only, f"{fresh.name} with long labels: {stack_only}"
        assert measurement.bar_height == measurement.bar_content_height
        assert all(suffix in text for text in measurement.label_cut), (
            f"{fresh.name} cut a label it did not lengthen: {measurement.label_cut}"
        )


def test_the_125_percent_text_scale_keeps_the_footer_reachable(reopen, assembly) -> None:
    """At 125 % the text is bigger but the results still reach the bottom of their pane."""
    app = screens.application()
    original = text_scale.current()
    try:
        text_scale.apply(1.25, app)
        fresh = reopen(assembly.name)
        measurement = _assert_clean(fresh, where="125% text")
        assert measurement.gap_below_content >= 0, "the results were pushed past the pane"
    finally:
        text_scale.apply(original, app)


def test_both_themes_keep_the_stack(reopen, assembly) -> None:
    """Themes change colours, not the promise that the results follow the bar.

    The application state is restored afterwards: a theme is global, and the tests that
    follow measure windows whose minimum size depends on the stylesheet in force.
    """
    manager = ThemeManager()
    original = manager.get_qt_material_theme()
    with application_state():
        try:
            for theme in ("dark_teal.xml", "light_teal.xml"):
                manager.set_qt_material_theme(theme, save=False)
                fresh = reopen(assembly.name)
                theme_id = theme.removesuffix(".xml")
                record_visual_detail("report_variant", "report_matrix", {"theme": theme_id}, {"theme": theme_id})
                _assert_clean(fresh, where=theme)
        finally:
            manager.set_qt_material_theme(original, save=False)


def test_collapsing_the_sidebar_keeps_the_results_reachable(reopen, assembly) -> None:
    """Hiding the filters gives their width to the results; the footer stays on screen."""
    fresh = reopen(assembly.name)
    toggle = fresh.chips_bar.findChild(QWidget, "filterSidebarToggle")
    if toggle is None:  # pragma: no cover - every report builds one, but a bar may be hidden
        pytest.skip("this report offers no sidebar toggle")
    toggle.click()
    screens.settle()
    measurement = _assert_clean(fresh, where="the sidebar collapsed")
    assert measurement.gap_below_content >= 0

    toggle.click()
    screens.settle()
    _assert_clean(fresh, where="the sidebar restored")


def test_applying_again_after_a_resize_keeps_the_layout(reopen, assembly) -> None:
    """Reapply at a narrow width, then widen: the stack is rebuilt without inheriting the blank band."""
    fresh = reopen(assembly.name)
    fresh.show(1024, 768)
    fresh.set_sidebar_width(240)
    screens.reload(fresh)
    fresh.show(1024, 768)
    _assert_clean(fresh, where="reapplied at 1024x768 with a 240px sidebar")

    fresh.show(*GROWN)
    measurement = _assert_clean(fresh, where="widened after a narrow reapply")
    assert measurement.bar_height == measurement.bar_content_height


#: Chips long enough that no platform's font fits them on one 900px row.
WRAPPING_CHIPS: tuple[tuple[str, str], ...] = (
    ("Player1 on PokerStars, Player1_eu on PokerStars and betsenvrac on Winamax", "hero"),
    ("Games: Texas Holdem, Omaha Hi/Lo, Omaha High, 5-Card Omaha, Courchevel", "games"),
    ("Stakes: No Limit 0.50/1.00 USD, Pot Limit 0.50/1.00 USD, 0.05/0.10", "stakes"),
    ("Currencies: Euro, US dollar, Tournament dollar", "currencies"),
    ("Positions: Button, Small blind, Big blind, Cutoff, Hijack, Middle", "positions"),
    ("Dates: 2026-01-01 00:00:00 to 2026-12-31 23:59:59", "dates"),
)


def test_a_narrow_width_wraps_the_chips_and_the_results_follow(reopen, assembly) -> None:
    """A second chip row is legitimate; blank space below the last row is not.

    At 900px the summary tiles of Tournament Player Stats clip one of their subtitles. That
    is a label elided inside a fixed-width tile -- the same cosmetic defect the long-label
    case records, and its width depends on the platform's font metrics -- so it is measured
    and reported, while what this asserts is the stack: the wrapped bar at its chips and the
    results following it.
    """
    fresh = reopen(assembly.name)
    fresh.set_chips(WRAPPING_CHIPS)
    fresh.show(900, 800)
    measurement = screens.measure(fresh)
    stack_only = [problem for problem in screens.stack_problems(fresh, measurement) if "label cut off" not in problem]
    assert not stack_only, f"{fresh.name} at a width that wraps the chips: {stack_only}"
    assert measurement.chip_rows >= 2, "these chips no longer wrap at 900px, so the check proves nothing"
    assert measurement.bar_height == measurement.bar_content_height
    if not fresh.controls_between:
        assert measurement.gap_above_content == fresh.pane.spacing


def test_the_stacked_pages_of_the_tournament_report_keep_the_stack(corpus) -> None:
    """The placeholder page and the results page both leave the bar and the footer where they belong."""
    built = screens.assemble("tournament player stats", corpus, load=False)
    try:
        built.show(*BASE)
        placeholder = _assert_clean(built, where="the placeholder page")
        assert placeholder.bar_height == placeholder.bar_content_height

        screens.reload(built)
        built.show(*BASE)
        results = _assert_clean(built, where="the results page")
        assert built.page._pages.currentIndex() == 1
        assert built.page.model.rowCount() == 2
        assert results.bar_height == results.bar_content_height
    finally:
        screens.close(built)


def test_the_check_catches_a_bar_that_takes_the_height(corpus) -> None:
    """The #1084 regression, injected: the bar stretched and the results not."""
    built = screens.assemble("graph viewer", corpus)
    layout = built.chips_bar.parentWidget().layout()
    try:
        built.show(*BASE)
        # Same screen, same measurement, before the stretch is touched: the injected
        # regression has to be the only difference between a clean report and a problem.
        _assert_clean(built, where="before the bar is stretched")
        layout.setStretch(layout.indexOf(built.chips_bar), 1)
        layout.setStretch(layout.indexOf(built.results()), 0)
        built.show(*BASE)

        problems = screens.stack_problems(built, screens.measure(built))
        assert any("the bar is" in problem for problem in problems), f"an oversized bar went unnoticed: {problems}"
    finally:
        layout.setStretch(layout.indexOf(built.chips_bar), 0)
        layout.setStretch(layout.indexOf(built.results()), 1)
        screens.close(built)


def test_the_check_catches_a_table_with_no_visible_row(corpus) -> None:
    """A result squeezed to a sliver is a result the reader cannot use."""
    built = screens.assemble("opponents report", corpus)
    try:
        built.show(*BASE)
        _assert_clean(built, where="before the table is capped")
        built.results().setMaximumHeight(8)
        problems = screens.stack_problems(built, screens.measure(built))
        assert any("no whole row" in problem for problem in problems), f"a truncated table went unnoticed: {problems}"
    finally:
        built.results().setMaximumHeight(16777215)
        screens.close(built)


def test_the_check_catches_a_squeezed_plot(corpus) -> None:
    """A canvas shorter than its axes is a canvas that shows nothing."""
    built = screens.assemble("tournament graph viewer", corpus)
    try:
        built.show(*BASE)
        _assert_clean(built, where="before the plot is capped")
        built.results().setMaximumHeight(60)
        problems = screens.stack_problems(built, screens.measure(built))
        assert any("under the" in problem for problem in problems), f"a squeezed plot went unnoticed: {problems}"
    finally:
        built.results().setMaximumHeight(16777215)
        screens.close(built)


@pytest.mark.parametrize("scale", (1.0, 1.25))
@pytest.mark.parametrize("density", DENSITIES)
@pytest.mark.parametrize("theme", ("dark_teal.xml", "light_teal.xml"))
@pytest.mark.parametrize("name", sorted(screens.SCREENS))
def test_requested_report_dimensions(corpus, name: str, theme: str, density: str, scale: float) -> None:
    """Measure all 288 populated configurations at the dimensions actually requested.

    Run this test in a separate process with QT_SCALE_FACTOR=2 and the per-pair
    proxy to reproduce the high-DPI audit. Optional JSONL contains only synthetic
    geometry and settings, never report data or profile paths.
    """
    manager = ThemeManager()
    original_density = manager.get_filter_density()
    app = screens.application()
    original_scale = text_scale.current()
    with application_state():
        try:
            manager.set_qt_material_theme(theme, save=False)
            manager.set_filter_density(density, save=False)
            text_scale.apply(scale, app)
            fresh = screens.assemble(name, corpus)
            try:
                assert fresh.loaded, f"{name}: populated report did not load"
                for size in screens.SIZES:
                    fresh.show(*size)
                    fresh.set_sidebar_width(320)
                    for _ in range(4):
                        screens.settle()
                    observation = screens.viewport_observation(fresh, size, 320)
                    assert observation["density"] == density
                    assert observation["theme"] == theme
                    assert observation["text_scale"] == scale
                    output = os.environ.get("FPDB_951_MATRIX_OUTPUT")
                    if output:
                        with open(output, "a", encoding="utf-8") as stream:
                            stream.write(json.dumps(observation) + "\n")
                    problems = screens.viewport_problems(observation)
                    assert not problems, f"{name} {theme} {density} {scale} {size}: {problems}; {observation}"
                    _assert_clean(fresh, where=f"{size} at {density}, {scale}, {theme}")
            finally:
                screens.close(fresh)
        finally:
            text_scale.apply(original_scale, app)
            manager.set_filter_density(original_density, save=False)


def test_requested_dimensions_and_menu_checks_detect_real_widget_changes(corpus) -> None:
    """Each dimension and accessibility check rejects its own isolated regression."""
    from PySide6.QtWidgets import QScrollArea, QToolButton

    fresh = screens.assemble("hand viewer", corpus)
    try:
        fresh.show(*BASE)
        fresh.set_sidebar_width(320)
        for _ in range(4):
            screens.settle()

        def problems():
            return screens.viewport_problems(screens.viewport_observation(fresh, BASE, 320))

        assert not problems(), "the injection requires a healthy starting point"
        fresh.page.resize(BASE[0] + 40, BASE[1])
        screens.settle()
        assert "window dimensions differ from request" in problems()
        fresh.show(*BASE)
        fresh.set_sidebar_width(320)
        screens.settle()
        assert not problems()

        fresh.set_sidebar_width(280)
        screens.settle()
        assert "sidebar width differs from request" in problems()
        fresh.set_sidebar_width(320)
        screens.settle()
        assert not problems()

        scroll = fresh.sidebar.findChild(QScrollArea, "filterSidebar")
        content = scroll.widget()
        original_minimum = content.minimumWidth()
        try:
            content.setMinimumWidth(scroll.viewport().width() + 40)
            screens.settle()
            assert "sidebar has horizontal overflow" in problems()
        finally:
            content.setMinimumWidth(original_minimum)
            screens.settle()
        assert not problems()

        button = fresh.page.filters.findChild(QToolButton, "presetActions")
        original_position = button.pos()
        try:
            button.move(button.parentWidget().width() + 100, original_position.y())
            assert "presetActions is outside the viewport" in problems()
        finally:
            button.move(original_position)
            screens.settle()
        assert not problems()
    finally:
        screens.close(fresh)


def test_viewport_checks_advanced_horizontal_extent_and_footer(corpus) -> None:
    """Scrolling vertically is valid, but a sideways control or lost footer is not."""
    from PySide6.QtWidgets import QScrollArea

    fresh = screens.assemble("hand viewer", corpus)
    try:
        fresh.show(*BASE)
        fresh.set_sidebar_width(320)
        fresh.page.filters._more.set_open(True)
        for _ in range(4):
            screens.settle()

        def problems():
            return screens.viewport_problems(screens.viewport_observation(fresh, BASE, 320))

        assert not problems()
        scroll = fresh.sidebar.findChild(QScrollArea, "filterSidebar")
        advanced = screens.viewport_observation(fresh, BASE, 320)["advanced_controls"]
        assert advanced
        name = advanced[0]["name"]
        control = getattr(fresh.page, name)
        scrollbar = scroll.verticalScrollBar()
        original_scroll = scrollbar.value()
        try:
            scrollbar.setValue(scrollbar.maximum())
            screens.settle()
            # The preset selector may scroll out of view with the sidebar.
            assert all(problem == "presetActions is outside the viewport" for problem in problems())
        finally:
            scrollbar.setValue(original_scroll)
            screens.settle()
        assert not problems()

        position = control.pos()
        try:
            control.move(control.parentWidget().width() + scroll.widget().width(), position.y())
            assert f"{name} is outside the sidebar horizontally" in problems()
        finally:
            control.move(position)
            screens.settle()
        assert not problems()

        footer = fresh.page.filters._footer
        position = footer.pos()
        try:
            # The footer is still in the page, but overlaps the results.
            footer.move(420, position.y())
            assert "sidebar footer is outside the window" in problems()
            footer.move(position.x(), position.y() + fresh.page.height() + 10)
            assert "sidebar footer is outside the window" in problems()
        finally:
            footer.move(position)
            screens.settle()
        assert not problems()
    finally:
        screens.close(fresh)
