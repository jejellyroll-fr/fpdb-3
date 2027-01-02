import os
import sys
from unittest.mock import MagicMock

import pytest

# Mock GUI dependencies only if not installed
try:
    import PySide6  # noqa: F401 -- availability probe
    # PySide6 is installed, no mock needed!
except ImportError:
    pyside_mock = MagicMock()
    pyside_mock.__version__ = "6.5.0"
    sys.modules["PySide6"] = pyside_mock

    qtcore_mock = MagicMock()
    qtcore_mock.__version__ = "6.5.0"
    qtcore_mock.qVersion.return_value = "6.5.0"
    sys.modules["PySide6.QtCore"] = qtcore_mock

    qtgui_mock = MagicMock()
    qtgui_mock.__version__ = "6.5.0"
    sys.modules["PySide6.QtGui"] = qtgui_mock

    qtwidgets_mock = MagicMock()
    qtwidgets_mock.__version__ = "6.5.0"
    sys.modules["PySide6.QtWidgets"] = qtwidgets_mock

    qtest_mock = MagicMock()
    qtest_mock.__version__ = "6.5.0"
    sys.modules["PySide6.QtTest"] = qtest_mock

    qtuitools_mock = MagicMock()
    qtuitools_mock.__version__ = "6.5.0"
    sys.modules["PySide6.QtUiTools"] = qtuitools_mock

    qtsvg_mock = MagicMock()
    qtsvg_mock.__version__ = "6.5.0"
    sys.modules["PySide6.QtSvg"] = qtsvg_mock

    # Bind sub-modules to PySide6 mock to satisfy attribute access (e.g. PySide6.QtCore)
    pyside_mock.QtCore = qtcore_mock
    pyside_mock.QtGui = qtgui_mock
    pyside_mock.QtWidgets = qtwidgets_mock
    pyside_mock.QtTest = qtest_mock
    pyside_mock.QtUiTools = qtuitools_mock
    pyside_mock.QtSvg = qtsvg_mock

@pytest.fixture
def legacy_config(tmp_path):
    """Real config instance with SQLite file-based database parameters overridden."""
    from fpdb_3_legacy.Configuration import Config
    config_path = "HUD_config.test.xml" if os.path.exists("HUD_config.test.xml") else "HUD_config.xml"
    cfg = Config(file=config_path)
    db_file = tmp_path / "test_db.sqlite3"
    db_params = cfg.get_db_parameters()
    db_params["db-host"] = "localhost"
    db_params["db-server"] = "sqlite"
    db_params["db-port"] = 5432
    db_params["db-name"] = str(db_file)
    db_params["db-user"] = "test"
    db_params["db-password"] = "test"
    db_params["db-backend"] = 4  # SQLite file-based
    db_params["db-databaseName"] = str(db_file)
    db_params["db-path"] = ""
    cfg.get_db_parameters = lambda: db_params
    return cfg

@pytest.fixture
def fresh_db(legacy_config):
    """Jetable SQLite :memory: database with a fresh schema, cleaned up on teardown."""
    from fpdb_3_legacy.Database import Database
    db = Database(legacy_config)
    db.recreate_tables()
    yield db
    db.disconnect()

@pytest.fixture
def importer(legacy_config, fresh_db):
    """Importer instance set up with the fresh in-memory database."""
    from fpdb_3_legacy.Importer import Importer
    # Initialize the Importer with settings
    imp = Importer(
        caller=None,
        settings={"testData": False, "threads": 1},
        config=legacy_config,
        sql=None
    )
    imp.database = fresh_db
    return imp


# Failure logs and diagnostic hooks for Windows CI. They stay in the job's own
# log: failure tracebacks are never sent to a service outside the repository.
def pytest_terminal_summary(terminalreporter, exitstatus, config):
    import os
    import sys

    if os.environ.get("GITHUB_ACTIONS") and sys.platform == "win32" and exitstatus != 0:
        log_lines = []
        log_lines.append(f"Pytest Session Finished with exit status: {exitstatus}")

        # Capture error stats (setup/teardown/collection errors)
        errors = terminalreporter.stats.get('error', [])
        log_lines.append(f"Total setup/collection/teardown errors: {len(errors)}")
        for rep in errors:
            log_lines.append(f"ERROR/COLLECT in {getattr(rep, 'nodeid', 'unknown')}:")
            log_lines.append(str(getattr(rep, 'longrepr', 'No traceback info')))
            log_lines.append("="*80)

        # Capture failure stats (test failures)
        failures = terminalreporter.stats.get('failed', [])
        log_lines.append(f"Total test failures: {len(failures)}")
        for rep in failures:
            log_lines.append(f"FAIL in {getattr(rep, 'nodeid', 'unknown')}:")
            log_lines.append(str(getattr(rep, 'longrepr', 'No traceback info')))
            log_lines.append("="*80)

        terminalreporter.section("Windows CI diagnostics")
        for line in log_lines:
            terminalreporter.write_line(line)

    diagnostics_path = os.environ.get("FPDB_QT_DIAGNOSTICS")
    if diagnostics_path:
        from tests.helpers.qt_visual_diagnostics import build_report, write_report

        report_path = write_report(diagnostics_path, build_report(terminalreporter, exitstatus, config))
        terminalreporter.section("Qt visual diagnostics")
        terminalreporter.write_line(f"Wrote privacy-safe JSON diagnostics to {report_path}")


def pytest_runtest_call(item):
    if os.environ.get("FPDB_QT_DIAGNOSTICS"):
        from tests.helpers.qt_visual_diagnostics import begin_test

        begin_test(item.nodeid)


def pytest_runtest_logreport(report):
    if os.environ.get("FPDB_QT_DIAGNOSTICS"):
        from tests.helpers.qt_visual_diagnostics import log_report

        log_report(report)


@pytest.fixture
def qt_visual_diagnostic():
    """Record an explicit, privacy-safe expected/actual detail for the active test."""
    from tests.helpers.qt_visual_diagnostics import record_visual_detail

    return record_visual_detail


# Collect on the main thread only, as fpdb and the HUD do (#707). Left to
# Python, a collection runs on whichever thread crosses the threshold: a worker
# such as HudReadWorker then destroyed widgets of the main thread, and the Qt
# suite deadlocked on it. Between tests, on the main thread, the policy of
# fpdb_3_legacy.main_thread_gc runs instead of its timer.
def pytest_sessionstart():
    import gc

    gc.disable()


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown():
    import gc

    if os.environ.get("FPDB_QT_DIAGNOSTICS"):
        from tests.helpers.qt_visual_diagnostics import end_test

        end_test()
    from fpdb_3_legacy.main_thread_gc import collect_if_due

    gc.disable()  # in case a test turned it back on
    collect_if_due()


# --- Windows the Qt tests leave behind (#765) -----------------------------------------
#
# The whole Qt suite shares one process and one QApplication. A dialog a test
# builds and never closes stays alive for the rest of the run, and every
# ``QApplication.setStyleSheet`` (a theme change) re-polishes all the widgets
# alive. The HUD editor has about 1,200 widgets: with a hundred of them left
# over, the two theme test files took 93 of the 96 minutes of the Qt step.
#
# Only the windows of these classes are disposed. Deleting every top-level
# widget crashes: combo-box popups, pyqtgraph's menus and the views of the
# stats tabs are owned elsewhere, and some tests keep a window across tests.
LEAKY_WINDOWS = frozenset({"ModernHudPreferences", "HudDesignCanvas", "_CanvasChip"})

# A module marked ``disposes_windows`` goes further (#1068): after each of its
# tests, every window without a parent that the test opened is disposed,
# whatever its class -- the stats, viewer and replayer screens build menus,
# filter panels and pop-ups without one, and about 15,000 widgets were alive
# by the time the text-size and theme tests ran. Left alone:
# - windows already open when the test started: a module fixture's, or one an
#   earlier test keeps;
# - windows C++ created (Qt's own, pyqtgraph's): their owner keeps a plain
#   pointer to them, and deleting one under it segfaults. A window Python
#   created is safe: deleting it invalidates its wrapper.
# The mark is set file by file, on the files that measurably left widgets
# behind; a file whose tests keep windows across tests must not take it.

# What a healthy run leaves alive at the end is about 200 widgets: 110,000
# before #765, 9,000 before #1068. The ceiling leaves room for new tests.
MAX_WIDGETS_ALIVE = 3_000


def _qt_widgets():
    """QApplication and the shiboken module, once PySide6 is really loaded."""
    if isinstance(sys.modules.get("PySide6"), MagicMock):
        return None
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets is None or isinstance(widgets, MagicMock):
        return None
    app = widgets.QApplication.instance()
    return (app, sys.modules["shiboken6"]) if app is not None and "shiboken6" in sys.modules else None


def _top_levels(app, shiboken):
    return {shiboken.getCppPointer(w)[0]: w for w in app.topLevelWidgets()}


@pytest.fixture(autouse=True)
def _dispose_leaked_windows(request):
    """Close the HUD editor windows a test opened and did not close.

    In a module marked ``disposes_windows``, every window the test opened.
    """
    qt = _qt_widgets()
    before = _top_levels(*qt).keys() if qt else frozenset()
    yield
    qt = _qt_widgets()
    if qt is None:
        return
    app, shiboken = qt
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QWidget

    every_window = request.node.get_closest_marker("disposes_windows") is not None
    disposed = False
    for pointer, window in _top_levels(app, shiboken).items():
        if pointer in before:
            continue
        if every_window:
            if not shiboken.createdByPython(window):
                continue
        elif not any(cls.__name__ in LEAKY_WINDOWS for cls in type(window).__mro__):
            continue
        # Qt's own parent(): some windows keep their owner in a ``parent`` attribute.
        if QWidget.parent(window) is None:
            window.hide()
            window.deleteLater()
            disposed = True
    if disposed:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(scope="module")
def collected_widgets():
    """Free the widgets only a reference cycle still holds, before a module restyles the application.

    The suite collects garbage on the main thread when the collector's
    thresholds say so (#707), and a widget caught in a cycle that has reached
    the oldest generation waits for a full collection. Until then every
    ``QApplication.setStyleSheet`` re-polishes it: before the text-size and
    theme tests, about half of the widgets alive were such garbage (#1068).
    """
    import gc

    gc.collect()
    qt = _qt_widgets()
    if qt is not None:
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session):
    """Fail the run when widgets pile up again, before the CI slows to a crawl."""
    qt = _qt_widgets()
    if qt is None:
        return
    alive = len(qt[0].allWidgets())
    if alive > MAX_WIDGETS_ALIVE:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(
                f"{alive} widgets are still alive after the tests (the limit is {MAX_WIDGETS_ALIVE}): "
                "a test leaves windows open. Every theme change re-polishes them all and the Qt "
                "suite slows down; close or delete them at the end of the test, or mark the file "
                "disposes_windows (#765, #1068).",
                red=True,
            )
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


#: The site name :func:`reviewed_room` registers.
REVIEWED_TEST_ROOM = "Reviewed Test Room"


@pytest.fixture
def reviewed_room(monkeypatch):
    """A room whose reviewed policy allows every HUD capability (#756).

    No real room does yet: every live table gets the static HUD. Tests of the
    dynamic and positional paths themselves seat their HUD in this room.
    """
    from fpdb_3_legacy import hud_room_policy

    monkeypatch.setitem(
        hud_room_policy.ROOM_POLICIES,
        REVIEWED_TEST_ROOM.casefold(),
        hud_room_policy.RoomPolicy(REVIEWED_TEST_ROOM, hud_room_policy.UNRESTRICTED, "allowed for tests"),
    )
    return REVIEWED_TEST_ROOM


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    """Keep tests requiring Qt fixtures in the Qt CI selection."""
    for item in items:
        if {"qapp", "qtbot"}.intersection(item.fixturenames):
            item.add_marker(pytest.mark.qt)
