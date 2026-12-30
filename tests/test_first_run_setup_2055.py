"""First-run configuration and validation on disposable profiles."""

from pathlib import Path
from shutil import copyfile

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.first_run_setup import RoomChoice, find_rooms, needs_setup, save_setup, validate_rooms

EXAMPLE = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "custom.xml"
    copyfile(EXAMPLE, path)
    return Config(file=str(path))


def test_new_profile_and_deferred_resume(config, tmp_path):
    config.example_copy = True  # Simulate the newly created default profile.
    assert needs_setup(config)
    folder = tmp_path / "hands"
    folder.mkdir()
    save_setup(config, [RoomChoice("PokerStars", "TestHero", str(folder))], "deferred")
    reopened = Config(file=config.file)
    assert not needs_setup(reopened)
    assert reopened.supported_sites["PokerStars"].screen_name == "TestHero"
    assert reopened.supported_sites["PokerStars"].HH_path == str(folder)
    assert reopened.general["first_run_setup"] == "deferred"
    save_setup(reopened, [RoomChoice("PokerStars", "TestHero", str(folder))], "done")
    assert Config(file=config.file).general["first_run_setup"] == "done"


def test_validation_prevents_missing_and_duplicate_folders(tmp_path):
    folder = tmp_path / "hands"
    folder.mkdir()
    assert validate_rooms([RoomChoice("PokerStars", "", str(folder))])
    assert validate_rooms([RoomChoice("PokerStars", "Hero", str(folder / "missing"))])
    assert validate_rooms([RoomChoice("PokerStars", "Hero", str(folder)), RoomChoice("Winamax", "Hero", str(folder))])
    assert (
        validate_rooms([RoomChoice("PokerStars", "Hero", str(folder)), RoomChoice("Winamax", "", "", enabled=False)])
        is None
    )


def test_import_only_room_never_enables_live_hud(config, tmp_path):
    folder = tmp_path / "exports"
    folder.mkdir()
    save_setup(config, [RoomChoice("CoinPoker", "TestHero", str(folder))], "done")
    site = Config(file=config.file).supported_sites["CoinPoker"]
    assert site.enabled
    assert not site.aux_enabled


def test_existing_profile_is_not_started_again(config, tmp_path):
    folder = tmp_path / "hands"
    folder.mkdir()
    save_setup(config, [RoomChoice("Winamax", "ExistingHero", str(folder))], "done")
    config.general.pop("first_run_setup")
    assert not needs_setup(config)


def test_failed_save_keeps_profile_and_live_configuration(config, tmp_path, monkeypatch):
    folder = tmp_path / "hands"
    folder.mkdir()
    before = Path(config.file).read_bytes()

    def fail():
        raise OSError("disposable failure")

    monkeypatch.setattr(config, "save", fail)
    with pytest.raises(OSError):
        save_setup(config, [RoomChoice("Winamax", "TestHero", str(folder))], "done")
    assert Path(config.file).read_bytes() == before
    assert not needs_setup(config)


def test_multiple_rooms_preserve_unrelated_preferences(config, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    database = config.db_selected
    save_setup(config, [RoomChoice("Winamax", "One", str(first)), RoomChoice("PokerStars", "Two", str(second))], "done")
    assert config.db_selected == database
    assert config.supported_sites["Winamax"].screen_name == "One"
    assert config.supported_sites["PokerStars"].screen_name == "Two"


def test_detected_wpn_skin_maps_to_configured_room(config, monkeypatch, tmp_path):
    class Detector:
        supported_sites = ["ACR"]

        def __init__(self, **_kwargs):
            pass

        def get_all_pokerstars_variants(self):
            return []

        get_all_ipoker_skins = get_all_pokerstars_variants
        get_all_partypoker_skins = get_all_pokerstars_variants

        def get_site_info(self, site):
            assert site == "ACR"
            return {"detected": True, "skin": "Americas Cardroom", "hhpath": str(tmp_path), "heroname": "Player"}

    monkeypatch.setattr("fpdb_3_legacy.first_run_setup.DetectInstalledSites", Detector)
    assert RoomChoice("WinningPoker", "Player", str(tmp_path)) in find_rooms(config)


def test_resuming_deferred_setup_disables_unselected_template_rooms(config, tmp_path):
    save_setup(config, [], "deferred")
    save_setup(config, [RoomChoice("Winamax", "Player", str(tmp_path))], "done")
    reopened = Config(file=config.file)
    assert reopened.supported_sites["Winamax"].enabled
    assert not reopened.supported_sites["PokerStars"].enabled
