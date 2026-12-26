"""Tournament Player Stats must accept the first resize back to a small window.

Each sequence runs in a fresh Qt process. The child records actual geometry at
each step before any subsequent resize, including the first wide presentation.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QProxyStyle, QScrollArea, QStyle, QStyleFactory, QToolButton, QWidget

from fpdb_3_legacy import text_scale
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class _PairStyle(QProxyStyle):
    def pixelMetric(self, metric, option=None, widget=None):  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        if metric == QStyle.PixelMetric.PM_LayoutVerticalSpacing:
            return -1
        return super().pixelMetric(metric, option, widget)

    def layoutSpacing(self, first, second, orientation, option=None, widget=None):  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        if orientation == Qt.Orientation.Vertical:
            return 10
        return super().layoutSpacing(first, second, orientation, option, widget)


class _LayoutTrace(QObject):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.events = []

    def eventFilter(self, watched, event):  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            if len(self.events) < 4000:
                # Do not ask Qt to calculate size hints inside a layout event.
                self.events.append([event.type().name, type(watched).__name__, watched.objectName(),
                                    watched.size().toTuple()])
        return False


def _widget_info(widget):
    if not hasattr(widget, "sizeHint"):
        return {}
    def size(value):
        return [value.width(), value.height()]

    policy = widget.sizePolicy()
    return {
        "type": type(widget).__name__, "name": widget.objectName(),
        "size": size(widget.size()), "minimum": size(widget.minimumSize()),
        "hint": size(widget.sizeHint()), "minimum_hint": size(widget.minimumSizeHint()),
        "policy": [policy.horizontalPolicy().name, policy.verticalPolicy().name],
        "font": widget.font().toString(),
        "text": widget.text() if hasattr(widget, "text") else "",
    }


def _settle_geometry(report):
    """Wait for a stable event-loop geometry, independent of the requested size."""
    app = QApplication.instance()
    deadline = time.monotonic() + 5
    previous = None
    repeats = 0
    while time.monotonic() < deadline:
        app.processEvents()
        page = report.page
        current = (page.size().toTuple(), page.widget(0).size().toTuple(),
                   page.widget(1).size().toTuple(), report.pane.spacing,
                   screens.is_loaded(report))
        repeats = repeats + 1 if current == previous else 0
        if repeats >= 3 and current[-1]:
            return
        previous = current
        QTest.qWait(1)
    pytest.fail(f"Qt geometry or report loading did not stabilize: {previous}")


def _snapshot(report):
    page = report.page
    table = page.table
    model = page.model
    values = tuple(tuple(model.index(row, col).data() for col in range(model.columnCount()))
                   for row in range(model.rowCount()))
    return (repr(page.filters.controller.displayed), values,
            tuple(index.row() for index in table.selectionModel().selectedRows()))


def _check_presets(report):
    scroll = report.sidebar.findChild(QScrollArea, "filterSidebar")
    button = report.page.filters.findChild(QToolButton, "presetActions")
    assert scroll and button and scroll.isVisible() and button.isVisible()
    viewport = scroll.viewport()
    left = button.mapTo(viewport, QPoint()).x()
    assert 0 <= left and left + button.width() <= viewport.width()
    assert scroll.horizontalScrollBar().maximum() == scroll.horizontalScrollBar().minimum()
    assert not scroll.horizontalScrollBar().isVisible()
    menu = button.menu()
    assert menu and menu.actions()
    # Exercise the actual button with both input methods. Close the blocking
    # popup from the event loop without executing a preset.
    opened = []

    def dismiss():
        opened.append(menu.isVisible())
        menu.close()

    for keyboard in (False, True):
        opened.clear()
        button.setFocus()
        QTimer.singleShot(0, dismiss)
        if keyboard:
            QTest.keyClick(button, Qt.Key.Key_Space)
        else:
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        QApplication.instance().processEvents()
        assert opened == [True] and not menu.isVisible()


def _assert_requested(observation):
    assert observation["actual"] == observation["requested"], observation


def _steps(wide_first, manager, theme, density, scale, step):
    if wide_first:
        step("first wide presentation", (1280, 800))
    step("first small presentation", (1024, 768))
    step("second wide presentation", (1280, 800))
    step("second reduction", (1024, 768))
    for label, apply in (
        ("theme", lambda: manager.set_qt_material_theme(theme, save=False)),
        ("density", lambda: manager.set_filter_density(density, save=False)),
        ("scale", lambda: manager.set_text_scale(scale, save=False)),
    ):
        assert apply()
        step(f"reapply {label}", (1024, 768))
    step("large presentation", (1600, 1000))
    step("large reduction", (1024, 768))


def _run_sequence(tmp_path, wide_first, theme, density, scale):
    manager = ThemeManager()
    old_density, old_scale = manager.get_filter_density(), text_scale.current()
    with application_state():
        app = QApplication.instance()
        style = _PairStyle(QStyleFactory.create("Fusion"))
        app.setStyle(style)
        try:
            assert manager.set_qt_material_theme(theme, save=False)
            assert manager.set_filter_density(density, save=False)
            assert manager.set_text_scale(scale, save=False)
            report = screens.assemble("tournament player stats", build_corpus(tmp_path), chips=None)
            trace = _LayoutTrace(report.page)
            traced = [report.page, *report.page.findChildren(QWidget)]
            for widget in traced:
                widget.installEventFilter(trace)
            observations = []
            calls = []
            original_load = report.page._load
            report.page._load = lambda: (calls.append("load"), original_load())[1]
            try:
                initial = _snapshot(report)
                assert screens.is_loaded(report) and initial[1]
                report.page.table.selectRow(0)
                initial = _snapshot(report)

                def step(label, size):
                    # Request each size exactly once, then observe the first stable layout.
                    report.page.resize(*size)
                    report.page.setSizes([320, max(1, size[0] - 320 - report.page.handleWidth())])
                    report.page.show()
                    _settle_geometry(report)
                    actual = (report.page.width(), report.page.height(), report.sidebar.width())
                    observation = {"stage": label, "requested": [*size, 320], "actual": actual,
                                   "page": _widget_info(report.page), "sidebar": _widget_info(report.sidebar),
                                   "results": _widget_info(report.page.widget(1)), "dpr": report.page.devicePixelRatioF(),
                                   "theme": manager.get_qt_material_theme(), "density": manager.get_filter_density(),
                                   "scale": text_scale.current()}
                    observations.append(observation)
                    observation["actual"] = list(actual)
                    _assert_requested(observation)
                    assert not report.popups and screens.is_loaded(report)
                    assert not screens.stack_problems(report, screens.measure(report))
                    _check_presets(report)
                    assert _snapshot(report) == initial
                    assert not calls

                _steps(wide_first, manager, theme, density, scale, step)
            finally:
                print("FPDB_951_TRACE=" + json.dumps({"observations": observations, "events": trace.events}, default=str))
                import shiboken6

                for widget in traced:
                    if shiboken6.isValid(widget):
                        widget.removeEventFilter(trace)
                screens.close(report)
        finally:
            text_scale.apply(old_scale, QApplication.instance())
            manager.set_filter_density(old_density, save=False)


@pytest.mark.parametrize("wide_first", [False, True], ids=["direct", "wide-first"])
@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_teal.xml"])
@pytest.mark.parametrize("density", ["compact", "standard", "comfortable"])
@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_tournament_player_stats_resize(qapp, tmp_path, wide_first, theme, density, scale):
    """Use separate QApplication instances for every sequence and setting."""
    assert qapp is not None
    case = [wide_first, theme, density, scale]
    if os.environ.get("FPDB_951_RESIZE_CHILD") == "1":
        if json.loads(os.environ["FPDB_951_RESIZE_CASE"]) != case:
            pytest.skip("This process runs a different resize sequence")
        _run_sequence(tmp_path, wide_first, theme, density, scale)
        return
    env = os.environ.copy()
    env.update(FPDB_951_RESIZE_CHILD="1", FPDB_951_RESIZE_CASE=json.dumps(case),
               QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="2",
               HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / "config"),
               XDG_CACHE_HOME=str(tmp_path / "cache"), XDG_DATA_HOME=str(tmp_path / "data"),
               XDG_RUNTIME_DIR=str(tmp_path / "run"), TMPDIR=str(tmp_path))
    (tmp_path / "run").mkdir(mode=0o700)
    # The interpreter and pytest arguments are fixed; the case travels in the environment.
    result = subprocess.run(  # nosemgrep
        [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "-s",
         "tests/qt/test_fpdb_951_resize.py::test_tournament_player_stats_resize"],
        env=env, text=True, capture_output=True, timeout=120, check=False,
    )
    (tmp_path / "resize-process.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    assert result.returncode == 0 and "1 passed" in result.stdout, result.stdout + result.stderr


def test_resize_assertion_rejects_first_wrong_size(qapp, tmp_path, monkeypatch):
    """A later successful resize cannot erase the real report's first incorrect size."""
    assert qapp is not None
    with application_state():
        report = screens.assemble("tournament player stats", build_corpus(tmp_path), chips=None)
        page = report.page
        resize = page.resize
        try:
            def observe():
                _settle_geometry(report)
                return {"requested": [1024, 768, 320], "actual": [page.width(), page.height(), report.sidebar.width()]}

            with monkeypatch.context() as injection:
                injection.setattr(page, "resize", lambda _width, height: resize(1100, height))
                page.resize(1024, 768)
                page.setSizes([320, 775])
                page.show()
                first = observe()
            page.resize(1024, 768)
            page.setSizes([320, 699])
            second = observe()
            _assert_requested(second)
            with pytest.raises(AssertionError, match="1100"):
                _assert_requested(first)
        finally:
            screens.close(report)
