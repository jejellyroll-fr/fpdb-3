"""Public sidebar interactions across resize, theme and draft changes (#951)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea

from fpdb_3_legacy import text_scale
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    return build_corpus(tmp_path_factory.mktemp("filter-transitions"))


@pytest.mark.parametrize("input_method", ("keyboard", "mouse"))
def test_preset_menu_is_actionable_without_horizontal_scroll(corpus, input_method) -> None:
    from fpdb_3_legacy import help_links

    with application_state():
        report = screens.assemble("hand viewer", corpus)
        try:
            report.show(1280, 800)
            report.set_sidebar_width(320)
            screens.settle()
            scroll = report.sidebar.findChild(QScrollArea, "filterSidebar")
            button = report.page.filters.preset_bar.menu_button
            menu = button.menu()
            assert scroll.horizontalScrollBar().maximum() == 0
            assert scroll.viewport().rect().contains(button.mapTo(scroll.viewport(), button.rect().center()))
            opened = []
            called = []

            def choose_help():
                opened.append(menu.isVisible())
                if input_method == "keyboard":
                    menu.setActiveAction(report.page.filters.preset_bar.actions_by_name["help"])
                    QTest.keyClick(menu, Qt.Key.Key_Return)
                else:
                    action = report.page.filters.preset_bar.actions_by_name["help"]
                    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
                menu.close()

            with patch.object(help_links, "open_help", side_effect=lambda topic: called.append(topic)):
                QTimer.singleShot(30, choose_help)
                if input_method == "keyboard":
                    button.setFocus()
                    QTest.keyClick(button, Qt.Key.Key_Space)
                else:
                    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                screens.settle(lambda: bool(opened), timeout_ms=1000)
            assert opened == [True]
            assert called == ["filters"]
            assert scroll.horizontalScrollBar().maximum() == 0
        finally:
            screens.close(report)


def test_resize_theme_and_draft_do_not_query_until_apply(corpus) -> None:
    manager = ThemeManager()
    original_theme = manager.get_qt_material_theme()
    original_scale = text_scale.current()
    with application_state():
        report = screens.assemble("hand viewer", corpus)
        try:
            page = report.page
            filters = page.filters
            before = filters.controller.displayed
            assert before is not None
            with patch.object(page, "get_hand_ids_from_date_range", wraps=page.get_hand_ids_from_date_range) as query:
                page.potMinBB.setText("0")
                page.potMaxBB.setText("100000")
                page.exactCard1.setCurrentIndex(0)
                for width, theme in ((320, "dark_teal.xml"), (480, "light_teal.xml"), (320, "dark_teal.xml")):
                    manager.set_qt_material_theme(theme, save=False)
                    report.show(1280, 800)
                    report.set_sidebar_width(width)
                    screens.settle()
                    assert report.sidebar.width() == width
                    assert page.potMinBB.text() == "0" and page.potMaxBB.text() == "100000"
                    assert page.exactCard1.currentIndex() == 0
                    assert filters.controller.displayed == before
                    assert query.call_count == 0
                filters.Button1.click()
                screens.settle()
                assert query.call_count == 1
                assert filters.controller.displayed.generation == before.generation + 1
        finally:
            screens.close(report)
            manager.set_qt_material_theme(original_theme, save=False)
            text_scale.apply(original_scale, screens.application())
