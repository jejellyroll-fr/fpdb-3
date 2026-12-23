"""That a test profile holds everything a copy writes, and is refused when it would not (#1359)."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from fpdb_3_legacy.tiramisu import installs, launch, profiles

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")


@pytest.fixture
def own(tmp_path: Path) -> profiles.Profile:
    made = profiles.profile("release", tmp_path / "launcher")
    made.create()
    return made


def _settings(own: profiles.Profile, database: str = 'db_server="sqlite" db_name="fpdb.db3"', extra: str = "") -> None:
    text = (
        "<FreePokerToolsConfig><supported_databases>"
        f"<database {database}/></supported_databases>{extra}</FreePokerToolsConfig>"
    )
    (own.data / profiles.CONFIG_NAME).write_text(text, encoding="utf-8")


# -- isolation ------------------------------------------------------------------------------------------------


def test_a_new_profile_is_empty_and_stays_inside(own: profiles.Profile) -> None:
    assert not list(own.data.iterdir())
    assert not profiles.escapes(own)


def test_the_child_gets_the_profile_and_none_of_the_users_overrides(own: profiles.Profile) -> None:
    user = {
        "PATH": "/bin",
        "HOME": "/home/alice",
        "FPDB_DATA_DIR": "/home/alice/fpdb",
        "FPDB_REPLAY_SKIN": "/home/alice/skin",
        "PGPASSWORD": "secret",  # nosec B105 - the name is the point, the value is made up
        "PYTHONPATH": "/home/alice/src",
        "XDG_CONFIG_HOME": "/home/alice/.config",
    }
    before = dict(user)

    child = own.environment(user)

    assert user == before
    assert child["PATH"] == "/bin"
    assert child["FPDB_DATA_DIR"] == str(own.data)
    assert child["HOME"] == str(own.home)
    assert child["TMPDIR"] == str(own.temp)
    assert not [value for value in child.values() if "alice" in value or value == "secret"]


def test_a_database_by_path_is_refused(own: profiles.Profile, tmp_path: Path) -> None:
    _settings(own, f'db_server="sqlite" db_name="fpdb.db3" db_path="{tmp_path / "real"}"')

    reasons = profiles.escapes(own)

    assert len(reasons) == 1
    assert "outside its folder: database" in reasons[0]


@pytest.mark.parametrize(
    ("database", "extra", "named"),
    [
        ('db_name="fpdb.db3" db_path="database"', "", "database"),
        ('db_name="fpdb.db3" db_path="~/database"', "", "database"),
        ('db_name="fpdb.db3"', '<general backup_dir="backups"/>', "backups"),
    ],
)
def test_a_relative_path_is_refused(own: profiles.Profile, database: str, extra: str, named: str) -> None:
    """fpdb opens it from the program's folder: two profiles of one copy would meet there."""
    _settings(own, f'db_server="sqlite" {database}', extra)

    reasons = profiles.escapes(own)
    targets = profiles.effective_targets(own.data, own.home)

    assert len(reasons) == 1
    assert f"does not say where it starts: {named}." in reasons[0]
    assert named in profiles.shared(targets, profiles.Targets())


def test_the_local_copy_uses_the_effective_database_folder(own: profiles.Profile) -> None:
    folder = own.data / "elsewhere"
    _settings(own, f'db_server="sqlite" db_name="a.db3" db_path="{folder}" local_first="True" local_path="b.db3"')

    assert profiles.effective_targets(own.data, own.home).paths["local copy"] == own.data / "database" / "b.db3"
    assert not profiles.escapes(own)


@pytest.mark.parametrize("settings", [None, "<c><general/></c>"], ids=["none yet", "without a database"])
def test_the_settings_a_copy_brings_are_checked(own: profiles.Profile, tmp_path: Path, settings: str | None) -> None:
    """fpdb fills what a profile does not have from its example, which a source copy may have changed."""
    example = tmp_path / "HUD_config.xml.example"
    line = '<c><supported_databases><database db_name="fpdb.db3" {}/></supported_databases></c>'
    if settings is not None:
        (own.data / "HUD_config.xml").write_text(settings, encoding="utf-8")

    example.write_text(line.format(""), encoding="utf-8")
    assert not profiles.escapes(own, example)

    for changed, said in ((f'db_path="{tmp_path}"', "leads outside"), ('db_server="mysql"', "mysql server")):
        example.write_text(line.format(changed), encoding="utf-8")
        (reason,) = profiles.escapes(own, example)
        assert said in reason
        assert ("correct HUD_config.xml.example" in reason) is (settings is None)


@pytest.mark.parametrize("server", ["postgresql", "mysql"])
def test_a_shared_server_is_refused_without_its_password(own: profiles.Profile, server: str) -> None:
    _settings(own, f'db_server="{server}" db_name="fpdb" db_ip="db.example.test" db_user="alice" db_pass="hunter2"')

    reasons = profiles.escapes(own)

    assert server in reasons[0]
    assert "hunter2" not in repr(profiles.effective_targets(own.data, own.home)) + reasons[0]


def test_the_default_database_is_the_one_looked_at(own: profiles.Profile) -> None:
    """As ``Configuration`` picks it: the line marked default, wherever it is."""
    second = '/><database db_server="postgresql" db_name="other" default="True"'
    _settings(own, f'db_server="sqlite" db_name="fpdb.db3"{second}')

    assert profiles.effective_targets(own.data, own.home).server == "postgresql://localhost:default/other"


@posix_only
def test_a_database_symlink_cannot_alias_another_profile(own: profiles.Profile, tmp_path: Path) -> None:
    other = profiles.profile("development", tmp_path / "launcher")
    other.create()
    alias = own.data / "database-alias"
    alias.symlink_to(other.data, target_is_directory=True)
    _settings(own, f'db_server="sqlite" db_name="fpdb.db3" db_path="{alias}"')

    assert "outside its folder: database" in profiles.escapes(own)[0]


@pytest.mark.parametrize(
    ("extra", "label"),
    [
        ('<import ResultsDirectory="/srv/results"/>', "results"),
        ('<import hhBulkPath="/srv/bulk"/>', "bulk import"),
        ('<general backup_dir="/srv/backups"/>', "backups"),
    ],
)
def test_other_folders_written_to(own: profiles.Profile, extra: str, label: str) -> None:
    _settings(own, extra=extra)

    assert label in profiles.escapes(own)[0]


def test_a_path_from_the_home_folder_is_the_profiles_home(own: profiles.Profile) -> None:
    _settings(own, extra='<import ResultsDirectory="~/.fpdb/Results/"/>')

    assert not profiles.escapes(own)


@posix_only
def test_an_alias_to_the_users_data_is_seen_through(own: profiles.Profile, tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", own.data / "database")

    assert "database" in profiles.escapes(own)[0]


@pytest.mark.parametrize(
    "text", ["<broken", '<!DOCTYPE x [<!ENTITY a "b">]><FreePokerToolsConfig>&a;</FreePokerToolsConfig>']
)
def test_settings_that_cannot_be_read_promise_nothing(own: profiles.Profile, text: str) -> None:
    (own.data / profiles.CONFIG_NAME).write_text(text, encoding="utf-8")

    assert "cannot be read" in profiles.escapes(own)[0]


def test_two_profiles_are_apart_and_one_is_not_apart_from_itself(tmp_path: Path) -> None:
    first, second = (profiles.profile(name, tmp_path) for name in ("release", "development"))
    one, other = (profiles.effective_targets(each.data, each.home) for each in (first, second))

    assert not profiles.shared(one, other)
    assert profiles.shared(one, one) == ["settings", "logs", "database"]


def test_real_children_resolve_and_write_distinct_fpdb_paths(tmp_path: Path, monkeypatch) -> None:  # noqa: C901, PLR0915
    """Use fpdb's Configuration in two child processes, both from the same source build."""
    user_home = tmp_path / "user-home"
    user_data = user_home / ".fpdb"
    user_data.mkdir(parents=True)
    (user_data / "user-sentinel").write_text("leave alone", encoding="utf-8")
    before = {path.relative_to(user_home): path.read_bytes() for path in user_home.rglob("*") if path.is_file()}
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("FPDB_DATA_DIR", str(user_data))

    source = Path(__file__).resolve().parents[2]
    installation = installs.inspect(source, sys.executable)
    assert installation is not None
    profiles_to_check = [profiles.profile(slot, tmp_path / "launcher") for slot in ("release", "development")]
    plans = [launch.plan(own.name, installation, own) for own in profiles_to_check]
    assert [plan.environment["FPDB_DATA_DIR"] for plan in plans] == [str(own.data) for own in profiles_to_check]
    child_script = r"""
import json, os, sys, tempfile, time
from pathlib import Path
from fpdb_3_legacy.startup_paths import apply_data_dir, parse_startup_paths

config_file, data_dir = parse_startup_paths(sys.argv[1:])
apply_data_dir(data_dir)
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database

config = Config(file=config_file)
profile_root = Path(os.environ["FPDB_DATA_DIR"]).parent
config.dir_database = str(profile_root / "data" / "explicit-database")
config.get_backup_dir = lambda: str(profile_root / "data" / "backups")
config.imp.hhBulkPath = str(profile_root / "data" / "bulk")
config.save()
database = Database(config)
database.connection.execute("CREATE TABLE IF NOT EXISTS profile_probe (value TEXT NOT NULL)")
database.connection.execute("INSERT INTO profile_probe (value) VALUES (?)", (profile_root.name,))
database.connection.commit()
paths = {
    "config": Path(config.file).parent,
    "data": Path(config.config_path),
    "database": Path(database.db_path),
    "logs": Path(config.dir_log),
    "home": Path(config.appdata_path),
    "temp": Path(tempfile.gettempdir()),
    "results": Path(config.get_import_parameters()["ResultsDirectory"]).expanduser(),
    "bulk": Path(config.imp.hhBulkPath).expanduser(),
    "backups": Path(config.get_backup_dir()).expanduser(),
    "auto-import": Path(config.appdata_path),
    "live-hud": Path(config.appdata_path),
}
profile_root = Path(os.environ["FPDB_DATA_DIR"]).parent
resolved = {name: str(path.resolve()) for name, path in paths.items()}
if any(Path(path) != profile_root and profile_root not in Path(path).parents for path in resolved.values()):
    raise RuntimeError(f"fpdb resolved a writable path outside its profile: {resolved}")
for name, path in paths.items():
    if name != "database":
        path.mkdir(parents=True, exist_ok=True)
        (path / f"child-write-{name}").write_text(name, encoding="utf-8")
cursor = database.connection.execute("SELECT value FROM profile_probe")
if cursor.fetchone()[0] != profile_root.name:
    raise RuntimeError("fpdb's selected SQLite database did not keep this child's write")
probe = Path(os.environ["FPDB_DATA_DIR"]) / "child-paths.json"
temporary_probe = probe.with_name(f"{probe.name}.{os.getpid()}.tmp")
temporary_probe.write_text(
    json.dumps(
        {
            "paths": resolved,
            "auto_import_active": "fpdb_3_legacy.GuiAutoImport" in sys.modules,
            "live_hud_active": "fpdb_3_legacy.HUD_main" in sys.modules,
        }
    ),
    encoding="utf-8",
)
os.replace(temporary_probe, probe)
while not (probe.parent / "stop-child").exists():
    time.sleep(0.02)
"""
    children = [
        launch.Starter(),
        launch.Starter(),
    ]
    started = []
    try:
        for starter, plan in zip(children, plans, strict=True):
            child_plan = launch.Plan(
                plan.slot,
                plan.installation,
                plan.profile,
                (str(installation.interpreter), "-c", child_script),
                plan.folder,
                plan.environment,
                tmp_path / f"{plan.slot}.log",
            )
            child_plan = launch.Plan(
                child_plan.slot,
                child_plan.installation,
                child_plan.profile,
                (
                    *child_plan.command,
                    "--configFile",
                    str(child_plan.profile.data / profiles.CONFIG_NAME),
                    "--data-dir",
                    str(child_plan.profile.data),
                ),
                child_plan.folder,
                child_plan.environment,
                child_plan.log,
            )
            started.append(starter.start(child_plan))

        reports = []
        for instance in started:
            profile = instance.plan.profile
            assert profile is not None
            probe = profile.data / "child-paths.json"
            deadline = time.monotonic() + 15
            while not probe.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert probe.is_file(), instance.plan.log.read_text(encoding="utf-8")
            reports.append(json.loads(probe.read_text(encoding="utf-8")))
        first, second = reports
        assert first["paths"].keys() == second["paths"].keys()
        assert not first["auto_import_active"] and not second["auto_import_active"]
        assert not first["live_hud_active"] and not second["live_hud_active"]
        for name in first["paths"]:
            assert first["paths"][name] != second["paths"][name], name
        assert all(
            Path(path).is_relative_to(profiles_to_check[index].root)
            for index, report in enumerate(reports)
            for path in report["paths"].values()
        )
        assert all(
            (Path(path) / f"child-write-{name}").is_file()
            for name, path in first["paths"].items()
            if name not in {"database", "auto-import", "live-hud"}
        )
        assert all(
            (Path(path) / f"child-write-{name}").is_file()
            for name, path in second["paths"].items()
            if name not in {"database", "auto-import", "live-hud"}
        )
        for instance, report in zip(started, reports, strict=True):
            database_path = Path(report["paths"]["database"])
            connection = sqlite3.connect(database_path)
            try:
                assert connection.execute("SELECT value FROM profile_probe").fetchall()
            finally:
                connection.close()
        first_instance = started[0]
        first_profile = first_instance.plan.profile
        assert first_profile is not None
        (first_profile.data / "stop-child").touch()
        first_instance.process.wait(15)
        (first_profile.data / "stop-child").unlink(missing_ok=True)
        (first_profile.data / "child-paths.json").unlink(missing_ok=True)
        restarted = children[0].start(first_instance.plan)
        restarted_probe = first_profile.data / "child-paths.json"
        deadline = time.monotonic() + 15
        while not restarted_probe.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert restarted_probe.is_file(), restarted.plan.log.read_text(encoding="utf-8")
        assert started[1].process.poll() is None, "the other profile keeps running during a restart"
        started[0] = restarted
    finally:
        for instance in started:
            assert instance.plan.profile is not None
            (instance.plan.profile.data / "stop-child").touch()
        for instance in started:
            try:
                instance.process.wait(15)
            except subprocess.TimeoutExpired:
                instance.process.terminate()
                try:
                    instance.process.wait(5)
                except subprocess.TimeoutExpired:
                    instance.process.kill()
                    instance.process.wait()

    after = {path.relative_to(user_home): path.read_bytes() for path in user_home.rglob("*") if path.is_file()}
    assert after == before


def test_one_server_under_two_names() -> None:
    one = profiles.Targets(server="postgresql://localhost:default/fpdb")

    assert profiles.shared(one, one) == ["database server"]


def test_the_same_server_by_address(tmp_path: Path) -> None:
    servers = []
    for name, address in (("release", "127.0.0.1"), ("development", "LOCALHOST")):
        own = profiles.profile(name, tmp_path)
        own.create()
        _settings(own, f'db_server="postgresql" db_name="fpdb" db_ip="{address}"')
        servers.append(profiles.effective_targets(own.data, own.home))

    first, second = servers
    assert profiles.shared(first, second) == ["database server"]


# -- the folder -----------------------------------------------------------------------------------------------


def test_a_folder_that_is_not_a_profile_is_neither_adopted_nor_deleted(tmp_path: Path) -> None:
    own = profiles.profile("release", tmp_path)
    own.root.mkdir(parents=True)
    (own.root / "novel.txt").write_text("chapter one", encoding="utf-8")

    for action in (own.create, own.reset):
        with pytest.raises(profiles.ProfileError):
            action()
    assert (own.root / "novel.txt").exists()


def test_reset_empties_the_profile(own: profiles.Profile) -> None:
    _settings(own, 'db_server="postgresql" db_name="fpdb"')

    own.reset()
    own.create()

    assert not profiles.escapes(own)


def test_a_profile_name_is_not_a_path(tmp_path: Path) -> None:
    for name in ("", "..", "a/b", "a\\b"):
        with pytest.raises(ValueError, match="profile name"):
            profiles.profile(name, tmp_path)


def test_a_profile_inside_the_users_data_is_noticed(tmp_path: Path) -> None:
    assert profiles.meets_user_data(profiles.profile("release", tmp_path / ".fpdb"), [tmp_path / ".fpdb"])
    assert not profiles.meets_user_data(profiles.profile("release", tmp_path / "other"), [tmp_path / ".fpdb"])


# -- one at a time --------------------------------------------------------------------------------------------


def test_a_profile_is_used_by_one_process(own: profiles.Profile) -> None:
    claim = own.lock()

    assert own.holder() == os.getpid()
    with pytest.raises(profiles.ProfileError, match="already used"):
        own.lock()
    with pytest.raises(profiles.ProfileError, match="in use"):
        own.reset()
    own.unlock(claim)
    own.lock()


@pytest.mark.parametrize(
    "note",
    ['{"pid": 999999999, "started": 1.0}', "not json", "{}", json.dumps({"pid": os.getpid(), "started": 1.0})],
    ids=["gone", "damaged", "empty", "number-used-again"],
)
def test_a_note_left_behind_does_not_block(own: profiles.Profile, note: str) -> None:
    """A crash leaves one; so does a system that has given the same number to another process."""
    (own.root / "in-use.json").write_text(note, encoding="utf-8")

    assert own.holder() is None
    own.lock()
    assert own.holder() == os.getpid()


def test_a_late_unlock_leaves_the_next_holder(own: profiles.Profile) -> None:
    """Our fpdb ended, and another launcher took the profile before we looked."""
    ended = own.lock()
    own.hand_over(999999999, ended)
    taken = own.lock()

    own.unlock(ended)

    assert own.holder() == os.getpid()
    own.unlock(taken)
    assert own.holder() is None


def test_two_launchers_do_not_both_take_a_profile(own: profiles.Profile, monkeypatch) -> None:
    """The second waits while the first is still writing who it is, then finds the profile taken."""
    writing, refused = threading.Event(), []
    real = profiles._process_note

    def slowly(pid: int) -> dict:
        writing.set()
        assert not second_done.wait(0.3), "the second launcher did not wait"
        return real(pid)

    second_done = threading.Event()

    def second() -> None:
        writing.wait(5)
        try:
            own.lock()
        except profiles.ProfileError as exc:
            refused.append(str(exc))
        second_done.set()

    monkeypatch.setattr(profiles, "_process_note", slowly)
    other = threading.Thread(target=second)
    other.start()
    own.lock()
    other.join(5)

    assert len(refused) == 1 and "already used" in refused[0]
    assert own.holder() == os.getpid()
    assert [path.name for path in own.root.glob("in-use*")] == ["in-use.json"]


# -- where things are -----------------------------------------------------------------------------------------


def test_the_launchers_folder_is_its_own(tmp_path: Path) -> None:
    user = {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "LOCALAPPDATA": str(tmp_path / "Local")}

    home = profiles.launcher_home(user)

    assert home.is_relative_to(tmp_path)
    assert ".fpdb" not in home.parts
    assert profiles.launcher_home({profiles.HOME_ENV: str(tmp_path / "x")}) == tmp_path / "x"


@posix_only
def test_the_normal_data_follows_what_the_build_understands(tmp_path: Path) -> None:
    user = {"HOME": str(tmp_path), "FPDB_DATA_DIR": str(tmp_path / "elsewhere")}

    assert profiles.normal_data_dir(True, user) == tmp_path / "elsewhere"
    assert profiles.normal_data_dir(False, user) == tmp_path / ".fpdb", "3.11.1 does not read the variable"
