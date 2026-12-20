"""The frameless main window's title bar must be its top row (#823).

On Linux fpdb draws its own title bar, as it did on Windows until #1378. The menu bar used to be
installed with ``QLayout.setMenuBar``, which reserves a strip *above* the layout
contents, so the menu bar sat over the title bar: the window buttons were not on
the top row and the row users drag had no move handler.

Building the whole ``fpdb`` window needs a profile and a database, so the test
compiles the real ``CustomTitleBar`` class and the ``fpdb`` window-chrome
methods out of ``fpdb.pyw`` and runs them on a bare ``QMainWindow``.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Callable
from pathlib import Path
from types import CellType, CodeType, FunctionType, SimpleNamespace
from typing import Any

import pytest
from PySide6 import QtCore, QtWidgets

from fpdb_3_legacy import window_frame

pytestmark = pytest.mark.qt

# Read when the QApplication is created, not when PySide6 is imported.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SOURCE = Path(__file__).resolve().parents[1] / "fpdb_3_legacy" / "fpdb.pyw"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


#: The title ``fpdb.pyw`` computes once at import (#1146) and hands to both the
#: window and the drawn title bar; the extracted code only reads it.
WINDOW_TITLE = "Free Poker DB 3 \u2014 3.11.1 DEV (574e7de)"

#: The tooltip that carries what the title rests on.
BUILD_DETAIL = "version 3.11.1, development build, ahead of its tag, commit 574e7de"


def _namespace(platform: str) -> dict:
    """Globals for the extracted code: the Qt names it uses and a fake ``sys``."""
    namespace = {name: getattr(QtWidgets, name) for name in dir(QtWidgets) if name.startswith("Q")}
    namespace.update(
        Qt=QtCore.Qt,
        QPoint=QtCore.QPoint,
        sys=SimpleNamespace(platform=platform),
        _=lambda text: text,
        WINDOW_TITLE=WINDOW_TITLE,
        BUILD=SimpleNamespace(detail=BUILD_DETAIL),
        window_frame=window_frame,
    )
    return namespace


_WINDOW_METHODS = ("_add_title_and_menu_bars", "_apply_window_title", "menuBar", "update_title_bar_theme")


def _compiled_methods(
    class_name: str, namespace: dict, names: tuple[str, ...] | None = None
) -> tuple[dict[str, FunctionType], CellType]:
    """Compile methods of a ``fpdb.pyw`` class into plain functions.

    The methods are compiled inside a class body so zero-argument ``super()``
    gets its ``__class__`` cell, then turned into functions from their code
    objects, without running the module or class body. The caller puts the
    class the functions end up on into the returned cell.
    """
    class_def = next(node for node in TREE.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    nodes = {
        node.name: node
        for node in class_def.body
        if isinstance(node, ast.FunctionDef) and (names is None or node.name in names)
    }
    assert names is None or sorted(nodes) == sorted(names)
    class_node = ast.ClassDef(
        name=class_name,
        bases=[],
        keywords=[],
        body=list(nodes.values()),
        decorator_list=[],
        type_params=[],
    )
    module = ast.fix_missing_locations(ast.Module(body=[class_node], type_ignores=[]))
    compiled = compile(module, str(SOURCE), "exec")
    body_code = next(item for item in compiled.co_consts if isinstance(item, CodeType) and item.co_name == class_name)

    class_cell = CellType()
    functions = {}
    for code in (item for item in body_code.co_consts if isinstance(item, CodeType)):
        assert set(code.co_freevars) <= {"__class__"}, code.co_freevars
        defaults = tuple(ast.literal_eval(default) for default in nodes[code.co_name].args.defaults) or None
        closure = (class_cell,) if code.co_freevars else None
        functions[code.co_name] = FunctionType(code, namespace, code.co_name, defaults, closure)
    assert set(functions) == set(nodes)
    return functions, class_cell


class _Window(QtWidgets.QMainWindow):
    """Stand-in for ``fpdb``: what its ``__init__`` sets around the chrome."""

    central_widget: QtWidgets.QWidget
    central_layout: QtWidgets.QVBoxLayout
    custom_title_bar: Any
    _add_title_and_menu_bars: Callable[[], None]
    _apply_window_title: Callable[[], None]
    update_title_bar_theme: Callable[[], None]


def _window_class(platform: str) -> type[_Window]:
    """A ``_Window`` carrying the real ``CustomTitleBar`` and chrome methods."""
    namespace = _namespace(platform)
    title_bar_methods, title_bar_cell = _compiled_methods("CustomTitleBar", namespace)
    title_bar_class = type("CustomTitleBar", (QtWidgets.QWidget,), title_bar_methods)
    title_bar_cell.cell_contents = title_bar_class
    namespace["CustomTitleBar"] = title_bar_class

    methods, window_cell = _compiled_methods("fpdb", namespace, _WINDOW_METHODS)

    class _PlatformWindow(_Window):
        _add_title_and_menu_bars = methods["_add_title_and_menu_bars"]
        _apply_window_title = methods["_apply_window_title"]
        menuBar = methods["menuBar"]
        update_title_bar_theme = methods["update_title_bar_theme"]

    window_cell.cell_contents = _PlatformWindow
    return _PlatformWindow


def _build_window(platform: str) -> _Window:
    """Lay the window out the way ``fpdb.__init__`` does, down to the tab widget."""
    window = _window_class(platform)()
    window_frame.apply_frame(window, platform)
    window.central_widget = QtWidgets.QWidget(window)
    window.central_layout = QtWidgets.QVBoxLayout(window.central_widget)
    window.central_layout.setContentsMargins(0, 0, 0, 0)
    window.central_layout.setSpacing(0)

    window._add_title_and_menu_bars()
    # __init__ names the build right after the chrome exists (#1146).
    window._apply_window_title()

    window.central_layout.addWidget(QtWidgets.QTabWidget())
    window.setCentralWidget(window.central_widget)
    # createMenuBar fills whatever menuBar() returns, after the layout is set up.
    window.menuBar().addMenu("Main")
    window.menuBar().addMenu("Viewers")
    window.resize(800, 600)
    window.show()
    QtWidgets.QApplication.processEvents()
    return window


@pytest.fixture
def window():
    win = _build_window("linux")
    yield win
    win.close()
    win.deleteLater()
    QtWidgets.QApplication.processEvents()


def _top_in_window(window: QtWidgets.QMainWindow, widget: QtWidgets.QWidget) -> int:
    return widget.mapTo(window, QtCore.QPoint(0, 0)).y()


def test_title_bar_sits_above_the_menu_bar(window) -> None:
    title_bar = window.custom_title_bar
    menu_bar = window.menuBar()

    assert _top_in_window(window, title_bar) == 0
    assert _top_in_window(window, menu_bar) >= title_bar.height()
    assert window.central_layout.indexOf(title_bar) == 0
    assert window.central_layout.indexOf(menu_bar) == 1


def test_the_filled_menu_bar_is_the_one_under_the_title_bar(window) -> None:
    # Moving QMainWindow's own menu bar into the layout makes menuBar() create
    # a second one at the top of the window, and the menus went there.
    menu_bars = window.findChildren(QtWidgets.QMenuBar)
    assert menu_bars == [window.menuBar()]
    assert [action.text() for action in window.menuBar().actions()] == ["Main", "Viewers"]
    assert window.central_layout.indexOf(window.menuBar()) == 1


def test_top_row_belongs_to_the_title_bar(window) -> None:
    # The row along the top edge is the one users grab to move the window, and
    # only the title bar has a move handler.
    title_bar = window.custom_title_bar
    for x in (2, window.width() // 2, window.width() - 80):
        hit = window.childAt(QtCore.QPoint(x, 2))
        assert hit is not None
        assert hit is title_bar or title_bar.isAncestorOf(hit), f"x={x}: {hit!r} is on the top row"


def test_window_buttons_are_on_the_top_row(window) -> None:
    title_bar = window.custom_title_bar
    menu_top = _top_in_window(window, window.menuBar())
    for button in (title_bar.btn_minimize, title_bar.btn_maximize, title_bar.btn_close):
        assert _top_in_window(window, button) < menu_top


def test_macos_branch_leaves_the_menu_bar_to_the_window() -> None:
    # macOS shows the native menu bar, so the menu bar stays out of the layout.
    win = _build_window("darwin")
    try:
        assert win.central_layout.indexOf(win.custom_title_bar) == 0
        assert win.central_layout.indexOf(win.menuBar()) == -1
    finally:
        win.close()
        win.deleteLater()
        QtWidgets.QApplication.processEvents()


@pytest.fixture
def windows_window():
    win = _build_window("win32")
    yield win
    win.close()
    win.deleteLater()
    QtWidgets.QApplication.processEvents()


def test_windows_keeps_the_native_frame_and_draws_no_second_title_bar(windows_window) -> None:
    """Without its native frame the window cannot snap to half of the screen (#1378)."""
    assert not windows_window.windowFlags() & QtCore.Qt.WindowType.FramelessWindowHint
    assert windows_window.custom_title_bar is None
    # The build is still named, by the native title and the window's tooltip (#1146).
    assert windows_window.windowTitle() == WINDOW_TITLE
    assert windows_window.toolTip() == BUILD_DETAIL


def test_windows_has_one_menu_bar_at_the_top_of_the_window(windows_window) -> None:
    menu_bar = windows_window.menuBar()
    assert windows_window.findChildren(QtWidgets.QMenuBar) == [menu_bar]
    assert [action.text() for action in menu_bar.actions()] == ["Main", "Viewers"]
    assert _top_in_window(windows_window, menu_bar) == 0
    assert _top_in_window(windows_window, windows_window.central_widget) >= menu_bar.height()


def test_a_theme_change_does_not_need_a_drawn_title_bar(window, windows_window) -> None:
    window.update_title_bar_theme()
    windows_window.update_title_bar_theme()


def test_linux_stays_frameless(window) -> None:
    assert window.windowFlags() & QtCore.Qt.WindowType.FramelessWindowHint


def test_the_maximize_button_follows_what_the_system_did(window) -> None:
    """A window the system maximized is restored by the first click, not the second (#1378)."""
    button = window.custom_title_bar.btn_maximize

    window.showMaximized()  # what a shortcut or a window manager does
    button.click()
    assert not window.isMaximized()

    button.click()
    assert window.isMaximized()
    window.showNormal()  # and what it undoes
    button.click()
    assert window.isMaximized()


def test_the_drawn_title_bar_and_the_window_carry_one_title(window) -> None:
    """A screenshot must name the build, and both rows must agree (#1146).

    The window title is what the task bar, a window manager and a screenshot of
    the frame show; the label is what the frameless bar shows on
    Linux. Two different strings is how a report ends up matching neither the
    Help > Version tab nor the build that produced it.
    """
    assert window.windowTitle() == WINDOW_TITLE
    assert window.custom_title_bar.title.text() == WINDOW_TITLE


def test_the_title_says_what_it_rests_on() -> None:
    """The compact title is for the bar; the tooltip carries the provenance."""
    namespace = _namespace("linux")
    methods, cell = _compiled_methods("CustomTitleBar", namespace)
    title_bar = type("CustomTitleBar", (QtWidgets.QWidget,), methods)
    cell.cell_contents = title_bar

    drawn_bar = title_bar(QtWidgets.QMainWindow())

    # ``title`` is set in the compiled constructor, so a class built by ``type()``
    # cannot declare it; reading it through getattr keeps the check honest.
    assert getattr(drawn_bar, "title").toolTip() == BUILD_DETAIL
