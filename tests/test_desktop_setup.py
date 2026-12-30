"""First-run setup, local room validation and first import."""

from __future__ import annotations

import shutil
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from fpdb_3_legacy.ConfigInitializer import ConfigInitializer
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.desktop_setup import (
    RoomSetup,
    save_appearance,
    save_rooms,
    save_setup_state,
    should_start_setup,
    validate_rooms,
)
from fpdb_3_legacy.GuiDesktopSetup import DesktopSetup, detect_rooms, import_rooms


@pytest.fixture
def setup_config(tmp_path):
    source = Path(__file__).resolve().parents[1] / "HUD_config.xml"
    target = tmp_path / "custom.xml"
    shutil.copy(source, target)
    return Config(file=str(target))


def test_setup_is_profile_local_and_resumable(setup_config):
    config = setup_config
    config.example_copy = False
    assert not should_start_setup(config)
    config.example_copy = True
    assert should_start_setup(config)
    assert not should_start_setup(config, hidden=True)
    save_setup_state(config, "pending")
    reopened = Config(file=config.file)
    assert should_start_setup(reopened)
    save_setup_state(reopened, "skipped")
    reopened = Config(file=config.file)
    assert not should_start_setup(reopened)
    assert should_start_setup(reopened, forced=True)
    assert not should_start_setup(reopened, forced=True, hidden=True)
    save_setup_state(reopened, "complete")
    assert not should_start_setup(Config(file=config.file))


def test_validate_rooms_and_duplicate_paths(tmp_path):
    folder = tmp_path / "hands"
    folder.mkdir()
    supported = {"PokerStars", "Winamax"}
    good = RoomSetup("PokerStars", "Hero", str(folder))
    assert validate_rooms([good], supported) == [good]
    for bad in (
        [],
        [RoomSetup("Unknown", "Hero", str(folder))],
        [RoomSetup("PokerStars", "", str(folder))],
        [RoomSetup("PokerStars", "Hero", str(folder / "missing"))],
        [RoomSetup("PokerStars", "Hero", str(folder), str(folder / "missing"))],
        [good, good],
        [good, RoomSetup("Winamax", "Other", str(folder / "."))],
    ):
        with pytest.raises(ValueError):
            validate_rooms(bad, supported)


def test_save_preserves_other_profile_settings_and_aliases(setup_config, tmp_path):
    config = setup_config
    history = tmp_path / "hands"
    history.mkdir()
    config.set_hero_aliases("PokerStars", ["Old", "Other"])
    config.save()
    save_rooms(config, [RoomSetup("PokerStars", "New", str(history))])
    reopened = Config(file=config.file)
    site = reopened.get_site_parameters("PokerStars")
    assert site["enabled"]
    assert site["screen_name"] == "New"
    assert site["HH_path"] == str(history)
    assert reopened.get_hero_aliases("PokerStars") == ["New", "Other"]
    assert not should_start_setup(reopened)


def test_new_setup_disables_unselected_template_rooms(setup_config, tmp_path):
    save_setup_state(setup_config, "pending")
    save_rooms(setup_config, [RoomSetup("PokerStars", "Hero", str(tmp_path))])
    assert setup_config.supported_sites["PokerStars"].enabled
    assert not setup_config.supported_sites["Winamax"].enabled


def test_explicit_config_does_not_trigger_first_run(setup_config):
    reopened = Config(file=setup_config.file)
    assert reopened.example_copy is False
    assert not should_start_setup(reopened)


def test_bootstrapped_profile_survives_second_config_load(setup_config, tmp_path, monkeypatch):
    from fpdb_3_legacy import Configuration

    monkeypatch.setattr(ConfigInitializer, "_initialized", False)
    monkeypatch.setattr(ConfigInitializer, "_config", None)
    monkeypatch.setattr(ConfigInitializer, "_config_file", None)
    monkeypatch.setattr(Configuration, "get_config", lambda *_args: (setup_config.file, True, None))
    bootstrap = ConfigInitializer.initialize()
    reopened = Config(file=setup_config.file)
    assert not reopened.example_copy
    assert should_start_setup(reopened, bootstrap=bootstrap)
    other_path = tmp_path / "other.xml"
    shutil.copy(setup_config.file, other_path)
    assert not should_start_setup(Config(file=str(other_path)), bootstrap=bootstrap)
    save_setup_state(reopened, "skipped")
    assert not should_start_setup(reopened, bootstrap=bootstrap)


def test_appearance_is_saved_to_selected_config(setup_config):
    save_appearance(setup_config, "light_blue.xml", "material_light")
    reopened = Config(file=setup_config.file)
    assert reopened.general["qt_material_theme"] == "light_blue.xml"
    assert reopened.general["popup_theme"] == "material_light"


def test_failed_save_keeps_last_valid_profile(setup_config, tmp_path, monkeypatch):
    config = setup_config
    before = Path(config.file).read_bytes()
    monkeypatch.setattr(config, "save", MagicMock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        save_rooms(config, [RoomSetup("PokerStars", "New", str(tmp_path))])
    assert Path(config.file).read_bytes() == before


def test_detection_matches_only_known_rooms(setup_config, monkeypatch):
    from fpdb_3_legacy import DetectInstalledSites as detection

    detector = MagicMock()
    detector.sitestatusdict = {
        "PokerStars": {"detected": True, "heroname": "Hero", "hhpath": "/local/stars"},
        "Unknown network": {"detected": True, "hhpath": "/local/unknown"},
    }
    detector.get_all_pokerstars_variants.return_value = []
    detector.get_all_ipoker_skins.return_value = []
    detector.get_all_partypoker_skins.return_value = []
    constructor = MagicMock(return_value=detector)
    monkeypatch.setattr(detection, "DetectInstalledSites", constructor)
    assert detect_rooms(setup_config) == [RoomSetup("PokerStars", "Hero", "/local/stars")]
    constructor.assert_called_once_with(config=setup_config)


def test_wizard_manual_path_and_skip(qapp, setup_config, tmp_path, monkeypatch):
    def unexpected_warning(_parent, _title, message):
        pytest.fail(message)

    monkeypatch.setattr("fpdb_3_legacy.GuiDesktopSetup.QMessageBox.warning", unexpected_warning)
    wizard = DesktopSetup(setup_config, {}, detect_on_entry=False)
    wizard.show()
    qapp.processEvents()
    wizard.next()
    assert wizard.currentId() == 1
    wizard._add_room(RoomSetup("PokerStars", "Hero", str(tmp_path)))
    wizard.next()
    assert wizard.currentId() == 2
    assert wizard.rooms[0].hero == "Hero"
    assert not wizard.import_ok
    wizard._skip()
    assert Config(file=setup_config.file).general["desktop_setup"] == "skipped"
    wizard.deleteLater()


def test_close_waits_for_worker_and_keeps_setup_pending(qtbot, setup_config):
    save_setup_state(setup_config, "pending")
    wizard = DesktopSetup(setup_config, {})
    qtbot.addWidget(wizard)
    wizard.show()
    started, release = threading.Event(), threading.Event()

    def operation(_worker):
        started.set()
        release.wait(timeout=5)

    wizard._start_worker(operation, MagicMock())
    assert started.wait(timeout=5)
    wizard.close()
    assert wizard.close_pending
    with qtbot.waitSignal(wizard.finished, timeout=5000):
        release.set()
    assert should_start_setup(Config(file=setup_config.file))


def test_empty_setup_detects_in_background_once(qtbot, setup_config, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def detect(_config):
        started.set()
        release.wait(timeout=5)
        return []

    monkeypatch.setattr("fpdb_3_legacy.GuiDesktopSetup.detect_rooms", detect)
    wizard = DesktopSetup(setup_config, {})
    qtbot.addWidget(wizard)
    wizard.show()
    wizard.next()
    assert started.wait(timeout=5)
    assert not wizard.button(wizard.WizardButton.NextButton).isEnabled()
    release.set()
    qtbot.waitUntil(lambda: wizard.worker is None, timeout=5000)
    assert wizard.button(wizard.WizardButton.NextButton).isEnabled()
    wizard.close()


def test_import_uses_bulk_engine_without_hud_or_file_moves(tmp_path):
    worker = SimpleNamespace(importer=None, cancelled=False, progress=MagicMock(), detail=MagicMock())
    importer = MagicMock()
    importer.runImport.return_value = (1, 0, 0, 0, 0, 1)
    rooms = [RoomSetup("PokerStars", "Hero", str(tmp_path))]
    with patch("fpdb_3_legacy.GuiDesktopSetup.Importer.Importer", return_value=importer) as factory:
        assert import_rooms(worker, object(), {"moveimportedfiles": True}, rooms, None)[0] == 1
    importer.setCallHud.assert_called_once_with(False)
    importer.addBulkImportImportFileOrDir.assert_called_once_with(str(tmp_path), site="PokerStars")
    assert factory.call_args.args[1]["moveimportedfiles"] is False
    assert factory.call_args.args[1]["movefailedfiles"] is False


def test_first_import_reaches_sqlite(legacy_config, fresh_db, tmp_path):
    source = Path(__file__).resolve().parents[1] / "tests/fixtures/hands/pokerstars/holdem/cash_nl_6max.txt"
    folder = tmp_path / "hands"
    folder.mkdir()
    shutil.copy(source, folder / "history.txt")
    worker = SimpleNamespace(importer=None, cancelled=False, progress=MagicMock(), detail=MagicMock())
    try:
        result = import_rooms(
            worker,
            legacy_config,
            {"testData": False, "threads": 1},
            [RoomSetup("PokerStars", "Hero", str(folder))],
            None,
        )
        assert result[0] > 0
        assert result[4] == 0
        assert (folder / "history.txt").exists()
    finally:
        if worker.importer:
            worker.importer.close()
