"""check_dir: the helper that makes sure fpdb's own folders exist.

Logging calls it for the log folder at startup. Its creating branch used to be
covered only when the first test of a CI run happened to start on a fresh home
directory: whichever earlier step touched fpdb first decided whether those
lines counted. Each case is driven here instead, in the test's own directory.
"""

from __future__ import annotations

from pathlib import Path

from fpdb_3_legacy.Configuration import check_dir


def test_an_existing_folder_is_returned_as_is(tmp_path: Path) -> None:
    assert check_dir(str(tmp_path)) == str(tmp_path)


def test_a_file_in_the_way_is_refused_and_left_alone(tmp_path: Path) -> None:
    blocker = tmp_path / "logs"
    blocker.write_text("not a folder\n")

    assert check_dir(str(blocker)) is False
    assert blocker.read_text() == "not a folder\n"


def test_a_missing_folder_is_created_with_its_parents(tmp_path: Path) -> None:
    wanted = tmp_path / "fpdb" / "logs"

    assert check_dir(str(wanted)) is None
    assert wanted.is_dir()


def test_a_missing_folder_is_only_reported_when_creation_is_off(tmp_path: Path) -> None:
    wanted = tmp_path / "logs"

    assert check_dir(str(wanted), create=False) is False
    assert not wanted.exists()
