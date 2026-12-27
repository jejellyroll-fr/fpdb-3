"""Exercise the preset visibility contract on populated report widgets."""

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea

from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(scope="module")
def corpus(tmp_path_factory, qapp):
    assert qapp is not None
    return build_corpus(tmp_path_factory.mktemp("preset-visibility"))


def problems(report, width=320):
    return screens.viewport_problems(screens.viewport_observation(report, (1280, 800), width))


@pytest.mark.parametrize("name", sorted(screens.SCREENS))
def test_expanded_reports_have_usable_preset_actions(corpus, name):
    with application_state():
        report = screens.assemble(name, corpus)
        try:
            report.show(1280, 800)
            report.set_sidebar_width(320)
            screens.settle()
            assert report.loaded and not report.popups
            button = report.page.filters.preset_bar.menu_button
            assert button.isVisible() and button.isEnabled() and button.menu() is not None
            assert not problems(report)
        finally:
            screens.close(report)


@pytest.mark.parametrize("mutation", ("hidden", "width", "height", "disabled"))
def test_real_preset_mutations_are_detected_and_restored(corpus, mutation):
    with application_state():
        report = screens.assemble("hand viewer", corpus)
        try:
            report.show(1280, 800)
            report.set_sidebar_width(320)
            screens.settle()
            button = report.page.filters.preset_bar.menu_button
            minimum, maximum, size = button.minimumSize(), button.maximumSize(), button.size()
            assert not problems(report)
            try:
                if mutation == "hidden":
                    button.hide()
                    assert not button.isVisible()
                elif mutation == "width":
                    button.setMinimumWidth(0)
                    button.setFixedWidth(0)
                    assert button.width() == 0
                elif mutation == "height":
                    button.setMinimumHeight(0)
                    button.setFixedHeight(0)
                    assert button.height() == 0
                else:
                    button.setEnabled(False)
                    assert not button.isEnabled()
                expected = {
                    "hidden": "presetActions is missing or hidden",
                    "width": "presetActions has no usable area",
                    "height": "presetActions has no usable area",
                    "disabled": "presetActions is disabled",
                }[mutation]
                assert expected in problems(report)
            finally:
                button.setEnabled(True)
                button.setMaximumSize(maximum)
                button.setMinimumSize(minimum)
                button.resize(size)
                button.show()
                screens.settle()
            assert not problems(report)
        finally:
            screens.close(report)


def test_sidebar_collapse_and_restore(corpus):
    with application_state():
        report = screens.assemble("hand viewer", corpus)
        try:
            report.show(1280, 800)
            report.set_sidebar_width(320)
            screens.settle()
            assert not problems(report)
            collapse = report.page.filters.sidebar_collapse
            collapse.set_collapsed(True)
            screens.settle()
            assert collapse.collapsed and report.sidebar.width() == 0
            assert not problems(report, 0)
            collapse.set_collapsed(False)
            screens.settle()
            assert not collapse.collapsed
            report.set_sidebar_width(320)
            assert not problems(report)
        finally:
            screens.close(report)


def test_scrolled_advanced_controls_keep_preset_contract(corpus):
    with application_state():
        report = screens.assemble("hand viewer", corpus)
        try:
            report.show(1280, 800)
            report.set_sidebar_width(320)
            report.page.filters._more.set_open(True)
            screens.settle()
            scroll = report.sidebar.findChild(QScrollArea, "filterSidebar")
            filter_scrollbar = scroll.verticalScrollBar()
            original = filter_scrollbar.value()
            assert filter_scrollbar.maximum() > 0
            try:
                filter_scrollbar.setValue(filter_scrollbar.maximum())
                screens.settle()
                observed = screens.viewport_observation(report, (1280, 800), 320, preset_in_viewport=False)
                assert observed["controls"] and not screens.viewport_problems(observed)
                assert observed["controls"][0]["rect"][1] < 0
                assert screens.viewport_problems({**observed, "controls": []}) == ["presetActions is missing or hidden"]
            finally:
                filter_scrollbar.setValue(original)
                screens.settle()
            assert not problems(report)
        finally:
            screens.close(report)


@pytest.mark.parametrize("keyboard", (False, True), ids=("mouse", "keyboard"))
def test_preset_menu_opens_from_both_input_methods(corpus, keyboard):
    with application_state():
        report = screens.assemble("hand viewer", corpus)
        try:
            report.show(1280, 800)
            report.set_sidebar_width(320)
            screens.settle()
            button = report.page.filters.preset_bar.menu_button
            menu = button.menu()
            scroll = report.sidebar.findChild(QScrollArea, "filterSidebar")
            assert scroll.horizontalScrollBar().maximum() == 0
            opened = []

            def close_menu():
                opened.append(menu.isVisible())
                menu.close()

            QTimer.singleShot(30, close_menu)
            if keyboard:
                button.setFocus(Qt.FocusReason.TabFocusReason)
                QTest.keyClick(button, Qt.Key.Key_Space)
            else:
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            screens.settle(lambda: bool(opened), timeout_ms=1000)
            assert opened == [True] and not menu.isVisible()
            assert not problems(report)
        finally:
            screens.close(report)
