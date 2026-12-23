"""What the launcher reads in a folder, and that it never runs what it finds (#1358)."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404 - fixed argv, a repository made by the test
import sys
from pathlib import Path
from threading import Event

import pytest

from fpdb_3_legacy.tiramisu import installs
from tests.helpers.tiramisu_copies import make_environment, make_package, make_packaged, make_source

FIXTURE_AUTHOR = ("-c", "user.name=alice", "-c", "user.email=alice@example.test", "-c", "commit.gpgsign=false")
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="symbolic links and permissions of a POSIX system")


def _git(root: Path, *args: str) -> str:
    command = ["git", *FIXTURE_AUTHOR, *args]
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    done = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True)  # nosec B603
    return done.stdout.strip()


def _states(found: installs.Installation, state: str) -> str:
    return "\n".join(check.message for check in found.checks if check.state == state)


# -- packaged builds ------------------------------------------------------------------------------------------


def test_a_packaged_release_names_itself(tmp_path: Path) -> None:
    root = make_packaged(tmp_path / "fpdb", describe="v3.12.0")

    found = installs.inspect(root)

    assert found is not None
    assert (found.kind, found.label) == (installs.PACKAGED, "3.12.0")
    assert found.launchable
    assert found.capabilities == installs.Capabilities(data_dir=True, replay_skin=True)


def test_a_path_check_runs_nothing(tmp_path: Path) -> None:
    root = make_packaged(tmp_path / "fpdb", describe="v3.12.0")
    trap = tmp_path / "source"
    make_source(trap)
    (trap / "fpdb_3_legacy" / "__init__.py").write_text(
        f'open({str(tmp_path / "imported")!r}, "w")\n__version__ = "1"\n', encoding="utf-8"
    )

    installs.inspect(root)
    installs.inspect(trap)
    installs.discover([tmp_path])

    assert not (root / "it-was-run").exists()
    assert not (tmp_path / "imported").exists()


def test_the_release_before_data_folders(tmp_path: Path) -> None:
    """3.11.1: its files are there to read, and they say it has neither option."""
    found = installs.inspect(make_packaged(tmp_path / "fpdb", data_dir=False, skin=False))

    assert found is not None
    assert found.capabilities == installs.Capabilities(data_dir=False, replay_skin=False)
    assert found.label == "3.11.1 PACKAGED", "the package's version, not called a release it cannot prove"
    assert found.launchable


def test_a_build_without_its_source_is_unknown_not_refused(tmp_path: Path) -> None:
    root = make_packaged(tmp_path / "fpdb-3.12.0")
    shutil.rmtree(root / "_internal" / "fpdb_3_legacy")
    (root / "_internal" / "gfx").mkdir()

    found = installs.inspect(root)

    assert found is not None
    assert found.capabilities == installs.Capabilities(None, None)
    assert found.identity.version == installs.UNKNOWN, "the folder's name is not evidence of a version"
    assert "does not say" in _states(found, installs.UNSURE)


def test_a_program_with_the_right_name_is_not_enough(tmp_path: Path) -> None:
    (tmp_path / "fpdb").write_text("something else", encoding="utf-8")
    (tmp_path / "fpdb.exe").write_text("something else", encoding="utf-8")

    assert installs.inspect(tmp_path) is None


def test_a_build_for_another_system(tmp_path: Path) -> None:
    foreign = "fpdb" if sys.platform == "win32" else "fpdb.exe"

    found = installs.inspect(make_packaged(tmp_path / "fpdb", name=foreign))

    assert found is not None
    assert not found.launchable
    assert "another operating system" in _states(found, installs.PROBLEM)


@posix_only
def test_a_program_unpacked_without_its_permissions(tmp_path: Path) -> None:
    root = make_packaged(tmp_path / "fpdb")
    (root / "fpdb").chmod(0o644)

    found = installs.inspect(root)

    assert found is not None
    assert not found.launchable
    assert found.problems[0].repair


@posix_only
def test_a_macos_application(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(installs.sys, "platform", "darwin")
    app = tmp_path / "fpdb.app"
    make_package(app / "Contents" / "Resources", describe="v3.12.0-4-g574e7de")
    program = app / "Contents" / "MacOS" / "fpdb"
    program.parent.mkdir()
    program.write_text("", encoding="utf-8")
    program.chmod(0o755)

    for chosen in (app, program, tmp_path):
        found = installs.inspect(chosen)
        assert found is not None
        assert (found.root, found.label) == (app, "3.12.0 DEV (574e7de)")
        assert found.launchable


# -- source copies --------------------------------------------------------------------------------------------


def test_a_source_zip_declares_a_version_and_no_commit(tmp_path: Path) -> None:
    found = installs.inspect(make_source(tmp_path / "fpdb-3-development"))

    assert found is not None
    assert found.label == "3.11.1 SOURCE, commit unknown"
    assert not found.revision
    assert "exact revision is not" in _states(found, installs.UNSURE)
    assert found.launchable


@needs_git
def test_a_git_checkout_knows_its_revision(tmp_path: Path) -> None:
    root = make_source(tmp_path / "checkout", environment=False)
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "start")
    _git(root, "tag", "v3.11.1")
    _git(root, "commit", "-q", "--allow-empty", "-m", "more")
    head = _git(root, "rev-parse", "HEAD")

    found = installs.inspect(root)

    assert found is not None
    assert found.revision == head
    assert found.label == f"3.11.1 DEV ({head[:7]})"


@needs_git
def test_a_zip_unpacked_inside_another_repository_is_not_a_checkout(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "not fpdb")

    found = installs.inspect(make_source(tmp_path / "fpdb-3-development"))

    assert found is not None
    assert not found.git_checkout


@needs_git
@posix_only
def test_a_repository_cannot_make_the_check_run_its_own_program(tmp_path: Path) -> None:
    """``core.fsmonitor`` names a program git starts: a downloaded ``.git`` may carry one."""
    root = make_source(tmp_path / "checkout", environment=False)
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "start")
    trap = tmp_path / "trap.sh"
    trap.write_text(f"#!/bin/sh\ntouch {tmp_path / 'it-ran'}\n", encoding="utf-8")
    trap.chmod(0o755)
    _git(root, "config", "core.fsmonitor", str(trap))

    assert installs.inspect(root) is not None

    assert not (tmp_path / "it-ran").exists()


def test_no_environment(tmp_path: Path) -> None:
    found = installs.inspect(make_source(tmp_path / "source", environment=False))

    assert found is not None
    assert not found.launchable
    assert "uv sync" in found.problems[0].repair


@posix_only
def test_an_environment_whose_python_is_gone(tmp_path: Path) -> None:
    root = make_source(tmp_path / "source", environment=False)
    (root / ".venv" / "bin").mkdir(parents=True)
    os.symlink(tmp_path / "gone" / "python3", root / ".venv" / "bin" / "python")

    found = installs.inspect(root)

    assert found is not None
    assert "Python that is gone" in _states(found, installs.PROBLEM)


@pytest.mark.parametrize(
    ("options", "expected"),
    [({"packages": False}, "PySide6 is missing"), ({"version": "3.10.2"}, "Its Python is 3.10.2")],
)
def test_an_environment_that_cannot_run_fpdb(tmp_path: Path, options: dict, expected: str) -> None:
    root = make_source(tmp_path / "source", environment=False)
    make_environment(root / ".venv", **options)

    found = installs.inspect(root)

    assert found is not None
    assert expected in _states(found, installs.PROBLEM)


def test_a_python_chosen_by_hand(tmp_path: Path) -> None:
    root = make_source(tmp_path / "source", environment=False)
    python = make_environment(tmp_path / "elsewhere")

    found = installs.inspect(root, python)

    assert found is not None
    assert found.launchable
    assert found.interpreter == python


# -- any folder -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["with spaces in it", "café-テスト", "100% #1 & co"])
def test_names_that_break_shells(tmp_path: Path, name: str) -> None:
    found = installs.inspect(make_source(tmp_path / name))

    assert found is not None
    assert found.root == tmp_path / name
    assert found.launchable


def test_the_folder_around_the_real_one_is_accepted(tmp_path: Path) -> None:
    make_source(tmp_path / "fpdb-3-development" / "fpdb-3-development")

    found = installs.inspect(tmp_path / "fpdb-3-development")

    assert found is not None
    assert found.root == tmp_path / "fpdb-3-development" / "fpdb-3-development"


def test_discovery_observes_cancellation_between_children(tmp_path: Path, monkeypatch) -> None:
    inventory = tmp_path / "many-copies"
    inventory.mkdir()
    for number in range(10):
        (inventory / f"copy-{number}").mkdir()
    cancelled = Event()
    inspected: list[Path] = []

    def inspect(path, _interpreter=None):
        inspected.append(Path(path))
        cancelled.set()
        return installs.Installation(Path(path), installs.SOURCE, Path(path) / "fpdb.pyw")

    monkeypatch.setattr(installs, "inspect", inspect)

    found = installs.discover([inventory], cancelled=cancelled.is_set)

    assert len(inspected) == len(found) == 1


@pytest.mark.parametrize("chosen", ["", "fpdb_3_legacy/fpdb.pyw", "pyproject.toml"])
def test_a_file_of_the_copy_stands_for_it(tmp_path: Path, chosen: str) -> None:
    root = make_source(tmp_path / "source")

    found = installs.inspect(root / chosen)

    assert found is not None
    assert found.root == root


def test_several_copies_are_found_once_each(tmp_path: Path) -> None:
    source, build = make_source(tmp_path / "source"), make_packaged(tmp_path / "build")
    (tmp_path / "holiday pictures").mkdir()

    found = installs.discover([tmp_path, source])

    assert sorted(copy.root for copy in found) == sorted([source, build])


def test_a_machine_with_nothing(tmp_path: Path) -> None:
    assert not installs.discover([tmp_path, tmp_path / "nowhere"])
    assert installs.inspect(tmp_path / "nowhere") is None


def test_a_moved_copy_is_offered_again(tmp_path: Path) -> None:
    make_source(tmp_path / "other")
    moved = make_source(tmp_path / "zz-mine")
    make_packaged(tmp_path / "build")

    found = installs.relink(tmp_path / "old" / "zz-mine", installs.SOURCE, [tmp_path])

    assert [copy.root for copy in found] == [moved, tmp_path / "other"]
    assert not installs.missing(tmp_path / "old").launchable


def test_unreadable_source_is_unknown(tmp_path: Path) -> None:
    broken = tmp_path / "module.py"
    broken.write_text("VERSION = open('x').read()\nOTHER = (", encoding="utf-8")
    assert installs.module_constant(broken, "VERSION") is None
    broken.write_text("VERSION = open('x').read()\nOTHER: str = 'kept'\n", encoding="utf-8")
    assert installs.module_constant(broken, "VERSION") is None
    assert installs.module_constant(broken, "OTHER") == "kept"
    assert installs.module_constant(tmp_path / "absent.py", "VERSION") is None
