"""Auto Import interval selection, persistence and scheduling."""

from __future__ import annotations

import multiprocessing
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from fpdb_3_legacy import GuiAutoImport
from fpdb_3_legacy.config_write_lock import config_write_lock
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Hud import Hud
from fpdb_3_legacy.import_intervals import ImportIntervals, ImportPollClock, valid_interval


@pytest.fixture
def config(tmp_path):
    source = Path(__file__).resolve().parents[1] / "HUD_config.xml"
    target = tmp_path / "HUD_config.xml"
    shutil.copy(source, target)
    return Config(file=str(target))


@pytest.mark.parametrize("value", [0, -1, 86401, 1.5, True, "", None, "nan"])
def test_invalid_intervals(value):
    with pytest.raises(ValueError):
        valid_interval(value)


def test_defaults_and_override():
    intervals = ImportIntervals.from_settings({"interval": "5"})
    assert intervals == ImportIntervals(5, 5)
    intervals = ImportIntervals.from_settings({"interval": "5", "backgroundInterval": "60"})
    assert intervals.effective(True) == 5
    assert intervals.effective(False) == 60
    assert intervals.effective(False, 2) == intervals.effective(True, 2) == 2
    assert ImportIntervals.from_settings({"interval": "bad", "backgroundInterval": "bad"}) == ImportIntervals(10, 10)


def test_persistence_and_reset(config):
    config.set_import_intervals(3, 45)
    other = Config(file=config.file)
    assert ImportIntervals.from_settings(other.get_import_parameters()) == ImportIntervals(3, 45)
    other.set_import_intervals(7, None)
    assert config.changed_on_disk()
    config.reload()
    assert config.get_import_parameters()["backgroundInterval"] is None
    assert ImportIntervals.from_settings(config.get_import_parameters()) == ImportIntervals(7, 7)


def test_failed_save_restores_memory_and_disk(config, monkeypatch):
    before = Path(config.file).read_bytes()
    original = config.get_import_parameters()["interval"]
    monkeypatch.setattr(config, "save", MagicMock(side_effect=OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        config.set_import_intervals(9, 99)
    assert Path(config.file).read_bytes() == before
    assert config.get_import_parameters()["interval"] == original
    assert config.get_import_parameters()["backgroundInterval"] is None


def test_hud_layout_and_interval_writes_preserve_each_other(config):
    other = Config(file=config.file)
    barrier = threading.Barrier(2)
    errors = []

    def save_layout():
        try:
            barrier.wait(timeout=5)
            hud = object.__new__(Hud)
            hud.config = other
            hud.layout = {}
            hud.aux_windows = [
                SimpleNamespace(
                    save_layout=lambda _: other.doc.getElementsByTagName("import")[0].setAttribute(
                        "test_layout", "saved"
                    )
                )
            ]
            hud.save_layout()
        except Exception as exc:
            errors.append(exc)

    def save_intervals():
        try:
            barrier.wait(timeout=5)
            config.set_import_intervals(4, 90)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=save_layout), threading.Thread(target=save_intervals)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
        assert not thread.is_alive()
    assert not errors
    result = Config(file=config.file)
    assert ImportIntervals.from_settings(result.get_import_parameters()) == ImportIntervals(4, 90)
    assert result.doc.getElementsByTagName("import")[0].getAttribute("test_layout") == "saved"


def _hold_config_lock(path, acquired, release):
    with config_write_lock(path):
        acquired.set()
        release.wait(10)


def test_config_lock_serializes_another_process(config):
    context = multiprocessing.get_context("spawn")
    acquired, release = context.Event(), context.Event()
    child = context.Process(target=_hold_config_lock, args=(config.file, acquired, release))
    child.start()
    obtained = threading.Event()

    def acquire():
        with config_write_lock(config.file):
            obtained.set()

    worker = threading.Thread(target=acquire)
    try:
        assert acquired.wait(10)
        worker.start()
        assert not obtained.wait(0.15)
    finally:
        release.set()
        child.join(timeout=10)
        if child.is_alive():
            child.terminate()
            child.join(timeout=5)
        if worker.ident is not None:
            worker.join(timeout=20)
    assert child.exitcode == 0
    assert obtained.is_set()



def test_clock_handles_state_changes_and_slow_cycles():
    clock = ImportPollClock(0)
    intervals = ImportIntervals(2, 10)
    assert not clock.due(3, intervals.effective(False))
    assert clock.due(3, intervals.effective(True))
    clock.mark_started(3)
    assert not clock.due(4, intervals.effective(True))
    assert not clock.due(8, intervals.effective(False))
    assert clock.due(13, intervals.effective(False))


def test_headless_switches_on_actual_hud_state_and_reloads(config):
    config.set_import_intervals(2, 5)
    settings = {"db-host": "", "db-user": "", "db-password": "", "db-databaseName": ""}
    with patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()):
        gui = GuiAutoImport.GuiAutoImport(settings, config, cli=True)
    setattr(gui, "updatePaths", MagicMock())
    now = [0.0]
    starts = []

    def sleep(seconds):
        now[0] += seconds
        if now[0] >= 12:
            raise KeyboardInterrupt
        if now[0] == 8:
            config.set_import_intervals(1, 3)

    gui._owns_hud = lambda: 4 <= now[0] < 8
    gui.importer.runUpdated.side_effect = lambda: starts.append(now[0])
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    with patch.object(GuiAutoImport, "time", clock):
        assert gui.run_headless(launch_hud=False) == 0
    assert starts == [0, 4, 6, 9]


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_gui_poll_does_not_overlap_and_uses_saved_intervals(config):
    config.set_import_intervals(2, 8)
    settings = {"db-host": "", "db-user": "", "db-password": "", "db-databaseName": ""}
    with (
        patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()),
        patch.object(GuiAutoImport.GuiAutoImport, "_setup_config_observer"),
    ):
        gui = GuiAutoImport.GuiAutoImport(settings, config)
    gui.doAutoImportBool = True
    gui._poll_clock = ImportPollClock(0)
    gui._owns_hud = lambda: True
    gui.do_import = MagicMock()
    with patch.object(GuiAutoImport, "time", SimpleNamespace(monotonic=lambda: 2)):
        gui._poll_import()
        gui._poll_import()
    gui.do_import.assert_called_once()
    gui.intervalEntry.setValue(4)
    gui._save_intervals()
    assert ImportIntervals.from_settings(config.get_import_parameters()) == ImportIntervals(4, 8)
    gui.close()


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_service_status_survives_cycle_and_hud_changes(config):
    config.set_import_intervals(2, 8)
    settings = {"db-host": "", "db-user": "", "db-password": "", "db-databaseName": ""}
    with (
        patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()),
        patch.object(GuiAutoImport.GuiAutoImport, "_setup_config_observer"),
    ):
        gui = GuiAutoImport.GuiAutoImport(settings, config)
    try:
        gui._owns_hud = lambda: True
        gui.pipe_to_hud = MagicMock()
        gui.doAutoImportBool = True
        gui._update_hud_status()
        assert "HUD running" in gui.hudStatus.text()
        assert "2 seconds" in gui.importStatus.text()
        assert "2 seconds" in gui.interval_status.text()
        gui.import_db_offline()
        assert "Database unreachable" in gui.importStatus.text()
        gui.import_finished()
        assert "2 seconds" in gui.importStatus.text()
        gui._owns_hud = lambda: False
        gui.pipe_to_hud = None
        gui._update_hud_status()
        assert "8 seconds" in gui.importStatus.text()
        assert "8 seconds" in gui.interval_status.text()
        gui.doAutoImportBool = False
        gui._update_hud_status()
        assert "New hands will not arrive" in gui.importStatus.text()
    finally:
        gui.doAutoImportBool = False
        gui.pipe_to_hud = None
        gui.close()


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_gui_slow_worker_and_pending_timeout_do_not_start_another(config):
    config.set_import_intervals(1, 4)
    settings = {"db-host": "", "db-user": "", "db-password": "", "db-databaseName": ""}
    with (
        patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()),
        patch.object(GuiAutoImport.GuiAutoImport, "_setup_config_observer"),
    ):
        gui = GuiAutoImport.GuiAutoImport(settings, config)
    gui.doAutoImportBool = True
    gui._poll_clock = ImportPollClock(0)
    gui._owns_hud = lambda: True
    worker = MagicMock()
    worker.isRunning.return_value = True
    gui.import_thread = worker
    now = [1.0]
    with (
        patch.object(GuiAutoImport, "time", SimpleNamespace(monotonic=lambda: now[0])),
        patch.object(GuiAutoImport, "AutoImportThread") as create_worker,
    ):
        gui._poll_import()
        now[0] = 2
        gui._poll_import()
        create_worker.assert_not_called()
        gui.doAutoImportBool = False
        now[0] = 30
        gui._poll_import()
        create_worker.assert_not_called()
    assert gui._deferred_cycles == 2
    gui.import_thread = None
    gui.close()


def test_headless_override_survives_hud_exit_and_slow_cycles(config):
    config.set_import_intervals(1, 20)
    settings = {"db-host": "", "db-user": "", "db-password": "", "db-databaseName": ""}
    with patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()):
        gui = GuiAutoImport.GuiAutoImport(settings, config, cli=True)
    setattr(gui, "updatePaths", MagicMock())
    now = [0.0]
    starts = []

    def run_cycle():
        starts.append(now[0])
        now[0] += 3  # A slow import must not trigger catch-up cycles.

    def sleep(seconds):
        now[0] += seconds
        if now[0] >= 12:
            raise KeyboardInterrupt

    gui._owns_hud = lambda: now[0] < 5
    gui.importer.runUpdated.side_effect = run_cycle
    with patch.object(GuiAutoImport, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)):
        assert gui.run_headless(interval=2, launch_hud=False) == 0
    assert starts == [0, 5, 10]
    assert ImportIntervals.from_settings(config.get_import_parameters()) == ImportIntervals(1, 20)


@pytest.mark.parametrize("args", [["--quiet", "--interval", "0"], ["--interval", "2"]])
def test_cli_rejects_invalid_or_gui_override(args):
    with pytest.raises(SystemExit) as exc:
        GuiAutoImport.main(args)
    assert exc.value.code == 2


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_gui_and_headless_polling_have_equal_hand_totals_and_latency(config):
    config.set_import_intervals(2, 5)
    settings = {"db-host": "", "db-user": "", "db-password": "", "db-databaseName": ""}
    arrivals = {1, 3, 7, 8, 11, 14}

    def simulate(gui_mode):
        now = [0]
        starts = []
        consumed = set()
        idle = []
        with (
            patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()),
            patch.object(GuiAutoImport.GuiAutoImport, "_setup_config_observer"),
        ):
            tab = GuiAutoImport.GuiAutoImport(settings, config, cli=not gui_mode)
        tab._owns_hud = lambda: 4 <= now[0] < 9 or now[0] >= 12

        def cycle():
            starts.append(now[0])
            new = {hand for hand in arrivals if hand <= now[0]} - consumed
            if not new:
                idle.append(now[0])
            consumed.update(new)

        def sleep(_seconds):
            now[0] += 1
            if now[0] >= 16:
                raise KeyboardInterrupt

        tab.importer.runUpdated.side_effect = cycle
        with patch.object(GuiAutoImport, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)):
            if gui_mode:
                tab.doAutoImportBool = True
                tab._poll_clock = ImportPollClock(0)
                tab.do_import = cycle
                cycle()
                for tick in range(1, 16):
                    now[0] = tick
                    tab._poll_import()
                tab.doAutoImportBool = False
                tab.close()
            else:
                setattr(tab, "updatePaths", MagicMock())
                assert tab.run_headless(launch_hud=False) == 0
        return starts, consumed, idle

    gui = simulate(True)
    headless = simulate(False)
    assert gui == headless
    assert gui[1] == arrivals
    assert gui[2]  # Idle cycles do not import a hand twice.
    assert all(any(hand <= start <= hand + 5 for start in gui[0]) for hand in arrivals)


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_controls_follow_an_already_reloaded_config_without_losing_edits(config):
    settings = {"db-host": "", "db-user": "", "db-password": "", "db-databaseName": ""}
    with (
        patch.object(GuiAutoImport.Importer, "Importer", return_value=MagicMock()),
        patch.object(GuiAutoImport.GuiAutoImport, "_setup_config_observer"),
    ):
        gui = GuiAutoImport.GuiAutoImport(settings, config)
    other = Config(file=config.file)
    other.set_import_intervals(7, 45)
    config.reload()
    assert not config.changed_on_disk()
    gui._reload_intervals()
    assert (gui.intervalEntry.value(), gui.background_interval_entry.value()) == (7, 45)
    gui.intervalEntry.setValue(9)
    other.set_import_intervals(8, 50)
    config.reload()
    gui._reload_intervals()
    assert gui.intervalEntry.value() == 9
    gui.close()
