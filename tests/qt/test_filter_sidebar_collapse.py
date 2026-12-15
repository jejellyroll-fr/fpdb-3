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


def test_dragging_the_handle_is_remembered(parts, qtbot) -> None:
    splitter, _sidebar, collapse, store = parts
    splitter.setSizes([400, 500])
    width = splitter.sizes()[0]
    splitter.splitterMoved.emit(width, 1)
    qtbot.waitUntil(lambda: store.get("v") == {"width": width, "collapsed": False})
    splitter.setSizes([0, 900])
    splitter.splitterMoved.emit(0, 1)
    qtbot.waitUntil(lambda: store["v"]["collapsed"] is True)
    assert collapse.collapsed
    assert store["v"]["width"] == width, "the width to come back to is kept"


def test_a_drag_is_saved_once_it_stops_not_at_every_move(parts, qtbot) -> None:
    splitter, _sidebar, collapse, store = parts
    saves: list[dict] = []
    collapse._save = saves.append
    for width in (300, 320, 340, 360):
        splitter.setSizes([width, 900 - width])
        splitter.splitterMoved.emit(width, 1)
    assert not saves, "nothing is written while the handle moves"
    qtbot.waitUntil(lambda: len(saves) == 1)
    assert saves[0]["width"] == splitter.sizes()[0]
    assert store == {}


def test_flush_saves_a_drag_that_is_still_waiting(parts) -> None:
    splitter, _sidebar, collapse, store = parts
    splitter.setSizes([350, 550])
    splitter.splitterMoved.emit(350, 1)
    assert "v" not in store
    collapse.flush()
    assert store["v"]["width"] == splitter.sizes()[0]
    collapse.flush()  # nothing left to save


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
def test_an_unreadable_saved_layout_is_ignored(junk) -> None:
    try:
        collapse = SidebarCollapse(QWidget(), lambda: junk, None)
    except (TypeError, ValueError):
        pytest.fail("a bad saved layout must not break the report")
    assert not collapse.collapsed


def test_the_bar_offers_a_toggle_and_stays_visible(qtbot) -> None:
    toggle_bar = ActiveFilterBar()
    qtbot.addWidget(toggle_bar)
    assert toggle_bar.isHidden(), "without a sidebar to toggle and no chips, nothing shows"
    asked: list[bool] = []
    toggle_bar.sidebarToggleRequested.connect(lambda: asked.append(True))
    toggle_bar.enable_sidebar_toggle()
    assert not toggle_bar.isHidden()
    button = toggle_bar.findChild(QWidget, "filterSidebarToggle")
    assert button.text() == "Hide filters"
    button.click()
    assert asked == [True]
    toggle_bar.set_sidebar_collapsed(True)
    assert button.text() == "Show filters"
    toggle_bar.set_chips([])
    assert not toggle_bar.isHidden() and toggle_bar.findChild(QWidget, "filterSidebarToggle") is button


def test_a_report_closed_before_the_sidebar_attaches_raises_nothing(qtbot) -> None:
    """A report deleted before the event loop runs must not leave a timer behind (#951)."""
    import shiboken6

    splitter = QSplitter()
    sidebar = QWidget()
    splitter.addWidget(sidebar)
    splitter.addWidget(QLabel("results"))
    SidebarCollapse(sidebar)  # parented to the splitter already: it attaches on the next turn of the loop
    shiboken6.delete(splitter)
    qtbot.wait(20)  # an exception in a leftover callback fails the test here


def test_a_report_closed_before_the_layout_is_applied_raises_nothing(qtbot) -> None:
    import shiboken6

    splitter = QSplitter()
    sidebar = QWidget()
    splitter.addWidget(sidebar)
    splitter.addWidget(QLabel("results"))
    collapse = SidebarCollapse(sidebar)
    collapse._attach()  # pylint: disable=protected-access  # attached now; the sizes come on the next turn
    assert collapse.attached
    shiboken6.delete(splitter)
    qtbot.wait(20)
