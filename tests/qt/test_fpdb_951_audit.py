"""The twelve #951 counter-audit cases, adapted to the repository Qt fixtures.

The nine preset cases retain the original view/theme combinations. The three
session cases check the assembled first display. Diagnostic hide/wrap probes
remain in the independent audit and are not acceptance prerequisites here.
"""

from __future__ import annotations

import builtins
import gettext
import io
import time
from contextlib import nullcontext
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea, QToolButton

from fpdb_3_legacy import text_scale
from fpdb_3_legacy.i18n_compile import generate_mo, parse_po
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(scope="module")
def populated(tmp_path_factory, qapp):
    assert qapp is not None
    return build_corpus(tmp_path_factory.mktemp("fpdb951"))


def _show_requested(report):
    report.show(1280, 800)
    report.set_sidebar_width(320)
    deadline = time.monotonic() + 5
    previous = None
    repeats = 0
    while time.monotonic() < deadline:
        QTest.qWait(1)
        actual = (report.page.width(), report.page.height(), report.sidebar.width())
        repeats = repeats + 1 if actual == previous else 0
        if repeats >= 3:
            break
        previous = actual
    else:
        pytest.fail(f"Qt layout did not stabilize: {previous}")
    return actual


def measure(report):
    assert _show_requested(report) == (1280, 800, 320)
    scroll = report.sidebar.findChild(QScrollArea, "filterSidebar")
    assert scroll is not None and scroll.isVisible()
    button = report.page.filters.findChild(QToolButton, "presetActions")
    assert button is not None and button.isVisible()
    viewport = scroll.viewport()
    horizontal_scrollbar = scroll.horizontalScrollBar()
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
                initial = _show_requested(report)
                print("Session", theme, "assembled", initial)
                assert initial == (1280, 800, 320)
                assert report.page.summary_label.wordWrap()
            finally:
                screens.close(report)
        finally:
            if theme:
                manager.set_qt_material_theme(original_theme, save=False)


@pytest.mark.parametrize("language", ["fr_FR", "de_DE", "es_ES", "long"])
def test_hand_viewer_translated_advanced_filters(populated, monkeypatch, qapp, language):
    """Translated advanced controls remain usable through the first resize back."""
    manager = ThemeManager()
    density, scale = manager.get_filter_density(), text_scale.current()
    if language == "long":
        translation = screens.long_translations()
    else:
        catalog = Path(__file__).resolve().parents[2] / "locale" / f"fpdb-{language}.po"
        translator = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(catalog))))
        monkeypatch.setattr(builtins, "_", translator.gettext, raising=False)
        translation = nullcontext()
    with application_state(), translation:
        try:
            manager.set_qt_material_theme("dark_teal.xml", save=False)
            manager.set_filter_density("compact", save=False)
            manager.set_text_scale(1.25, save=False)
            report = screens.assemble("hand viewer", populated, chips=None)
            try:
                original = report.page.filters.controller.displayed
                for size in ((1024, 768), (1600, 1000), (1024, 768)):
                    report.show(*size)
                    report.set_sidebar_width(320)
                    screens.settle()
                    observed = screens.viewport_observation(report, size, 320)
                    assert not screens.viewport_problems(observed), observed
                    assert observed["footer_visible"] and observed["status"] == "loaded"
                    assert report.page.filters.controller.displayed == original
                    assert report.page.applyAdvancedFilters.isEnabled()
            finally:
                screens.close(report)
        finally:
            text_scale.apply(scale, qapp)
            manager.set_filter_density(density, save=False)


@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_teal.xml"])
@pytest.mark.parametrize("scale", [1.0, 1.25])
@pytest.mark.parametrize("width", [240, 320])
def test_footer_reflows_after_caption_change(populated, qapp, theme, scale, width):
    """The first paint after a caption change must have room for the whole text."""
    manager = ThemeManager()
    density, original_scale = manager.get_filter_density(), text_scale.current()
    with application_state():
        try:
            manager.set_qt_material_theme(theme, save=False)
            manager.set_text_scale(scale, save=False)
            report = screens.assemble("hand viewer", populated, chips=None)
            try:
                report.show(1280, 800)
                report.set_sidebar_width(width)
                filters = report.page.filters
                buttons = (filters.Button1, filters.reset_button)
                screens.settle()
                paints = []

                class FirstPaint(QObject):
                    def eventFilter(self, watched, event):  # noqa: N802  # pylint: disable=invalid-name  # Qt API
                        if event.type() == QEvent.Type.Paint:
                            footer = filters._footer
                            contained = footer.rect().contains(watched.mapTo(footer, watched.rect().topLeft())) and (
                                footer.rect().contains(watched.mapTo(footer, watched.rect().bottomRight()))
                            )
                            paints.append((watched, watched.height(), watched.heightForWidth(watched.width()), contained))
                        return False

                trace = FirstPaint()
                for button in buttons:
                    button.installEventFilter(trace)
                try:
                    filters.Button1.setText("Charger les mains sélectionnées pour cette session")
                    filters.reset_button.setText("Réinitialiser tous les filtres sélectionnés")
                    deadline = time.monotonic() + 5
                    while len({id(button) for button, _, _, _ in paints}) < len(buttons) and time.monotonic() < deadline:
                        QTest.qWait(1)
                    assert {id(button) for button, _, _, _ in paints} == {id(button) for button in buttons}
                    assert all(height >= needed and contained for _, height, needed, contained in paints), paints
                finally:
                    for button in buttons:
                        button.removeEventFilter(trace)
                footer = filters._footer
                for button in buttons:
                    assert button.isVisible() and button.height() >= button.heightForWidth(button.width())
                    assert footer.rect().contains(button.mapTo(footer, button.rect().bottomRight()))
                    assert button.accessibleName() == button.text()
                assert report.sidebar.width() == width
            finally:
                screens.close(report)
        finally:
            text_scale.apply(original_scale, qapp)
            manager.set_filter_density(density, save=False)
