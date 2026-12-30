"""Exercise the desktop HUD tab and its real Qt checkbox without a user database."""

import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget

from fpdb_3_legacy import ConfigInitializer, GuiAutoImport, Options


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def desktop(app, monkeypatch):
    assert app is not None
    # Loading the actual desktop module normally initializes the user's config.
    # Prevent that startup side effect while exercising its real tab methods.
    path = Path(__file__).parents[1] / "fpdb_3_legacy" / "fpdb.pyw"
    monkeypatch.syspath_prepend(str(path.parent))
    loader = importlib.machinery.SourceFileLoader("wave2_desktop", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    options = SimpleNamespace(autoimport=False, log_level="EMPTY")
    with (
        patch.object(ConfigInitializer, "ensure_config_initialized"),
        patch.object(Options, "fpdb_options", return_value=(options, [])),
        patch("loggingFpdb.setup_logging"),
    ):
        loader.exec_module(module)

    class Desktop(module.fpdb):
        def __init__(self):
            QMainWindow.__init__(self)
            self.nb = QTabWidget()
            self.nb_tab_names = []
            self.threads = []
            self.settings = {
                "db-host": "localhost",
                "db-user": "test",
                "db-password": "",
                "db-databaseName": "test",
                "global_lock": MagicMock(),
            }
            self.settings["global_lock"].acquire.return_value = True
            self.config = MagicMock()
            self.config.get_import_parameters.return_value = {"interval": "5"}
            self.sql = None

    window = Desktop()

    def launch_hud(tab):
        process = MagicMock()
        process.poll.return_value = None
        tab.pipe_to_hud = process

    with (
        patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()),
        patch.object(GuiAutoImport.GuiAutoImport, "_setup_config_observer"),
        patch.object(GuiAutoImport.GuiAutoImport, "updatePaths"),
        patch.object(GuiAutoImport.GuiAutoImport, "start_swc_native_capture"),
        patch.object(GuiAutoImport.GuiAutoImport, "_launch_hud", autospec=True, side_effect=launch_hud) as launch,
        patch.object(GuiAutoImport, "AutoImportThread", FakeImportThread),
    ):
        yield window, options, launch
        for tab in window.threads:
            tab.shutdown_workers()
        window.hide()
        window.deleteLater()


class FakeImportThread(QThread):
    finished = Signal()
    error = Signal(str)
    db_offline = Signal(str)
    storage_fault = Signal(str)
    starts = 0

    def __init__(self, *args, **kwargs):
        super().__init__()

    def start(self):
        type(self).starts += 1


def test_desktop_start_is_one_shot_and_manual_stop_is_respected(desktop):
    window, options, launch = desktop
    FakeImportThread.starts = 0
    window.tab_auto_import(None)
    tab = window.threads[0]
    lock = window.settings["global_lock"]
    assert not tab.startButton.isChecked()
    lock.acquire.assert_not_called()
    launch.assert_not_called()

    options.autoimport = True
    # Reopening an existing tab must not create another importer.
    window.tab_auto_import(None)
    assert len(window.threads) == 1
    assert tab.startButton.isChecked()
    assert tab.doAutoImportBool
    assert tab.importtimer.isActive()
    assert FakeImportThread.starts == 1
    lock.acquire.assert_called_once_with(wait=False, source="AutoImport")
    launch.assert_called_once()
    timer = tab.importtimer
    tab.startButton.setChecked(True)
    window.tab_auto_import(None)
    assert tab.importtimer is timer
    assert FakeImportThread.starts == 1
    tab.startButton.setChecked(False)
    assert not timer.isActive()
    lock.release.assert_called_once()
    window.tab_auto_import(None)
    assert not tab.startButton.isChecked()
    assert FakeImportThread.starts == 1


def test_busy_lock_is_retryable_and_never_released(desktop):
    window, options, launch = desktop
    lock = window.settings["global_lock"]
    lock.acquire.return_value = False
    options.autoimport = True
    window.tab_auto_import(None)
    tab = window.threads[0]
    assert not options.autoimport
    assert not tab.startButton.isChecked()
    assert not tab.doAutoImportBool
    assert tab.importtimer is None
    assert "Global lock not available" in tab.textview.toPlainText()
    lock.release.assert_not_called()
    launch.assert_not_called()

    lock.acquire.return_value = True
    tab.startButton.setChecked(True)
    assert tab.doAutoImportBool
    tab.startButton.setChecked(False)
    lock.release.assert_called_once()


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX flock")
def test_busy_real_lock_preserves_owner_and_manual_retry(desktop, tmp_path, monkeypatch):
    from fpdb_3_legacy import interlocks

    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    owner = interlocks.InterProcessLockFcntl("wave2-desktop")
    contender = interlocks.InterProcessLockFcntl("wave2-desktop")
    window, options, _ = desktop
    window.settings["global_lock"] = contender
    assert owner.acquire("other importer")
    try:
        options.autoimport = True
        window.tab_auto_import(None)
        tab = window.threads[0]
        assert not tab.startButton.isChecked()
        assert interlocks.read_lock_owner(owner.name) == "other importer"
        owner.release()
        tab.startButton.setChecked(True)
        assert tab.doAutoImportBool
        assert interlocks.read_lock_owner(owner.name) == "AutoImport"
        tab.startButton.setChecked(False)
        assert interlocks.read_lock_owner(owner.name) is None
    finally:
        if owner._has_lock:
            owner.release()


def test_initial_flag_starts_once_even_if_initialization_repeats(desktop):
    window, options, launch = desktop
    FakeImportThread.starts = 0
    options.autoimport = True
    window.tab_auto_import(None)
    tab = window.threads[0]
    timer = tab.importtimer
    assert not options.autoimport
    options.autoimport = True
    window.tab_auto_import(None)
    assert not options.autoimport
    assert tab.startButton.isChecked()
    assert tab.importtimer is timer
    assert FakeImportThread.starts == 1
    window.settings["global_lock"].acquire.assert_called_once()
    launch.assert_called_once()


def test_startup_error_cleans_up_and_can_retry(desktop):
    window, options, launch = desktop
    options.autoimport = True
    with patch.object(GuiAutoImport.GuiAutoImport, "updatePaths", side_effect=ValueError("bad paths")):
        window.tab_auto_import(None)
    tab = window.threads[0]
    assert not tab.startButton.isChecked()
    assert not tab.doAutoImportBool
    assert tab.pipe_to_hud is not None
    window.settings["global_lock"].release.assert_called_once()
    tab.startButton.setChecked(True)
    assert tab.doAutoImportBool
    assert launch.call_count == 1


def test_failed_hud_launch_keeps_import_running_and_can_retry(desktop):
    window, options, launch = desktop
    lock = window.settings["global_lock"]
    launch.side_effect = OSError("HUD unavailable")
    options.autoimport = True
    window.tab_auto_import(None)
    tab = window.threads[0]
    assert tab.startButton.isChecked()
    assert tab.doAutoImportBool
    assert tab.importtimer.isActive()
    assert not tab.hudButton.isChecked()
    assert "Could not start HUD" in tab.textview.toPlainText()
    lock.release.assert_not_called()

    launch.side_effect = lambda tab: setattr(tab, "pipe_to_hud", MagicMock())
    tab.hudButton.setChecked(True)
    assert tab.doAutoImportBool
    tab.pipe_to_hud.poll.return_value = None
    tab.startButton.setChecked(False)
    assert lock.release.call_count == 1
    assert tab.pipe_to_hud is not None


def test_early_hud_exit_keeps_import_running_and_allows_retry(desktop):
    window, options, launch = desktop
    options.autoimport = True
    window.tab_auto_import(None)
    tab = window.threads[0]
    tab.pipe_to_hud.poll.return_value = 7
    tab._check_hud_process_started()
    assert tab.startButton.isChecked()
    assert tab.doAutoImportBool
    assert tab.importtimer.isActive()
    assert tab.pipe_to_hud is None
    window.settings["global_lock"].release.assert_not_called()
    tab.hudButton.setChecked(True)
    assert tab.doAutoImportBool
    assert launch.call_count == 2


def test_unexpected_hud_error_does_not_stop_import(desktop):
    window, options, launch = desktop
    lock = window.settings["global_lock"]
    launch.side_effect = RuntimeError("unexpected launch failure")
    options.autoimport = True
    window.tab_auto_import(None)
    tab = window.threads[0]
    assert tab.startButton.isChecked()
    assert tab.doAutoImportBool
    lock.release.assert_not_called()
    launch.side_effect = lambda tab: setattr(tab, "pipe_to_hud", MagicMock())
    tab.hudButton.setChecked(True)
    assert tab.doAutoImportBool


def test_summary_failure_still_releases_resources_and_allows_retry(desktop):
    window, options, _ = desktop
    options.autoimport = True
    window.tab_auto_import(None)
    tab = window.threads[0]
    process = tab.pipe_to_hud
    lock = window.settings["global_lock"]
    tab.importer.autoSummaryGrab.side_effect = RuntimeError("summary read failed")
    tab.startButton.setChecked(False)
    lock.release.assert_called_once()
    process.terminate.assert_not_called()
    assert tab.pipe_to_hud is process
    assert not tab.doAutoImportBool
    assert tab.startButton.isEnabled()
    tab.importer.autoSummaryGrab.side_effect = None
    tab.startButton.setChecked(True)
    assert tab.doAutoImportBool


def test_hud_launch_preserves_argument_boundaries(tmp_path, monkeypatch):
    commands = []
    monkeypatch.setattr(
        GuiAutoImport.subprocess, "Popen", lambda command, **kwargs: commands.append(command) or MagicMock(pid=123)
    )
    tab = SimpleNamespace(
        config=SimpleNamespace(install_method="source"),
        settings={"cl_options": ["--autoimport", "--data-dir", str(tmp_path / "profile with spaces")]},
        _hud_base_path=lambda: str(Path(GuiAutoImport.__file__).parent),
    )
    GuiAutoImport.GuiAutoImport._launch_hud(tab)
    command = commands[0]
    assert command[-3:] == ["--autoimport", "--data-dir", str(tmp_path / "profile with spaces")]
    assert command[-4] == str(Path(GuiAutoImport.__file__).parent / "HUD_main.pyw")
    # Windows invokes the interpreter explicitly before the script.
    assert len(command) == (5 if sys.platform == "win32" else 4)


def test_import_only_then_normal_and_back(desktop):
    window, _, launch = desktop
    window.tab_auto_import(None)
    tab = window.threads[0]
    lock = window.settings["global_lock"]
    assert not tab.import_only_check.isChecked()

    tab.import_only_check.setChecked(True)
    tab.startButton.setChecked(True)
    assert tab.doAutoImportBool
    assert not tab.import_only_check.isEnabled()
    tab.importer.setCallHud.assert_called_with(False)
    launch.assert_not_called()
    assert tab.importtimer.isActive()
    tab.startButton.setChecked(False)
    assert tab.import_only_check.isEnabled()

    tab.import_only_check.setChecked(False)
    tab.startButton.setChecked(True)
    tab.importer.setCallHud.assert_called_with(True)
    launch.assert_called_once()
    tab.startButton.setChecked(False)
    tab.hudButton.setChecked(False)
    tab.import_only_check.setChecked(True)
    tab.startButton.setChecked(True)
    tab.importer.setCallHud.assert_called_with(False)
    launch.assert_called_once()
    tab.startButton.setChecked(False)
    assert lock.release.call_count == 3


def test_import_only_busy_lock_can_retry(desktop):
    window, _, launch = desktop
    window.tab_auto_import(None)
    tab = window.threads[0]
    lock = window.settings["global_lock"]
    tab.import_only_check.setChecked(True)
    lock.acquire.return_value = False
    tab.startButton.setChecked(True)
    assert not tab.doAutoImportBool
    assert tab.import_only_check.isEnabled()
    lock.release.assert_not_called()
    launch.assert_not_called()
    lock.acquire.return_value = True
    tab.startButton.setChecked(True)
    assert tab.doAutoImportBool
    tab.startButton.setChecked(False)
    lock.release.assert_called_once()
    launch.assert_not_called()


def test_hud_and_import_can_run_independently(desktop):
    window, _, launch = desktop
    window.tab_auto_import(None)
    tab = window.threads[0]
    tab.hudButton.setChecked(True)
    hud = tab.pipe_to_hud
    assert hud is not None
    assert not tab.doAutoImportBool
    tab.startButton.setChecked(True)
    assert tab.doAutoImportBool and tab.pipe_to_hud is hud
    launch.assert_called_once()
    tab.hudButton.setChecked(False)
    assert tab.doAutoImportBool and tab.pipe_to_hud is None
    hud.terminate.assert_called_once()
    tab.startButton.setChecked(False)
    assert not tab.doAutoImportBool
    assert tab.pipe_to_hud is None


def test_hud_launch_inherits_parent_session_and_private_token(monkeypatch):
    from fpdb_3_legacy.hud_diagnostics import SESSION_ENV_VAR
    from fpdb_3_legacy.hud_lifecycle import HUD_TOKEN_ENV

    monkeypatch.setenv(SESSION_ENV_VAR, "temporary")
    monkeypatch.delenv(SESSION_ENV_VAR)
    tab = SimpleNamespace(
        importer=SimpleNamespace(),
        config=SimpleNamespace(install_method="source"),
        settings={"cl_options": []},
        _hud_base_path=lambda: str(Path(GuiAutoImport.__file__).parent),
    )
    with patch.object(GuiAutoImport.subprocess, "Popen", return_value=MagicMock()) as spawn:
        GuiAutoImport.GuiAutoImport._launch_hud(tab)
    env = spawn.call_args.kwargs["env"]
    assert env[SESSION_ENV_VAR] == GuiAutoImport.session_id()
    assert env[HUD_TOKEN_ENV] == tab.importer.hud_notification_token
    assert HUD_TOKEN_ENV not in GuiAutoImport.os.environ


def test_native_hand_notifications_obey_hud_ownership(desktop):
    window, _, _ = desktop
    window.tab_auto_import(None)
    tab = window.threads[0]
    tab.hudButton.setChecked(True)
    tab.importer.callHud = True
    tab.importer.hud_notification_token = "launch-a"
    tab.importer.hud_notification_guard = lambda: False
    tab._notify_hud_of_hand(123)
    tab.importer.zmq_sender.send_hand_id.assert_not_called()
    tab.importer.hud_notification_guard = lambda: True
    tab._notify_hud_of_hand(123)
    tab.importer.zmq_sender.send_hand_id.assert_called_once_with(123, "launch-a")
