"""That the report can be pasted in public (#1364)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fpdb_3_legacy.tiramisu import installs, launch, profiles, report
from fpdb_3_legacy.version_info import BuildIdentity
from tests.helpers.tiramisu_copies import make_packaged, make_source

SECRETS = (
    "alice",
    "hunter2",
    "db.example.test",
    "ghp_0123456789",
    "VillainScreenName",
    "C:\\Users",
    "/home/",
    "postgresql://",
)
NOISE = (
    "Traceback (most recent call last):\n"
    '  File "C:\\Users\\alice\\fpdb\\Database.py", line 3, in connect\n'
    "ValueError: postgresql://alice:hunter2@db.example.test/fpdb token ghp_0123456789\n"
    "PokerStars Hand #123: VillainScreenName: calls\n"
    "/home/alice/.fpdb/HUD_config.xml\n"
)


class _Ended:
    def __init__(self, code: int) -> None:
        self.code = code

    def poll(self) -> int:
        return self.code


@pytest.fixture(autouse=True)
def user(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "home" / "alice"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(profiles.HOME_ENV, str(home / "launcher"))
    monkeypatch.setenv("PGPASSWORD", "hunter2")
    return home


def _starter_with(plan: launch.Plan, code: int, printed: str = "") -> launch.Starter:
    made = launch.Starter(clock=lambda: 50.0)
    made.instances[plan.slot] = launch.Instance(plan, _Ended(code), 10.0)  # type: ignore[arg-type]
    plan.log.parent.mkdir(parents=True, exist_ok=True)
    plan.log.write_text(printed, encoding="utf-8")
    return made


def test_a_failed_start_is_told_without_its_secrets(user: Path) -> None:
    found = installs.inspect(make_source(user / "alice's fpdb"))
    assert found is not None
    plan = launch.plan("development", found, profiles.profile("development"))

    text = report.build({"release": None, "development": found}, _starter_with(plan, 1, NOISE))

    assert "last start: failed, exit code 1" in text
    assert "Python error: ValueError" in text
    assert "profile isolated: yes" in text
    assert "version: 3.11.1" in text
    assert "channel: source" in text
    assert "[release]\nnot chosen" in text
    assert not [secret for secret in (*SECRETS, str(user)) if secret in text]


def test_a_profile_on_a_server_names_neither_server_nor_user(user: Path) -> None:
    found = installs.inspect(make_packaged(user / "build"))
    assert found is not None
    own = profiles.profile("release")
    plan = launch.plan("release", found, own)
    (own.data / "HUD_config.xml").write_text(
        '<c><supported_databases><database db_server="postgresql" db_ip="db.example.test" db_user="alice" '
        'db_pass="hunter2" db_name="fpdb"/></supported_databases></c>',
        encoding="utf-8",
    )

    text = report.build({"release": found}, _starter_with(plan, 0))

    assert "profile isolated: no" in text
    assert not [secret for secret in SECRETS if secret in text]


def test_what_a_folder_claims_to_be_must_look_like_it(user: Path) -> None:
    """A version is read from a file, and a file can hold anything."""
    identity = BuildIdentity(version="/home/alice hunter2", channel="alice", commit="not-a-commit")
    found = installs.Installation(user, installs.SOURCE, user, identity=identity)

    text = report.build({"development": found}, launch.Starter())

    assert "version: unknown" in text
    assert "channel: unknown" in text
    assert "commit: unknown" in text
    assert not [secret for secret in SECRETS if secret in text]


def test_a_missing_folder_is_reported_without_its_path(user: Path) -> None:
    text = report.build({"release": installs.missing(user / "gone")}, launch.Starter())

    assert "problem: The folder is not there any more." in text
    assert str(user) not in text
    assert "alice" not in text


@pytest.mark.parametrize(
    ("printed", "name"),
    [
        (NOISE, "ValueError"),
        ("ModuleNotFoundError: No module named 'alice'\n", "ModuleNotFoundError"),
        ("AliceError: hunter2\n", ""),
        ("print: hello\n", ""),
        ("", ""),
    ],
)
def test_only_pythons_own_errors_are_named(tmp_path: Path, printed: str, name: str) -> None:
    log = tmp_path / "fpdb.log"
    log.write_text(printed, encoding="utf-8")

    assert report.error_name(log) == name


def test_a_log_that_is_not_there(tmp_path: Path) -> None:
    assert report.error_name(tmp_path / "none.log") == ""


def test_the_report_changes_nothing(user: Path) -> None:
    found = installs.inspect(make_source(user / "source"))
    before = sorted(str(path) for path in user.rglob("*"))

    first, second = (report.build({"development": found}, launch.Starter()) for _ in range(2))

    assert first == second
    assert sorted(str(path) for path in user.rglob("*")) == before
    assert json.dumps(first)  # plain text, whatever the platform said about itself
