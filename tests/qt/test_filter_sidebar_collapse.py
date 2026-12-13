"""The filter sidebar collapses, and its width is remembered (#951)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QSplitter, QWidget

from fpdb_3_legacy.active_filter_bar import ActiveFilterBar
from fpdb_3_legacy.filter_sidebar_collapse import SidebarCollapse

pytestmark = pytest.mark.qt


@pytest.fixture
def parts(qtbot):
    store: dict = {}
    splitter = QSplitter()
    sidebar = QWidget()
    results = QLabel("results")
    sidebar.setMinimumWidth(0)
    collapse = SidebarCollapse(sidebar, lambda: store.get("v"), lambda value: store.__setitem__("v", value))
    splitter.addWidget(sidebar)
    splitter.addWidget(results)
    splitter.resize(900, 300)
    qtbot.addWidget(splitter)
    splitter.show()
    qtbot.waitUntil(lambda: collapse.attached and splitter.sizes()[0] > 0)
    return splitter, sidebar, collapse, store


def test_it_finds_the_splitter_the_sidebar_is_added_to(parts) -> None:
    splitter, _sidebar, collapse, _store = parts
    assert collapse.attached
    assert splitter.isCollapsible(0)


def test_toggle_hides_then_restores_the_width(parts) -> None:
    splitter, _sidebar, collapse, store = parts
    before = splitter.sizes()[0]
    collapse.toggle()
    assert splitter.sizes()[0] == 0 and collapse.collapsed
    assert store["v"]["collapsed"] is True
    collapse.toggle()
    assert splitter.sizes()[0] == before and not collapse.collapsed
    assert store["v"] == {"width": before, "collapsed": False}


def test_dragging_the_handle_is_remembered(parts) -> None:
    splitter, _sidebar, collapse, store = parts
    splitter.setSizes([400, 500])
    width = splitter.sizes()[0]
    splitter.splitterMoved.emit(width, 1)
    assert store["v"] == {"width": width, "collapsed": False}
    splitter.setSizes([0, 900])
    splitter.splitterMoved.emit(0, 1)
    assert collapse.collapsed and store["v"]["collapsed"] is True
    assert store["v"]["width"] == width, "the width to come back to is kept"


def test_double_click_on_the_handle_toggles(parts) -> None:
    splitter, _sidebar, collapse, _store = parts
    QTest.mouseDClick(splitter.handle(1), Qt.MouseButton.LeftButton)
    assert collapse.collapsed


def test_a_remembered_collapsed_state_is_restored(qtbot) -> None:
    splitter = QSplitter()
    sidebar = QWidget()
    collapse = SidebarCollapse(sidebar, lambda: {"width": 300, "collapsed": True}, None)
    splitter.addWidget(sidebar)
    splitter.addWidget(QLabel("results"))
    splitter.resize(900, 300)
    qtbot.addWidget(splitter)
    splitter.show()
    qtbot.waitUntil(lambda: collapse.collapsed and splitter.sizes()[0] == 0)


@pytest.mark.parametrize("junk", [None, "x", 3, {"width": "wide"}])
def test_an_unreadable_saved_layout_is_ignored(qtbot, junk) -> None:
    try:
        collapse = SidebarCollapse(QWidget(), lambda: junk, None)
    except (TypeError, ValueError):
        pytest.fail("a bad saved layout must not break the report")
    assert not collapse.collapsed


def test_the_bar_offers_a_toggle_and_stays_visible(qtbot) -> None:
    bar = ActiveFilterBar()
    qtbot.addWidget(bar)
    assert bar.isHidden(), "without a sidebar to toggle and no chips, nothing shows"
    asked: list[bool] = []
    bar.sidebarToggleRequested.connect(lambda: asked.append(True))
    bar.enable_sidebar_toggle()
    assert not bar.isHidden()
    button = bar.findChild(QWidget, "filterSidebarToggle")
    assert button.text() == "Hide filters"
    button.click()
    assert asked == [True]
    bar.set_sidebar_collapsed(True)
    assert button.text() == "Show filters"
    bar.set_chips([])
    assert not bar.isHidden() and bar.findChild(QWidget, "filterSidebarToggle") is button
