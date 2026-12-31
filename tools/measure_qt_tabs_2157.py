"""Measure real tab handlers on a disposable SQLite profile. Run from a checkout."""

import argparse
import ast
import json
import logging
import os
import platform
import shutil
import statistics
import subprocess  # nosec B404 - fixed local test commands
import tempfile
import threading
import time
from pathlib import Path
from types import MethodType

from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer, qVersion
from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget, QVBoxLayout, QWidget

from fpdb_3_legacy import (
    SQL,
    Configuration,
    Database,
    GuiHandViewer,  # noqa: F401 - used by the compiled production handler
)
from fpdb_3_legacy.ui_instrumentation import TabOpenProfiler


def methods():
    source = Path("fpdb_3_legacy/fpdb.pyw").read_text(encoding="utf-8")
    cls = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "fpdb")
    return {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}


class Paint(QObject):
    def __init__(self):
        super().__init__()
        self.at = None

    def eventFilter(self, _watched, event):  # noqa: N802  # pylint: disable=invalid-name
        if event.type() == QEvent.Type.Paint and self.at is None:
            self.at = time.perf_counter()
        return False


class Host(QTabWidget):
    def __init__(self, config, sql, db):
        super().__init__()
        self.config, self.sql, self.db = config, sql, db
        self.timings = []
        self.paint = None

    @property
    def nb_tab_names(self):
        return [self.tabText(i) for i in range(self.count())]

    def add_and_display_tab(self, page, name, allow_multiple=True):
        _ = allow_multiple
        if page is None:
            self.setCurrentIndex(self.nb_tab_names.index(name))
            return
        self.addTab(page, name)
        self.setCurrentWidget(page)

    def get_theme_colors(self):
        return dict(
            background="#000000",
            foreground="#ffffff",
            grid="#444444",
            line_up="#00ff00",
            line_down="#ff0000",
            line_showdown="#00ffff",
            line_nonshowdown="#ffff00",
            line_ev="#ff00ff",
            line_hands="#ffffff",
        )

    def control(self, background):
        def build():
            if not background:
                time.sleep(0.25)
            page = QWidget()
            page.copy_button = QPushButton("Ready", page)
            QVBoxLayout(page).addWidget(page.copy_button)
            if background:
                page.copy_button.setEnabled(False)
                ready = threading.Event()

                def work():
                    time.sleep(0.25)
                    ready.set()

                threading.Thread(target=work, daemon=True).start()
                timer = QTimer(page)
                timer.setInterval(10)

                def update():
                    if ready.is_set():
                        timer.stop()
                        page.copy_button.setEnabled(True)

                timer.timeout.connect(update)
                timer.start()
            return page

        return self.open_tab("Background control" if background else "Blocking control", build)

    def control_sync(self, _widget):
        return self.control(False)

    def control_async(self, _widget):
        return self.control(True)


def install_handlers(host):
    nodes = methods()
    namespace = dict(globals(), VERSION="synthetic", log=logging.getLogger("benchmark"))
    from importlib import import_module

    class MeasuredProfiler(TabOpenProfiler):
        def report(self, log):
            timing = super().report(log)
            host.timings.append(timing)
            return timing

    namespace.update(TabOpenProfiler=MeasuredProfiler, import_module=import_module, GuiHandViewer=GuiHandViewer)
    names = (
        "open_tab",
        "tab_version_info",
        "tabGraphViewer",
        "tab_ring_player_stats",
        "tab_session_stats",
        "tab_study_explorer",
        "tab_research_browser",
        "_open_longitudinal_study",
        "tab_hand_viewer",
    )
    for name in names:
        module = ast.Module(body=[nodes[name]], type_ignores=[])
        ast.fix_missing_locations(module)
        # Execute only selected function definitions from the local checkout for measurement.
        # nosemgrep
        exec(compile(module, "fpdb_3_legacy/fpdb.pyw", "exec"), namespace)  # nosec B102  # pylint: disable=exec-used
        setattr(host, name, MethodType(namespace[name], host))
    for name in ("_open_study_dashboard", "_open_study_differences", "_open_difference_study"):
        setattr(host, name, lambda *args: None)
    return nodes


def measure(host, handler):  # noqa: C901, PLR0915 - one measurement lifecycle
    loop = QEventLoop()
    clock = time.perf_counter
    ticks, actions, errors = [], [], []
    heartbeat = QTimer()
    heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
    heartbeat.setInterval(50)
    heartbeat.timeout.connect(lambda: ticks.append(clock()))
    interaction = QTimer()
    interaction.setTimerType(Qt.TimerType.PreciseTimer)
    interaction.setInterval(20)
    interaction.timeout.connect(lambda: actions.append(clock()))
    poll = QTimer()
    poll.setInterval(10)
    state = {}
    start_count = len(host.timings)

    def click():
        state["click"] = clock()
        try:
            if handler == "_open_longitudinal_study":
                getattr(host, handler)()
            else:
                getattr(host, handler)(None)
            page = host.currentWidget()
            state["page"] = page
            state["paint"] = Paint()
            page.installEventFilter(state["paint"])
        except Exception as exc:  # noqa: BLE001 - record unavailable routes
            errors.append(type(exc).__name__ + ": " + str(exc))

    def check():
        if "click" not in state:
            return
        if errors or clock() - state["click"] > 30:
            if not errors:
                errors.append("timeout")
            loop.quit()
            return
        page = state.get("page")
        paint = state.get("paint")
        if not page or not paint or paint.at is None or len(host.timings) <= start_count:
            return
        if hasattr(page, "copy_button") and not page.copy_button.isEnabled():
            return
        if "useful" not in state:
            state["useful"] = clock()
        if clock() - state["useful"] >= 0.3:
            loop.quit()

    heartbeat.start()
    interaction.start()
    poll.timeout.connect(check)
    poll.start()
    QTimer.singleShot(200, click)
    loop.exec()
    end = clock()
    heartbeat.stop()
    interaction.stop()
    poll.stop()
    click_at = state.get("click", end)
    gaps = [(b - a) * 1000 for a, b in zip(ticks, ticks[1:])]
    action_gaps = [(b - a) * 1000 for a, b in zip(actions, actions[1:])]
    late = max((max(0, gap - 50) for gap in gaps), default=0)
    paint = state.get("paint")
    timing = host.timings[-1] if len(host.timings) > start_count else None
    result = dict(
        handler=handler,
        errors=errors,
        first_paint_ms=None if not paint or paint.at is None else (paint.at - click_at) * 1000,
        useful_ms=None if "useful" not in state else (state["useful"] - click_at) * 1000,
        heartbeat_ticks=len(ticks),
        max_heartbeat_lateness_ms=late,
        max_raw_gap_ms=max(gaps, default=0),
        interaction_ticks_after_click=sum(t >= click_at for t in actions),
        max_interaction_lateness_ms=max((max(0, gap - 20) for gap in action_gaps), default=0),
        phases={} if timing is None else timing.phases,
        profiler_total_ms=None if timing is None else timing.total_ms,
    )
    if "page" in state:
        page = state["page"]
        host.removeTab(host.indexOf(page))
        page.deleteLater()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--route", action="append")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp, "config.xml")
        shutil.copy("HUD_config.xml.example", cfg_path)
        cfg = Configuration.Config(file=str(cfg_path))
        cfg.dir_database = tmp
        cfg.add_db_parameters(db_name="synthetic.db3", db_server="sqlite")
        cfg.db_selected = "synthetic.db3"
        db = Database.Database(cfg)
        host = Host(cfg, SQL.Sql(db_server="sqlite"), db)
        nodes = install_handlers(host)
        host.resize(900, 600)
        host.show()
        app.processEvents()
        routes = args.route or [
            "control_sync",
            "control_async",
            "tab_version_info",
            "tabGraphViewer",
            "tab_ring_player_stats",
            "tab_session_stats",
            "tabGraphViewer",
            "tab_study_explorer",
            "tab_research_browser",
            "_open_longitudinal_study",
            "tab_hand_viewer",
        ]
        samples = []
        seen = set()
        for repetition in range(args.repetitions):
            for route in routes:
                try:
                    row = measure(host, route)
                except Exception as exc:  # noqa: BLE001
                    row = dict(handler=route, errors=[type(exc).__name__ + ": " + str(exc)])
                row["repetition"] = repetition
                row["temperature"] = "reopen" if route in seen else "first_in_process"
                seen.add(route)
                samples.append(row)
        db.disconnect()
        host.close()
        inventory = {
            name: [
                n.lineno
                for n in ast.walk(node)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "open_tab"
            ]
            for name, node in nodes.items()
        }
        inventory = {name: lines for name, lines in inventory.items() if lines}
        # nosemgrep
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=5).strip()  # noqa: S603, S607  # nosec B603, B607 - fixed git command
        summary = {}
        for route in sorted(set(routes)):
            for temperature in ("first_in_process", "reopen"):
                rows = [
                    r for r in samples if r["handler"] == route and r["temperature"] == temperature and not r["errors"]
                ]
                if rows:
                    summary[route + ":" + temperature] = {}
                    for metric in (
                        "first_paint_ms",
                        "useful_ms",
                        "max_heartbeat_lateness_ms",
                        "max_raw_gap_ms",
                        "max_interaction_lateness_ms",
                    ):
                        values = sorted(r[metric] for r in rows if r.get(metric) is not None)
                        if values:
                            import math

                            summary[route + ":" + temperature][metric] = dict(
                                n=len(values),
                                median=statistics.median(values),
                                p95=values[math.ceil(0.95 * len(values)) - 1],
                            )
        output = dict(
            sha=sha,
            python=platform.python_version(),
            qt=qVersion(),
            platform=platform.system(),
            architecture=platform.machine(),
            qt_platform=os.environ.get("QT_QPA_PLATFORM", "native"),
            geometry=[900, 600],
            scale=app.primaryScreen().devicePixelRatio(),
            corpus="empty synthetic SQLite",
            database_backend="sqlite",
            build="source",
            useful_definition="first paint and completed Version report when applicable",
            p95_method="nearest rank",
            inventory=inventory,
            samples=samples,
            summary=summary,
        )
        Path(args.output).write_text(json.dumps(output, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
