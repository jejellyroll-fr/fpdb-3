"""Starting copies: the right command, the right data, and nothing half done (#1360, #1359)."""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.tiramisu import installs, launch, profiles, settings
from tests.helpers.tiramisu_copies import make_packaged, make_source

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in interpreter is a symbolic link")


@pytest.fixture(autouse=True)
def user(tmp_path: Path, monkeypatch) -> Path:
    """A user with data of their own, which nothing here may change."""
    home = tmp_path / "home of alice"
    (home / ".fpdb" / "database").mkdir(parents=True)
    (home / ".fpdb" / "HUD_config.xml").write_text("<mine/>", encoding="utf-8")
    (home / ".fpdb" / "database" / "fpdb.db3").write_bytes(b"hands")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(profiles.HOME_ENV, str(tmp_path / "launcher"))
    monkeypatch.delenv("FPDB_DATA_DIR", raising=False)
    return home


@pytest.fixture
def starter():
    made = launch.Starter()
    yield made
    for instance in made.instances.values():
        if instance.process.poll() is None:
            instance.process.kill()
        instance.process.wait(10)


def _until(condition: Callable[[], bool]) -> None:
    end = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.02)


def _written(data: Path) -> dict:
    """What the stand-in said about itself, once it has said it."""
    path = data / "written.json"

    def complete() -> bool:
        try:
            return bool(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return False

    _until(complete)
    return json.loads(path.read_text(encoding="utf-8"))


def _contents(folder: Path) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _plan(slot: str, root: Path, *, test: bool = True) -> launch.Plan:
    found = installs.inspect(root)
    assert found is not None
    return launch.plan(slot, found, profiles.profile(slot) if test else None)


def _stop(instance: launch.Instance) -> None:
    (instance.plan.data_dir / "stop").touch()
    instance.process.wait(10)


# -- one copy -------------------------------------------------------------------------------------------------


def test_a_source_copy_runs_its_own_source(tmp_path: Path, starter: launch.Starter) -> None:
    root = make_source(tmp_path / "source with spaces")

    instance = starter.start(_plan("development", root))

    told = _written(instance.plan.data_dir)
    assert told["root"] == str(root.resolve())
    assert told["cwd"] == str(root.resolve())
    assert told["env"]["FPDB_DATA_DIR"] == str(instance.plan.data_dir)
    _stop(instance)
    assert instance.state(starter.now()) == launch.CLOSED


def test_the_launchers_own_environment_is_left_alone(tmp_path: Path, starter: launch.Starter) -> None:
    before = dict(os.environ)

    _stop(starter.start(_plan("development", make_source(tmp_path / "source"))))

    assert dict(os.environ) == before


def test_a_packaged_launcher_keeps_its_libraries_to_itself(tmp_path: Path, monkeypatch) -> None:
    for name, value in {
        "_PYI_APPLICATION_HOME_DIR": "/launcher",
        "LD_LIBRARY_PATH": "/launcher",
        "LD_LIBRARY_PATH_ORIG": "/opt/lib",
        "DYLD_LIBRARY_PATH": "/launcher",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(launch.sys, "frozen", True, raising=False)

    for test in (True, False):
        child = _plan("release", make_packaged(tmp_path / f"build {test}"), test=test).environment

        assert "/launcher" not in child.values()
        assert child["LD_LIBRARY_PATH"] == "/opt/lib"


def test_a_single_old_build_opens_on_the_normal_data_and_says_so(tmp_path: Path, user: Path) -> None:
    root = make_packaged(tmp_path / "fpdb", data_dir=False)

    plan = _plan("release", root, test=False)

    assert plan.command == (str(root / "fpdb"),)
    assert plan.folder == root
    assert plan.data_label == f"Your normal fpdb data: {user / '.fpdb'}"


@pytest.mark.parametrize("known", [False, None])
def test_an_old_build_is_refused_a_test_profile(tmp_path: Path, known: bool | None) -> None:
    root = make_packaged(tmp_path / "fpdb", data_dir=False)
    found = installs.inspect(root)
    assert found is not None
    found = replace(found, capabilities=installs.Capabilities(data_dir=known))

    with pytest.raises(launch.LaunchRefusedError, match="made after 3.11.1"):
        launch.plan("release", found, profiles.profile("release"))


def test_a_broken_copy_is_refused_with_its_repair(tmp_path: Path) -> None:
    with pytest.raises(launch.LaunchRefusedError, match="uv sync"):
        _plan("development", make_source(tmp_path / "source", environment=False))


def test_a_double_click_starts_one(tmp_path: Path, starter: launch.Starter) -> None:
    root = make_source(tmp_path / "source")
    instance = starter.start(_plan("development", root))

    with pytest.raises(launch.LaunchRefusedError, match="already running"):
        starter.start(_plan("development", root))

    assert starter.instances["development"] is instance
    _stop(instance)


def test_a_crash_is_told_and_frees_the_profile(tmp_path: Path, starter: launch.Starter) -> None:
    root = make_source(tmp_path / "source")
    (root / "fpdb_3_legacy" / "crash").touch()

    instance = starter.start(_plan("development", root))
    instance.process.wait(20)

    assert instance.state(starter.now()) == launch.FAILED
    assert instance.exit_code == 3
    assert "broken on purpose" in instance.plan.log.read_text(encoding="utf-8")
    assert instance.plan.profile is not None
    assert instance.plan.profile.holder() is None
    (root / "fpdb_3_legacy" / "crash").unlink()
    _stop(starter.start(_plan("development", root)))


def test_a_late_look_at_a_closed_copy_leaves_the_next_one_its_profile(tmp_path: Path, starter: launch.Starter) -> None:
    """Two launcher windows: the second starts in the profile before the first sees its own fpdb gone."""
    root = make_source(tmp_path / "source")
    ended = starter.start(_plan("development", root))
    _stop(ended)
    (ended.plan.data_dir / "stop").unlink()
    other = launch.Starter()
    running = other.start(_plan("development", root))

    assert ended.state(starter.now()) == launch.CLOSED

    assert running.plan.profile is not None
    assert running.plan.profile.holder() == running.process.pid
    _stop(running)


def test_a_relative_data_folder_is_the_one_shown(tmp_path: Path, starter: launch.Starter, monkeypatch) -> None:
    """The child runs from another folder, and would have looked for it there."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FPDB_DATA_DIR", "my data")

    instance = starter.start(_plan("development", make_source(tmp_path / "source"), test=False))

    assert instance.plan.data_dir == Path.cwd() / "my data"
    assert _written(instance.plan.data_dir)["env"]["FPDB_DATA_DIR"] == str(instance.plan.data_dir)
    _stop(instance)


def test_a_copy_that_brings_a_shared_database_is_refused(tmp_path: Path, monkeypatch) -> None:
    """The example beside the program wins over the one at the top, as in fpdb."""
    monkeypatch.setattr(installs, "_SYSTEM_SETTINGS", tmp_path / "none")
    root = make_source(tmp_path / "source")
    line = '<c><supported_databases><database db_server="{}" db_name="fpdb"/></supported_databases></c>'
    (root / "fpdb_3_legacy" / "HUD_config.xml.example").write_text(line.format("sqlite"), encoding="utf-8")
    (root / "HUD_config.xml.example").write_text(line.format("mysql"), encoding="utf-8")
    _plan("release", root)

    (root / "fpdb_3_legacy" / "HUD_config.xml.example").unlink()
    with pytest.raises(launch.LaunchRefusedError, match="mysql server"):
        _plan("release", root)


def test_a_program_that_does_not_start_leaves_nothing_behind(tmp_path: Path, starter: launch.Starter) -> None:
    plan = _plan("development", make_source(tmp_path / "source"))
    broken = replace(plan, command=(str(tmp_path / "gone"),))

    with pytest.raises(launch.LaunchRefusedError, match="could not be started"):
        starter.start(broken)

    assert not starter.instances
    assert plan.profile is not None
    assert plan.profile.holder() is None


def test_a_profile_still_in_use_after_the_launcher_restarts(tmp_path: Path, starter: launch.Starter) -> None:
    root = make_source(tmp_path / "source")
    instance = starter.start(_plan("development", root))

    with pytest.raises(launch.LaunchRefusedError, match="already used"):
        launch.Starter().start(_plan("development", root))

    _stop(instance)


# -- two copies -----------------------------------------------------------------------------------------------


def test_two_copies_write_apart_and_never_to_the_user(tmp_path: Path, user: Path, starter: launch.Starter) -> None:
    """The proof #1359 asks for: sentinels, independent writes, and the same build twice."""
    mine = _contents(user / ".fpdb")
    root = make_source(tmp_path / "source")

    started, failure = starter.start_pair(_plan("release", root), _plan("development", root))

    assert failure is None
    first, second = (_written(instance.plan.data_dir)["env"] for instance in started)
    for name in ("FPDB_DATA_DIR", "HOME", "TMPDIR"):
        assert first[name] != second[name]
    (started[0].plan.data_dir / "HUD_config.xml").write_text("<changed/>", encoding="utf-8")
    assert not (started[1].plan.data_dir / "HUD_config.xml").exists()
    assert _contents(user / ".fpdb") == mine
    assert not (user / "in-home.txt").exists()

    _stop(started[0])
    assert started[0].state(starter.now()) == launch.CLOSED
    assert started[1].process.poll() is None, "closing one leaves the other"
    _stop(started[1])


def test_both_are_checked_before_either_starts(tmp_path: Path, starter: launch.Starter) -> None:
    first = _plan("release", make_source(tmp_path / "one"))
    second = _plan("development", make_source(tmp_path / "two"))
    assert second.profile is not None
    second.profile.lock()

    with pytest.raises(launch.LaunchRefusedError, match="already used"):
        starter.start_pair(first, second)

    assert not starter.instances


def test_the_normal_data_is_never_compared(tmp_path: Path, starter: launch.Starter) -> None:
    root = make_source(tmp_path / "source")

    with pytest.raises(launch.LaunchRefusedError, match="never on your normal data"):
        starter.start_pair(_plan("release", root, test=False), _plan("development", root))

    assert not starter.instances


def test_a_profile_that_leads_outside_is_refused_before_the_start(tmp_path: Path) -> None:
    root = make_source(tmp_path / "source")
    own = _plan("release", root).profile
    assert own is not None
    (own.data / "HUD_config.xml").write_text(
        '<c><supported_databases><database db_server="mysql" db_name="fpdb"/></supported_databases></c>',
        encoding="utf-8",
    )

    with pytest.raises(launch.LaunchRefusedError, match="mysql server"):
        _plan("release", root)


def test_changed_profile_is_rechecked_before_either_copy_starts(tmp_path: Path, starter: launch.Starter) -> None:
    root = make_source(tmp_path / "source")
    first, second = _plan("release", root), _plan("development", root)
    assert second.profile is not None
    config = second.profile.data / "HUD_config.xml"
    config.write_text(
        '<c><supported_databases><database db_server="mysql" db_name="fpdb"/></supported_databases></c>',
        encoding="utf-8",
    )
    with pytest.raises(launch.LaunchRefusedError, match="mysql server"):
        starter.start_pair(first, second)
    assert not starter.instances
    with pytest.raises(launch.LaunchRefusedError, match="mysql server"):
        starter.start(second)
    assert second.profile.holder() is None
    assert not starter.instances
    config.unlink()
    _stop(starter.start(second))


def test_when_the_second_fails_the_first_stays_and_can_be_joined(tmp_path: Path, starter: launch.Starter) -> None:
    first = _plan("release", make_source(tmp_path / "one"))
    second = _plan("development", make_source(tmp_path / "two"))

    started, failure = starter.start_pair(first, replace(second, command=(str(tmp_path / "gone"),)))

    assert [instance.plan.slot for instance in started] == ["release"]
    assert failure is not None
    assert starter.running("release")
    _stop(starter.start(second))
    _stop(started[0])


def test_two_copies_are_not_opened_one_by_one_on_the_same_data(tmp_path: Path, starter: launch.Starter) -> None:
    root = make_source(tmp_path / "source")
    instance = starter.start(_plan("release", root, test=False))

    with pytest.raises(launch.LaunchRefusedError, match="running on the same settings"):
        starter.start(_plan("development", root, test=False))

    _stop(instance)


# -- the launcher's settings ----------------------------------------------------------------------------------


def test_settings_come_back(tmp_path: Path) -> None:
    saved = settings.Settings(folders={"release": str(tmp_path / "café")}, check_on_start=False)

    settings.save(saved)

    assert settings.load() == saved
    assert settings.settings_file().is_relative_to(tmp_path / "launcher")


@pytest.mark.parametrize(
    "text",
    ["", "[]", "{broken", '{"folders": {"release": 4}, "check_on_start": "maybe", "test_profiles": ["x"], "new": 1}'],
)
def test_damaged_settings_are_a_first_start(text: str) -> None:
    settings.settings_file().parent.mkdir(parents=True)
    settings.settings_file().write_text(text, encoding="utf-8")

    assert settings.load() == settings.Settings()
