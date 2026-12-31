"""The instruments themselves have to be trustworthy.

A stall monitor that never reports a stall would make the three-tab
regression test pass forever without measuring anything, so what is checked
here is that it sees a block that is really there and stays quiet when there
is none.
"""

from __future__ import annotations

import logging
import time

import pytest

from fpdb_3_legacy.ui_instrumentation import (
    UI_STALL_BUDGET_MS,
    TabOpenProfiler,
    UiStallMonitor,
)

pytestmark = pytest.mark.qt


def test_profiler_records_each_phase_separately() -> None:
    """Phases are attributed to what actually took the time."""
    profiler = TabOpenProfiler("Session Stats")
    with profiler.phase("import"):
        time.sleep(0.05)
    with profiler.phase("construct"):
        pass

    timing = profiler.result()

    assert timing.phases["import"] >= 40
    assert timing.phases["construct"] < timing.phases["import"]
    assert timing.total_ms >= timing.phases["import"]


def test_profiler_times_a_phase_that_raises(qapp) -> None:
    """A tab that fails to open must still say where it got to."""
    assert qapp is not None
    profiler = TabOpenProfiler("Graphs")
    profiler.watch_ui_stalls()

    assert profiler._stall_monitor._timer.isActive()
    with pytest.raises(ValueError, match="boom"), profiler.phase("construct"):
        raise ValueError("boom")

    assert not profiler._stall_monitor._timer.isActive()
    assert "construct" in profiler.result().phases
    assert profiler._stall_monitor._expected is None


def test_profiler_reports_no_paint_when_nothing_was_watched() -> None:
    """A tab added but never painted is not silently reported as instant."""
    assert TabOpenProfiler("Graphs").result().first_paint_ms is None


def test_profiler_records_the_first_paint(qtbot) -> None:
    """First paint is the moment the user actually sees the tab."""
    from PySide6.QtWidgets import QLabel

    widget = QLabel("hello")
    qtbot.addWidget(widget)
    profiler = TabOpenProfiler("Graphs")
    profiler.watch_first_paint(widget)
    widget.show()
    qtbot.waitExposed(widget)
    qtbot.waitUntil(lambda: profiler.result().first_paint_ms is not None, timeout=5000)

    assert profiler.result().first_paint_ms is not None


def test_stall_monitor_measures_a_real_block(qtbot) -> None:
    """A blocked event loop must be reported, with roughly the right size.

    A lower bound only. This measures the event loop, so it measures the
    whole machine: load can only make a stall larger, never smaller, so
    asserting "at least 300ms" survives a busy runner. The upper bound is
    what does not -- an earlier version asserted an idle loop stayed under
    100 ms and a runner under coverage reported 557 ms on a loop doing
    nothing at all. That direction is pinned below without a clock.
    """
    from PySide6.QtCore import QTimer

    monitor = UiStallMonitor()
    monitor.start()
    QTimer.singleShot(100, lambda: time.sleep(0.4))
    qtbot.wait(800)
    monitor.stop()

    assert monitor.max_stall_ms >= 300
    assert monitor.stalls_over(UI_STALL_BUDGET_MS)


def test_an_idle_loop_is_not_reported_as_one_long_freeze() -> None:
    """No wall clock: the arithmetic alone, so a busy machine cannot skew it.

    Ticks that arrive when asked contribute nothing, which is what stops the
    three-tab budget being met by an instrument that reports noise.
    """
    monitor = UiStallMonitor()
    monitor._expected = time.perf_counter() + monitor._interval_ms / 1000

    for _ in range(5):
        monitor._expected = time.perf_counter()  # exactly on time
        monitor._on_tick()

    assert monitor.ticks == 5
    assert monitor.stalls_over(UI_STALL_BUDGET_MS) == ()


def test_a_stopped_monitor_keeps_what_it_measured(qtbot) -> None:
    """Stopping ends the measurement; it does not discard it."""
    monitor = UiStallMonitor()
    monitor.start()
    qtbot.wait(200)
    monitor.stop()
    ticks = monitor.ticks
    qtbot.wait(200)

    assert monitor.ticks == ticks


@pytest.mark.parametrize(
    ("ticks", "stop_ms", "expected"),
    [
        ([], 30, 0), ([], 50, 0), ([], 250, 200), ([], 3389, 3339),
        ([50, 100], 410, 260), ([240], 270, 190),
        ([200], 550, 300), ([50, 100, 150, 200], 235, 0),
    ],
)
def test_deadline_at_stop(monkeypatch, qapp, ticks, stop_ms, expected):
    assert qapp is not None
    from fpdb_3_legacy import ui_instrumentation as ui

    clock = [0.0]
    monkeypatch.setattr(ui.time, "perf_counter", lambda: clock[0])
    monitor = UiStallMonitor()
    monitor.start()
    for tick in ticks:
        clock[0] = tick / 1000
        monitor._on_tick()
    clock[0] = stop_ms / 1000
    monitor.stop()
    assert monitor.ticks == len(ticks)
    assert monitor.max_stall_ms == pytest.approx(expected)
    assert max(monitor.stalls, default=0) == pytest.approx(expected)
    assert monitor.stalls_over() == tuple(x for x in monitor.stalls if x > 100)
    samples = monitor.stalls
    clock[0] += 5
    monitor.stop()
    assert monitor.stalls == samples
    assert monitor.ticks == len(ticks)


@pytest.mark.parametrize(("total", "stall", "level"), [
    (999, 99, logging.DEBUG), (999, 100, logging.WARNING),
    (999, 101, logging.WARNING), (1000, 0, logging.WARNING),
    (1001, 0, logging.WARNING), (999, 0, logging.DEBUG),
])
def test_severity_boundaries(total, stall, level):
    from fpdb_3_legacy.ui_instrumentation import perf_level

    assert perf_level(total, stall) == level


@pytest.mark.qt
@pytest.mark.parametrize("timer_first", [False, True])
def test_paint_and_overdue_timer_orders_report_a_stall(qtbot, timer_first, caplog):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QWidget

    class PaintTarget(QWidget):
        def event(self, event):
            if event.type() == QEvent.Type.Paint:
                return True
            return super().event(event)

    widget = PaintTarget()
    qtbot.addWidget(widget)
    profiler = TabOpenProfiler("controlled")
    profiler.watch_ui_stalls()
    profiler.watch_first_paint(widget)
    logger = logging.getLogger("test.deadline")
    profiler.report_when_painted(logger, timeout_ms=1000)
    with caplog.at_level(logging.DEBUG, logger="test.deadline"):
        time.sleep(0.25)
        if timer_first:
            qtbot.waitUntil(lambda: profiler._stall_monitor.ticks > 0, timeout=3000)
        QCoreApplication.sendEvent(widget, QEvent(QEvent.Type.Paint))
        profiler.report_when_painted(logger, timeout_ms=20)
        qtbot.wait(50)
    records = [r for r in caplog.records if r.name == "test.deadline"]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    timing = profiler.result()
    assert timing.max_stall_ms >= 180
    assert (timing.heartbeat_ticks > 0) is timer_first

def test_a_late_tick_keeps_the_next_repeating_deadline(monkeypatch, qapp):
    assert qapp is not None
    from fpdb_3_legacy import ui_instrumentation as ui

    clock = [0.0]
    monkeypatch.setattr(ui.time, "perf_counter", lambda: clock[0])
    monitor = UiStallMonitor(interval_ms=100)
    monitor.start()
    clock[0] = 0.130
    monitor._on_tick()
    clock[0] = 0.260
    monitor.stop()
    assert monitor.stalls == pytest.approx((30, 60))


def test_a_final_heartbeat_at_the_warning_boundary(monkeypatch, qapp):
    assert qapp is not None
    from fpdb_3_legacy import ui_instrumentation as ui

    clock = [0.0]
    monkeypatch.setattr(ui.time, "perf_counter", lambda: clock[0])
    monitor = UiStallMonitor(interval_ms=50)
    monitor.start()
    clock[0] = 0.150
    monitor.stop()
    assert monitor.max_stall_ms == 100
    assert ui.perf_level(150, monitor.max_stall_ms) == logging.WARNING
