"""The twelve #951 counter-audit cases, adapted to the repository Qt fixtures.

The nine preset cases retain the original view/theme combinations. The three
session cases check the assembled first display. Diagnostic hide/wrap probes
remain in the independent audit and are not acceptance prerequisites here.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QScrollArea, QToolButton

from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(scope="module")
def populated(tmp_path_factory, qapp):
    assert qapp is not None
    return build_corpus(tmp_path_factory.mktemp("fpdb951"))


def measure(report):
    report.show(1280, 800)
    report.set_sidebar_width(320)
    for _ in range(4):
        screens.settle()
    scroll = report.sidebar.findChild(QScrollArea, "filterSidebar")
    assert scroll is not None and scroll.isVisible()
    button = report.page.filters.findChild(QToolButton, "presetActions")
    assert button is not None and button.isVisible()
    assert report.page.width() == 1280 and report.page.height() == 800
    assert report.sidebar.width() == 320
    viewport = scroll.viewport()
    horizontal_scrollbar = scroll.horizontalScrollBar()
    horizontal_scrollbar.setValue(horizontal_scrollbar.minimum())
    screens.settle()
    left = button.mapTo(viewport, QPoint()).x()
    return {
        "viewport": viewport.width(),
        "content": scroll.widget().width(),
        "overflow": horizontal_scrollbar.maximum() - horizontal_scrollbar.minimum(),
        "visible": horizontal_scrollbar.isVisible(),
        "left": left,
        "right_exclusive": left + button.width(),
    }


@pytest.mark.parametrize("theme", [None, "dark_teal.xml", "light_teal.xml"])
@pytest.mark.parametrize("name", ["hand viewer", "tournament hand viewer", "graph viewer"])
def test_essential_presets_fit_at_320(populated, name, theme):
    """The main sidebar must expose preset actions without scrolling sideways."""
    manager = ThemeManager()
    original_theme = manager.get_qt_material_theme()
    original_density = manager.get_filter_density()
    with application_state():
        try:
            manager.set_filter_density("compact", save=False)
            if theme:
                manager.set_qt_material_theme(theme, save=False)
            report = screens.assemble(name, populated, chips=None)
            try:
                baseline = measure(report)
                print(name, theme, "assembled", baseline)
                assert baseline["left"] >= 0 and baseline["right_exclusive"] <= baseline["viewport"], baseline
                assert not baseline["visible"] and baseline["overflow"] == 0, baseline
            finally:
                screens.close(report)
        finally:
            manager.set_filter_density(original_density, save=False)
            if theme:
                manager.set_qt_material_theme(original_theme, save=False)


@pytest.mark.parametrize("theme", [None, "dark_teal.xml", "light_teal.xml"])
def test_session_uses_requested_viewport(populated, theme):
    """Distinguish a passing vertical stack from a window wider than the target."""
    manager = ThemeManager()
    original_theme = manager.get_qt_material_theme()
    with application_state():
        try:
            if theme:
                manager.set_qt_material_theme(theme, save=False)
            report = screens.assemble("session viewer", populated, chips=None)
            try:
                def dimensions():
                    for _ in range(3):
                        report.show(1280, 800)
                        report.set_sidebar_width(320)
                        screens.settle()
                    return (report.page.width(), report.page.height(), report.sidebar.width())

                initial = dimensions()
                print("Session", theme, "assembled", initial)
                assert initial == (1280, 800, 320)
                assert report.page.summary_label.wordWrap()
            finally:
                screens.close(report)
        finally:
            if theme:
                manager.set_qt_material_theme(original_theme, save=False)
