"""Tests for the campaign report's Git path inputs."""

import pytest

from tools.wave10_execution_manifest import paths_from_git_diff


def test_git_diff_paths_preserve_spaces_and_empty_diff(tmp_path):
    paths = tmp_path / "paths.nul"
    paths.write_bytes(b"docs/a file.md\0tests/test_example.py\0")
    assert paths_from_git_diff(paths) == {"docs/a file.md", "tests/test_example.py"}
    paths.write_bytes(b"")
    assert paths_from_git_diff(paths) == set()


def test_incomplete_git_diff_is_rejected(tmp_path):
    paths = tmp_path / "paths.nul"
    paths.write_bytes(b"docs/a.md")
    with pytest.raises(ValueError, match="NUL-terminated"):
        paths_from_git_diff(paths)


def test_open_pull_request_never_gets_automatic_merge_approval():
    from tools.wave10_execution_manifest import review_matrix

    pr = {
        "number": 123,
        "state": "OPEN",
        "isDraft": False,
        "headRefOid": "a" * 40,
        "baseRefName": "development",
        "checks": [{"name": "quality", "result": "SKIPPED"}],
        "unresolved_threads": 0,
    }
    assert "validation manuelle requise" in review_matrix([pr])
    pr["isDraft"] = True
    assert "brouillon, validation requise" in review_matrix([pr])
