"""Regression tests for profile bootstrap and interrupted first-run setup."""

from pathlib import Path
from shutil import copyfile

import pytest

from fpdb_3_legacy.ConfigInitializer import ConfigInitializer
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.first_run_setup import RoomChoice, needs_setup, save_pending, save_setup

EXAMPLE = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"


def test_bootstrap_signal_only_applies_to_the_new_profile(tmp_path, monkeypatch):
    first, other = tmp_path / "first.xml", tmp_path / "other.xml"
    copyfile(EXAMPLE, first)
    copyfile(EXAMPLE, other)
    monkeypatch.setattr(ConfigInitializer, "_initialized", False)
    monkeypatch.setattr(ConfigInitializer, "_config", None)
    monkeypatch.setattr(ConfigInitializer, "_config_file", None)
    monkeypatch.setattr(
        "fpdb_3_legacy.Configuration.get_config",
        lambda *_args, **_kwargs: (str(first), True, str(EXAMPLE)),
    )
    bootstrap = ConfigInitializer.initialize(str(first))
    reopened = Config(file=str(first))
    existing = Config(file=str(other))
    assert bootstrap.example_copy
    assert not reopened.example_copy
    assert needs_setup(reopened, bootstrap)
    assert not needs_setup(existing, bootstrap)


def test_pending_resumes_and_deferred_stays_closed(tmp_path):
    path = tmp_path / "profile.xml"
    copyfile(EXAMPLE, path)
    config = Config(file=str(path))
    database = config.db_selected
    assert not needs_setup(config)
    save_pending(config)
    assert config.db_selected == database
    reopened = Config(file=str(path))
    assert needs_setup(reopened)
    save_setup(reopened, [RoomChoice("PokerStars", "Player", str(tmp_path))], "deferred")
    deferred = Config(file=str(path))
    assert not needs_setup(deferred)
    assert deferred.supported_sites["PokerStars"].screen_name == "Player"


def test_failed_pending_save_keeps_original_profile(tmp_path, monkeypatch):
    path = tmp_path / "profile.xml"
    copyfile(EXAMPLE, path)
    config = Config(file=str(path))
    before = path.read_bytes()

    def fail():
        raise OSError("disk unavailable")

    monkeypatch.setattr(config, "save", fail)
    with pytest.raises(OSError):
        save_pending(config)
    assert path.read_bytes() == before
    assert "first_run_setup" not in config.general
