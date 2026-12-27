"""Long translated sidebar actions remain readable and within the panel (#951)."""

from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QScrollArea

import fpdb_3_legacy.Filters as filters_module
import fpdb_3_legacy.GuiSessionViewer as session_module
from fpdb_3_legacy import text_scale
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("theme", ("dark_teal.xml", "light_teal.xml"))
def test_session_long_actions_and_summary_fit(tmp_path, theme) -> None:
    corpus = build_corpus(tmp_path)
    translations = {
        "Refresh Filters": "Aktualisierung der verfügbaren Filter für die Handüberprüfung",
        "Reset filters": "Alle ausgewählten Filter auf die ursprünglichen Werte zurücksetzen",
        "Advanced options": "Erweiterte Filteroptionen für die aktuelle Berichtsansicht",
    }
    original_scale = text_scale.current()
    original_density = ThemeManager().get_filter_density()
    with (
        application_state(),
        patch.object(filters_module, "_", side_effect=lambda text: translations.get(text, text)),
        patch.object(session_module, "_", side_effect=lambda text: text + " — ausführliche Sitzungsübersicht"),
    ):
        app = screens.application()
        try:
            ThemeManager().set_qt_material_theme(theme, save=False)
            text_scale.apply(1.25, app)
            report = screens.assemble("session viewer", corpus, chips=None)
            try:
                report.page.filters.registerButton1Name("Sitzungsstatistik für die ausgewählten Filter aktualisieren")
                for width in (320, 480, 320):
                    report.show(1280, 800)
                    report.set_sidebar_width(width)
                    screens.settle()
                    scroll = report.sidebar.findChild(QScrollArea, "filterSidebar")
                    assert report.sidebar.width() == width
                    assert scroll.horizontalScrollBar().maximum() == 0
                    assert report.page.summary_label.wordWrap()
                    assert report.page.filters.Button1.isVisible()
                    assert report.page.filters.reset_button.isVisible()
                    assert report.page.filters.Button1.text().startswith("Sitzungsstatistik")
                    for button in (
                        report.page.filters.Button1,
                        report.page.filters.reset_button,
                        report.page.filters._more.toggle,
                    ):
                        assert button.height() >= button.heightForWidth(button.width()), (
                            button.text(),
                            button.size(),
                            button.heightForWidth(button.width()),
                        )

            finally:
                screens.close(report)
        finally:
            text_scale.apply(original_scale, app)
            ThemeManager().set_filter_density(original_density, save=False)


@pytest.mark.parametrize("theme", ("dark_teal.xml", "light_teal.xml"))
@pytest.mark.parametrize("name", ("hand viewer", "session viewer"))
def test_all_long_sidebar_translations_fit(tmp_path, theme, name) -> None:
    corpus = build_corpus(tmp_path)
    original_scale = text_scale.current()
    original_density = ThemeManager().get_filter_density()
    with application_state(), screens.long_translations():
        app = screens.application()
        try:
            ThemeManager().set_qt_material_theme(theme, save=False)
            text_scale.apply(1.25, app)
            report = screens.assemble(name, corpus)
            try:
                for width in (320, 480, 320):
                    report.show(1280, 800)
                    report.set_sidebar_width(width)
                    for _ in range(4):
                        screens.settle()
                    observation = screens.viewport_observation(report, (1280, 800), width)
                    assert not screens.viewport_problems(observation), observation
                    if name == "session viewer":
                        label = report.page.summary_label
                        assert label.wordWrap()
                        assert label.height() >= label.heightForWidth(label.width())
            finally:
                screens.close(report)
        finally:
            text_scale.apply(original_scale, app)
            ThemeManager().set_filter_density(original_density, save=False)


def test_unbroken_translation_wraps_at_large_text_size(tmp_path, qapp) -> None:
    """A long German compound must not widen the sidebar or lose any characters."""
    assert qapp is not None
    manager = ThemeManager()
    original_theme = manager.get_qt_material_theme()
    original_scale = text_scale.current()
    original_density = manager.get_filter_density()
    with application_state():
        try:
            manager.set_qt_material_theme("dark_teal.xml", save=False)
            text_scale.apply(1.25, qapp)
            report = screens.assemble("hand viewer", build_corpus(tmp_path), chips=None)
            try:
                report.show(1280, 800)
                report.set_sidebar_width(320)
                button = report.page.filters.Button1
                caption = "Handverlaufsüberprüfungsfiltereinstellungen"
                button.setText(caption)
                for _ in range(4):
                    screens.settle()
                observation = screens.viewport_observation(report, (1280, 800), 320)
                assert not screens.viewport_problems(observation), observation
                width = button._content_rect(button.width()).width()
                lines = button._lines(width)
                assert len(lines) > 1 and "".join(lines) == caption
                assert all(button.fontMetrics().horizontalAdvance(line) <= width for line in lines)
                assert button.height() >= button.heightForWidth(button.width())
                assert button.accessibleName() == caption
            finally:
                screens.close(report)
        finally:
            text_scale.apply(original_scale, qapp)
            manager.set_qt_material_theme(original_theme, save=False)
            manager.set_filter_density(original_density, save=False)
