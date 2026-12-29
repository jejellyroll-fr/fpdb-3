#!/usr/bin/env python3
"""Compare real Qt study tasks on isolated copies of a synthetic SQLite database.

Run with the repository's Python environment. Each version runs in its own
process, with a private HOME and database. Versions alternate per repetition.
Only hashes and counts of decision identities are written to the report.
The benchmark measures automated Qt interactions, not human task completion.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import platform
import queue
import re
import shutil
import sqlite3
import statistics
import subprocess  # nosec B404 - isolated local benchmark processes
import sys
import tempfile
import threading
import time
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

# Direct invocation from a checkout must also resolve the catalogue when the
# parent process validates worker results.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SCENARIOS = (
    ("cash_cbet_ip", "srp_pfr_ip_flop", {"game": "holdem", "tournament": False}),
    ("mtt_open_depth", "mtt_preflop_rfi", {"game": "holdem", "tournament": True}),
    ("plo4_river", "plo_river_srp_bb_facing_barrel", {"game": "omahahi"}),
    ("favorite_search", "preflop_rfi", {"game": "holdem", "tournament": False}),
)
SEARCH_TERMS = {
    "cash_cbet_ip": "c-bet",
    "mtt_open_depth": "mtt",
    "plo4_river": "plo4",
    "favorite_search": "preflop",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def git(root, *args):
    executable = shutil.which("git")
    if executable is None:
        raise RuntimeError("Git is required")
    # Fixed Git executable and arguments supplied only by the benchmark.
    return subprocess.check_output([executable, "-C", str(root), *args], text=True).strip()  # nosec B603  # nosemgrep


def copy_database(source, destination):
    # SQLite backup includes committed WAL data. The source is opened read-only.
    with contextlib.closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        with contextlib.closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)


def start_worker(root, folder, source, config, work, env, log):
    """Run trusted checkout code with the current Python and a filtered environment.

    Checkouts execute Python code and must be trusted. The executable retains
    its virtual environment path, including any symlink in that environment.
    """
    executable = Path(sys.executable).absolute()
    script = Path(__file__).resolve()
    root = root.resolve(strict=True)
    if not executable.is_file() or not (root / "fpdb_3_legacy" / "GuiStudyExplorer.py").is_file():
        raise ValueError("Invalid Python executable or checkout")
    args = [str(executable), str(script), "--version", "worker", "--database", str(source.resolve()),
            "--config", str(config.resolve()), "--work-dir", str(work.resolve()),
            "--worker", str(root), str(folder.resolve()), str(config.resolve())]
    return subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=log, text=True, cwd=root, env=env)


def read_worker_line(process, timeout=180):
    """Bound reads from a persistent worker on every supported platform."""
    messages = queue.Queue(maxsize=1)

    def read():
        try:
            messages.put(process.stdout.readline())
        except (OSError, ValueError) as exc:
            messages.put(exc)

    threading.Thread(target=read, daemon=True).start()
    try:
        message = messages.get(timeout=timeout)
    except queue.Empty:
        process.kill()
        process.wait()
        raise TimeoutError("worker response timed out") from None
    if isinstance(message, Exception):
        raise message
    if not message:
        raise ValueError("worker returned no response")
    return message


def select_preview(explorer, study_id, monitor, wait_for):
    """Select through Qt and wait for the title painted by the selection handler."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    for row in range(explorer.study_list.count()):
        item = explorer.study_list.item(row)
        if item.data(Qt.ItemDataRole.UserRole) == study_id:
            explorer.study_list.scrollToItem(item)
            rect = explorer.study_list.visualItemRect(item)
            QTest.mouseClick(explorer.study_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
            break
    else:
        raise ValueError(f"{study_id}: search did not return the study")
    title = explorer.detail.title if hasattr(explorer, "detail") else explorer.study_title
    monitor.target, monitor.painted = title, False
    title.update()
    wait_for(lambda: monitor.painted)


def worker(root, work, config_path):  # noqa: C901, PLR0915 - isolated Qt benchmark lifecycle
    """Run a persistent isolated Qt process; stdin/stdout carry JSON messages."""
    sys.path.insert(0, str(root))
    # Trace all connections, including those opened by Qt workers.
    original_connect = sqlite3.connect
    lock = threading.Lock()
    counters = {"enabled": False, "sql": 0, "workers": 0, "stale": 0,
                "keys": 0, "wheel": 0, "clicks": 0}

    def trace(statement):
        if counters["enabled"] and statement.lstrip().upper().startswith(("SELECT", "WITH")):
            with lock:
                counters["sql"] += 1

    def traced_connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        connection.set_trace_callback(trace)
        return connection

    sqlite3.connect = traced_connect
    import PySide6
    from PySide6.QtCore import QEvent, QLocale, QObject, qVersion
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy import GuiStudyDashboard as dashboard_module
    from fpdb_3_legacy.analytics_query import run_decision_ids
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
    from fpdb_3_legacy.research_studies import StudyRegistry, builtin_studies
    from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel

    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": 4, "db-path": "",
                   "db-databaseName": str(work / "data.sqlite3")})
    config.get_db_parameters = lambda: params
    db = Database(config)
    app = QApplication([])
    worker_start = dashboard_module._DashboardWorker.start

    def counted_start(self, *args, **kwargs):
        if counters["enabled"]:
            with lock:
                counters["workers"] += 1
        return worker_start(self, *args, **kwargs)

    dashboard_module._DashboardWorker.start = counted_start

    class Dashboard(dashboard_module.GuiStudyDashboard):
        painted_status = None
        rendered_result = None
        rendered_panel = None

        def _render_result(self, panel_id, result):
            super()._render_result(panel_id, result)
            self.rendered_result = result
            self.rendered_panel = panel_id
            self.painted_status = self._pages[panel_id][0]
            self.painted_status.update()

        def _panel_done(self, payload, serial, fingerprint):
            if counters["enabled"] and (
                serial != self._serial or fingerprint != self.model.fingerprint(self.model.state.active_panel)
            ):
                counters["stale"] += 1
            return super()._panel_done(payload, serial, fingerprint)

    class PaintMonitor(QObject):
        target = None
        painted = False

        def eventFilter(self, watched, event):  # pylint: disable=invalid-name
            if counters["enabled"]:
                event_counter = {QEvent.Type.KeyPress: "keys", QEvent.Type.Wheel: "wheel",
                                 QEvent.Type.MouseButtonPress: "clicks"}.get(event.type())
                if event_counter:
                    counters[event_counter] += 1
            if watched is self.target and event.type() == QEvent.Type.Paint:
                self.painted = True
            return False

    monitor = PaintMonitor()
    app.installEventFilter(monitor)

    def wait_for(predicate, timeout=60):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                raise TimeoutError("Qt rendering did not complete")
            app.processEvents()
            time.sleep(0.001)
        app.processEvents()

    registry = builtin_studies()
    size = int(os.environ.get("FPDB_BENCH_CATALOGUE_SIZE", "0"))
    if size:
        if size < len(registry.studies):
            raise ValueError("Requested catalogue size is smaller than the shipped catalogue")
        original = registry.studies
        extra = tuple(
            replace(original[i % len(original)], id=f"benchmark_{i:06d}",
                    title=f"{original[i % len(original)].title} [synthetic {i:06d}]")
            for i in range(size - len(original))
        )
        registry = StudyRegistry((*original, *extra))
    init_start = time.perf_counter_ns()
    explorer = GuiStudyExplorer(config=config, db=db, registry=registry, state_path=work / "history.json")
    explorer_init_ms = (time.perf_counter_ns() - init_start) / 1e6
    explorer.resize(1440, 1000)
    explorer.show()
    app.processEvents()
    prepared = {}
    for name, study_id, context in SCENARIOS:
        selection = explorer.model.open_study(study_id, context_filters=context, remember=False)
        if not selection.available:
            raise ValueError(f"{name}: study unavailable")
        model = StudyDashboardModel(selection)
        panel = model.state.active_panel
        identities = {}
        for side in (True, False):
            rows = sorted(run_decision_ids(db, model.side_query(panel, side)))
            identities["hero" if side else "field"] = {"count": len(rows), "sha256": digest(rows)}
        prepared[name] = (study_id, context, panel, identities)
        if name == "favorite_search" and not explorer.model.is_favorite(study_id):
            explorer.model.toggle_favorite(study_id)

    def trial(name):  # noqa: PLR0915 - the timed stages share one cleanup boundary
        study_id, context, panel, identities = prepared[name]
        explorer.game_combo.setCurrentIndex(explorer.game_combo.findData(context["game"]))
        tournament = context.get("tournament")
        explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(tournament))
        explorer.search_edit.clear()
        app.processEvents()
        for key in ("sql", "workers", "stale", "keys", "wheel", "clicks"):
            counters[key] = 0
        counters["enabled"] = True
        try:
            start = time.perf_counter_ns()
            explorer.search_edit.setFocus()
            QTest.keyClicks(explorer.search_edit, SEARCH_TERMS[name])
            search_ms = (time.perf_counter_ns() - start) / 1e6
            search_sql = counters["sql"]
            start = time.perf_counter_ns()
            select_preview(explorer, study_id, monitor, wait_for)
            preview_ms = (time.perf_counter_ns() - start) / 1e6
            if explorer._selected is None or explorer._selected.id != study_id:
                raise ValueError(f"{name}: incorrect preview")
            selection = explorer._preview_selection()
            expected = explorer.model.open_study(study_id, context_filters=context, remember=False)
            if selection is None or not selection.available or selection.effective_filters != expected.effective_filters:
                raise ValueError(f"{name}: preview population differs from measured population")
            monitor.target, monitor.painted = None, False
            start = time.perf_counter_ns()
            view = Dashboard(config=config, db=db, selection=selection)
            component_init_ms = (time.perf_counter_ns() - start) / 1e6
            view.resize(1440, 1000)
            view.show()
            try:
                wait_for(lambda: view.painted_status is not None)
                monitor.target = view.painted_status
                monitor.painted = False
                monitor.target.update()
                wait_for(lambda: monitor.painted)
                panel_ms = (time.perf_counter_ns() - start) / 1e6
                result = view.rendered_result
                rendered_panel = view.rendered_panel
                if rendered_panel != panel:
                    raise ValueError(f"{name}: rendered panel differs from requested panel")
                counters["enabled"] = False
                rendered_ids = {}
                for side in (True, False):
                    keys = sorted(run_decision_ids(db, view.model.side_query(rendered_panel, side)))
                    rendered_ids["hero" if side else "field"] = {"count": len(keys), "sha256": digest(keys)}
                if rendered_ids != identities:
                    raise ValueError(f"{name}: rendered panel decision keys differ")
                def counts(side):
                    return {"opportunities": sum(int(row.opportunities or 0) for row in side.rows),
                            "actions": sum(int(row.actions or 0) for row in side.rows)}
                if hasattr(result, "hero") and hasattr(result, "field"):
                    samples = {"hero": counts(result.hero), "field": counts(result.field)}
                else:
                    samples = {"single": counts(result)}
                rendered_study = view.model.state.study_id
                if rendered_study != study_id:
                    raise ValueError(f"{name}: rendered study differs from requested study")
                return {"scenario": name, "study": rendered_study, "panel": rendered_panel,
                        "panel_count": len(selection.study.panels), "identities": rendered_ids,
                        "samples": samples, "search_ms": search_ms, "preview_ms": preview_ms,
                        "panel_ms": panel_ms, "component_init_ms": component_init_ms,
                        "sql_selects": counters["sql"],
                        "dashboard_workers": counters["workers"], "stale_results": counters["stale"],
                        "key_events": counters["keys"], "wheel_events": counters["wheel"],
                        "mouse_presses": counters["clicks"], "search_term": SEARCH_TERMS[name],
                        "search_sql_selects": search_sql,
                        "viewport_measured": [view.width(), view.height()]}
            finally:
                monitor.target = None
                view.shutdown_workers()
                view.close()
                app.processEvents()
        finally:
            counters["enabled"] = False

    metadata = {"os": platform.platform(), "python": platform.python_version(),
                "qt": qVersion(), "pyside": PySide6.__version__, "backend": app.platformName(),
                "style": app.style().objectName(), "font": app.font().toString(),
                "viewport_requested": [1440, 1000], "dpr": explorer.devicePixelRatioF(),
                "locale": QLocale().name(), "catalogue_size": len(registry.studies),
                "explorer_component_init_ms_once": explorer_init_ms,
                "cache": "persistent process; OS cache uncontrolled"}
    print(json.dumps({"ready": metadata}), file=sys.__stdout__, flush=True)
    try:
        for line in sys.stdin:
            command = json.loads(line)
            if command.get("stop"):
                break
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    result = trial(command["scenario"])
                response = {"result": result}
            except Exception as exc:
                response = {"error": f"{type(exc).__name__}: {exc}"}
            print(json.dumps(response), file=sys.__stdout__, flush=True)
    finally:
        explorer.close()
        db.disconnect()


def summarize(values):
    ordered = sorted(values)
    return {"n": len(values), "median": statistics.median(values), "max": max(values),
            "p95_nearest_rank": ordered[math.ceil(0.95 * len(values)) - 1] if len(values) >= 20 else None}


# Golden counts for the documented 2,000-hand, seed-42 demo plus the
# eleven-hand PLO river fixture. These are independent of either timed version.
REFERENCE_SAMPLES = {
    "cash_cbet_ip": {"hero": (36, 20), "field": (165, 112)},
    "mtt_open_depth": {"hero": (769, 121), "field": (3450, 513)},
    "plo4_river": {"hero": (2, 0), "field": (2, 0)},
    "favorite_search": {"hero": (1058, 160), "field": (5333, 757)},
}


def validate_corpus(database):
    """Check all eleven fixture hands in the source before timing either version."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
        hands = connection.execute(
            "SELECT H.siteHandNo FROM Hands H JOIN Gametypes G ON G.id=H.gametypeId "
            "WHERE G.category='omahahi' AND CAST(H.siteHandNo AS TEXT) BETWEEN ? AND ? "
            "ORDER BY H.siteHandNo", ("3400000001", "3400000011")
        ).fetchall()
    if [str(row[0]) for row in hands] != [str(3400000000 + n) for n in range(1, 12)]:
        raise ValueError("Incomplete or duplicate PLO river fixture")


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def observation_errors(result):  # noqa: C901, PLR0912 - validate each independent field
    """Return structural and population errors without assuming any fields exist."""
    if not isinstance(result, dict):
        return ["result is not an object"]
    errors = []
    identities, samples = result.get("identities"), result.get("samples")
    sides = {"hero", "field"}
    if not isinstance(identities, dict) or set(identities) != sides:
        errors.append("identities must contain exactly hero and field")
    if not isinstance(samples, dict) or set(samples) != sides:
        errors.append("samples must contain exactly hero and field")
    if errors:
        return errors
    counts = []
    for side in sorted(sides):
        identity, sample = identities[side], samples[side]
        if not isinstance(identity, dict) or not isinstance(sample, dict):
            errors.append(f"{side}: identity or sample is not an object")
            continue
        count, digest_value = identity.get("count"), identity.get("sha256")
        opportunities, actions = sample.get("opportunities"), sample.get("actions")
        if not _integer(count):
            errors.append(f"{side}: invalid identity count")
        else:
            counts.append(count)
        if not isinstance(digest_value, str) or re.fullmatch(r"[0-9a-f]{64}", digest_value) is None:
            errors.append(f"{side}: invalid identity sha256")
        if not _integer(opportunities) or not _integer(actions):
            errors.append(f"{side}: invalid opportunities or actions")
        elif count != opportunities or actions > opportunities:
            errors.append(f"{side}: count or action mismatch")
    if len(counts) == 2 and not any(counts):
        errors.append("both populations are empty")
    for key in ("search_sql_selects", "stale_results"):
        if not _integer(result.get(key)) or result[key] != 0:
            errors.append(f"{key}: expected zero")
    return errors


def valid_observation(result):
    """Validate a complete observation before any comparison."""
    return not observation_errors(result)


def matches_reference(scenario, result):
    """Require the documented golden counts even when both versions agree."""
    if scenario not in REFERENCE_SAMPLES or not isinstance(result, dict):
        return False
    samples = result.get("samples")
    expected = REFERENCE_SAMPLES[scenario]
    if not isinstance(samples, dict) or set(samples) != set(expected):
        return False
    return all(
        isinstance(samples[side], dict)
        and _integer(samples[side].get("opportunities"))
        and _integer(samples[side].get("actions"))
        and (samples[side]["opportunities"], samples[side]["actions"]) == counts
        for side, counts in expected.items()
    )


@lru_cache(maxsize=1)
def scenario_contract():
    """Resolve canonical study and default panel from the shipped catalogue."""
    from fpdb_3_legacy.research_studies import builtin_studies

    registry = builtin_studies()
    contracts = {}
    for name, study_id, _ in SCENARIOS:
        study = registry.get(study_id)
        panel = study.default_panel or study.panels[0].id
        if not study.panel(panel).available:
            panel = next(p.id for p in study.panels if study.panel(p.id).available)
        contracts[name] = (study.id, panel)
    return contracts


def metadata_errors(name, result):
    """Check the worker response against the requested catalogue entry."""
    if not isinstance(result, dict):
        return []
    study, panel = scenario_contract()[name]
    errors = []
    for field, expected in (("scenario", name), ("study", study), ("panel", panel),
                            ("search_term", SEARCH_TERMS[name])):
        if result.get(field) != expected:
            errors.append(f"{field}: expected {expected!r}, got {result.get(field)!r}")
    if not _integer(result.get("panel_count")) or result["panel_count"] == 0:
        errors.append("panel_count: expected a positive integer")
    viewport = result.get("viewport_measured")
    if not (isinstance(viewport, (list, tuple)) and len(viewport) == 2
            and all(_integer(v) and v > 0 for v in viewport)):
        errors.append("viewport_measured: expected two positive integers")
    for field in ("sql_selects", "dashboard_workers", "key_events", "wheel_events", "mouse_presses"):
        if not _integer(result.get(field)):
            errors.append(f"{field}: expected a non-negative integer")
    return errors


def comparison_errors(name, subset):
    """Check comparable geometry and population across versions and repetitions."""
    errors = []
    geometry = tuple(subset[0]["result"]["viewport_measured"])
    for row in subset[1:]:
        if tuple(row["result"]["viewport_measured"]) != geometry:
            errors.append({"scenario": name, "version": row["version"], "repetition": row["repetition"],
                           "reason": "viewport_measured: geometry differs"})
    fingerprints = {(digest(row["result"]["identities"]), digest(row["result"]["samples"])) for row in subset}
    if len(fingerprints) != 1:
        errors.append({"scenario": name, "reason": "identities or samples differ"})
    return errors


def summarize_series(rows, versions, repetitions):  # noqa: C901, PLR0912 - complete series validation
    """Validate every row and the complete Cartesian product before comparing."""
    scenarios = [name for name, _, _ in SCENARIOS]
    expected = {(name, version, rep) for name in scenarios for version in versions for rep in range(repetitions)}
    seen, errors = {}, []
    for line, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            errors.append({"line": line, "reason": "row is not an object"})
            continue
        name, version, rep = row.get("scenario"), row.get("version"), row.get("repetition")
        location = {"line": line, "scenario": name, "version": version, "repetition": rep}
        if not isinstance(name, str) or not isinstance(version, str) or not _integer(rep):
            errors.append({**location, "reason": "invalid series key"})
            continue
        key = (name, version, rep)
        if key not in expected or key in seen:
            errors.append({**location, "reason": "unknown or duplicate series key"})
            continue
        seen[key] = row
        if "error" in row:
            errors.append({**location, "reason": "worker error", "detail": str(row["error"])})
            continue
        result = row.get("result")
        problems = observation_errors(result) + metadata_errors(name, result)
        if not problems and not matches_reference(name, result):
            problems.append("reference sample mismatch")
        if not problems:
            for metric in ("search_ms", "preview_ms", "panel_ms", "component_init_ms"):
                value = result.get(metric)
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    problems.append(f"{metric}: expected a finite non-negative time")
        if problems:
            errors.append({**location, "reason": "; ".join(problems)})
    for name, version, rep in sorted(expected - set(seen)):
        errors.append({"scenario": name, "version": version, "repetition": rep, "reason": "missing row"})
    summary = {}
    metrics = ("search_ms", "preview_ms", "panel_ms", "component_init_ms", "sql_selects",
               "dashboard_workers", "stale_results", "key_events", "wheel_events",
               "mouse_presses", "search_sql_selects")
    for name in scenarios:
        problems = [error for error in errors if error.get("scenario") in (None, name)]
        subset = [row for (scenario, _, _), row in seen.items() if scenario == name]
        if not problems:
            problems.extend(comparison_errors(name, subset))
            errors.extend(problems)
        entry = {"comparable": not problems, "versions": {}, "errors": problems}
        if not problems:
            for version in versions:
                results = [row["result"] for row in subset if row["version"] == version]
                try:
                    entry["versions"][version] = {key: summarize([r[key] for r in results]) for key in metrics}
                except (KeyError, TypeError, ValueError):
                    entry["comparable"] = False
                    entry["errors"].append({"scenario": name, "version": version, "reason": "invalid metric"})
        summary[name] = entry
    return {"comparable": not errors and all(x["comparable"] for x in summary.values()),
            "summary": summary, "errors": errors}


def cold_trial(root, folder, source, config, work, size, scenario):
    """Run one scenario in a fresh process and disposable profile."""
    with tempfile.TemporaryDirectory(dir=folder) as temp, (folder / "stderr.log").open("a") as log:
        home = Path(temp)
        tmp = home / "tmp"
        tmp.mkdir()
        env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR", "LANG", "LC_ALL")
               if key in os.environ}
        env.update(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp),
                   APPDATA=str(home / "AppData" / "Roaming"), LOCALAPPDATA=str(home / "AppData" / "Local"),
                   XDG_CONFIG_HOME=str(home / ".config"), XDG_CACHE_HOME=str(home / ".cache"),
                   QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(root),
                   FPDB_BENCH_CATALOGUE_SIZE=str(size))
        with start_worker(root, folder, source, config, work, env, log) as process:
            try:
                output, _ = process.communicate(json.dumps({"scenario": scenario}) + '\n{"stop":true}\n', timeout=180)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, "benchmark worker")
        lines = output.splitlines()
        if len(lines) != 2:
            raise ValueError("cold worker must return readiness and one observation")
        ready, response = (json.loads(line) for line in lines)
        if not isinstance(ready, dict) or "ready" not in ready or not isinstance(response, dict):
            raise ValueError("invalid cold worker response")
        return ready["ready"], response


def cold_series(versions, source, config, work, size, repetitions, metadata, rows):
    """Alternate versions; start a new worker for every scenario and repetition."""
    folders = {}
    for index, (name, root_text) in enumerate(versions.items()):
        root = Path(root_text).resolve()
        folder = work / str(index)
        folder.mkdir(mode=0o700)
        copy_database(source, folder / "data.sqlite3")
        folders[name] = (root, folder)
        metadata[name] = {"database_copy_sha256": file_hash(folder / "data.sqlite3"),
                          "sha": git(root, "rev-parse", "HEAD"), "tree": git(root, "rev-parse", "HEAD^{tree}"),
                          "dirty": bool(git(root, "status", "--porcelain")), "cache": "fresh process; OS cache uncontrolled"}
    with (work / "raw.jsonl").open("w") as raw:
        for repetition in range(repetitions):
            order = list(versions)
            if repetition % 2:
                order.reverse()
            for scenario, _, _ in SCENARIOS:
                for name in order:
                    location = {"version": name, "repetition": repetition, "scenario": scenario}
                    try:
                        root, folder = folders[name]
                        ready, response = cold_trial(root, folder, source, config, work, size, scenario)
                        metadata[name].setdefault("first_worker", ready)
                        record = {**response, **location}
                    except (OSError, ValueError, subprocess.SubprocessError) as exc:
                        record = {**location, "error": f"cold worker failed: {exc}"}
                    rows.append(record)
                    raw.write(json.dumps(record) + "\n")
                    raw.flush()
    for name, (_, folder) in folders.items():
        if file_hash(folder / "data.sqlite3") != metadata[name]["database_copy_sha256"]:
            raise ValueError(f"{name}: synthetic database copy changed")


def main():  # noqa: C901, PLR0912, PLR0915 - CLI and subprocess lifecycle
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="append", required=True, help="NAME=absolute checkout path")
    parser.add_argument("--database", type=Path, required=True, help="Synthetic SQLite database only")
    parser.add_argument("--config", type=Path, required=True, help="Synthetic HUD_config.xml only")
    parser.add_argument("--work-dir", type=Path, required=True, help="New private output directory")
    parser.add_argument("--repetitions", type=int, default=20)
    parser.add_argument("--mode", choices=("warm", "cold"), default="warm",
                        help="Reuse workers or start a fresh process for each observation")
    parser.add_argument("--catalogue-size", type=int, default=0,
                        help="Total synthetic catalogue size, or 0 for each shipped catalogue")
    parser.add_argument("--worker", nargs=3, metavar=("ROOT", "WORK", "CONFIG"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(*(Path(p) for p in args.worker))
        return
    if args.repetitions < 1:
        parser.error("repetitions must be positive")
    versions = dict(item.split("=", 1) for item in args.version)
    if len(versions) != len(args.version) or len(versions) < 2:
        parser.error("provide at least two unique versions")
    if any(not (Path(root) / "fpdb_3_legacy" / "GuiStudyExplorer.py").is_file() for root in versions.values()):
        parser.error("each version must be a Study Explorer checkout")
    work = args.work_dir.resolve()
    work.mkdir(parents=True, mode=0o700, exist_ok=False)
    source, config = args.database.resolve(), args.config.resolve()
    if not source.is_file() or not config.is_file():
        parser.error("synthetic database and config must exist")
    validate_corpus(source)
    processes, metadata, rows = {}, {}, []
    load_before = os.getloadavg() if hasattr(os, "getloadavg") else None
    resources = contextlib.ExitStack()
    execution_errors = []
    try:
        if args.mode == "cold":
            cold_series(versions, source, config, work, args.catalogue_size, args.repetitions, metadata, rows)
        for index, (name, root_text) in enumerate(versions.items() if args.mode == "warm" else ()):
            root = Path(root_text).resolve()
            folder = work / str(index)
            folder.mkdir(mode=0o700)
            home, tmp = folder / "home", folder / "tmp"
            home.mkdir()
            tmp.mkdir()
            copy_database(source, folder / "data.sqlite3")
            copy_hash = file_hash(folder / "data.sqlite3")
            # Do not pass credentials or the owner's configuration to a checkout.
            env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR", "LANG", "LC_ALL")
                   if key in os.environ}
            env.update(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp),
                       APPDATA=str(home / "AppData" / "Roaming"), LOCALAPPDATA=str(home / "AppData" / "Local"),
                       XDG_CONFIG_HOME=str(home / ".config"), XDG_CACHE_HOME=str(home / ".cache"),
                       QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(root),
                       FPDB_BENCH_CATALOGUE_SIZE=str(args.catalogue_size))
            log = resources.enter_context((folder / "stderr.log").open("w"))
            process = resources.enter_context(start_worker(root, folder, source, config, work, env, log))
            processes[name] = process
            line = read_worker_line(process)
            if not line:
                raise RuntimeError(f"{name} failed to start; inspect its stderr.log")
            metadata[name] = {"database_copy_sha256": copy_hash,
                              "sha": git(root, "rev-parse", "HEAD"), "tree": git(root, "rev-parse", "HEAD^{tree}"),
                              "dirty": bool(git(root, "status", "--porcelain")), **json.loads(line)["ready"]}
        if args.mode == "warm":
            with (work / "raw.jsonl").open("w") as raw:
                for repetition in range(args.repetitions):
                    order = list(processes)
                    if repetition % 2:
                        order.reverse()
                    for name, _, _ in SCENARIOS:
                        for version in order:
                            process = processes[version]
                            location = {"version": version, "repetition": repetition, "scenario": name}
                            try:
                                process.stdin.write(json.dumps({"scenario": name}) + "\n")
                                process.stdin.flush()
                                line = read_worker_line(process)
                                response = json.loads(line)
                                if not isinstance(response, dict):
                                    raise ValueError("worker response is not an object")
                                record = {**response, **location}
                            except (OSError, ValueError) as exc:
                                record = {**location, "error": f"worker response failed: {exc}"}
                            rows.append(record)
                            raw.write(json.dumps(record) + "\n")
                            raw.flush()
    except (OSError, ValueError, RuntimeError, KeyError, sqlite3.Error) as exc:
        execution_errors.append({"reason": "benchmark execution failed", "detail": str(exc)})
    finally:
        for process in processes.values():
            if process.poll() is None:
                try:
                    process.stdin.write('{"stop":true}\n')
                    process.stdin.flush()
                    process.wait(timeout=15)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    process.kill()
                    process.wait()
        resources.close()
    evaluation = summarize_series(rows, list(versions), args.repetitions)
    summary = evaluation["summary"]
    report = {"database_sha256": file_hash(source), "config_sha256": file_hash(config), "versions": metadata,
              "logical_cpus": os.cpu_count(), "load_average_before": load_before,
              "load_average_after": os.getloadavg() if hasattr(os, "getloadavg") else None,
              "repetitions": args.repetitions, "mode": args.mode, "catalogue_size_requested": args.catalogue_size, "summary": summary,
              "comparable": evaluation["comparable"] and not execution_errors,
              "errors": execution_errors + evaluation["errors"],
              "limits": ["Qt offscreen, automated, not native or human", "SQL counts cover SELECT/WITH during timed task",
                         "workers count dashboard workers only", "first panel measured from constructor to status paint",
                         "component initialization measures dashboard constructor only, including worker launch",
                         "explorer constructor is timed in each worker; full application startup is unmeasured",
                         "preview measured from list selection to title paint", "search uses Qt key events",
                         "OS caches uncontrolled; cold mode means a fresh worker process", "identity query uses production query compiler",
                         "favorite task searches a locally favorited study",
                         "scrollToItem is scripted; wheel events count actual wheel input only",
                         "scope selection and dashboard construction are scripted outside mouse event counts",
                         "no application startup, human timing or unnecessary changes measured"]}
    (work / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"Results: {work / 'summary.json'}")
    if not report["comparable"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
