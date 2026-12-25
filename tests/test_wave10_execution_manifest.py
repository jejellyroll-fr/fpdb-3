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


def test_new_protected_paths_are_rejected_even_when_absent_from_inventory():
    from tools.wave10_execution_manifest import protected_paths

    changed = {"tools/pokertracker_new.py", "docs/new.md"}
    protected = protected_paths({"existing.py"}, set(), changed)
    assert changed & protected == {"tools/pokertracker_new.py"}


def test_checks_must_match_the_pull_request_head():
    from tools.wave10_execution_manifest import validate_check_heads

    pr = {
        "number": 123,
        "headRefOid": "a" * 40,
        "checks": [{"name": "quality", "head_sha": "b" * 40, "source": "check-run"}],
    }
    with pytest.raises(ValueError, match="stale or unbound"):
        validate_check_heads([pr])
    pr["checks"][0]["head_sha"] = "a" * 40
    validate_check_heads([pr])


def test_combined_index_worktree_and_rename_paths_preserve_protected_names(tmp_path):
    from tools.wave10_execution_manifest import protected_paths

    paths = tmp_path / "paths.nul"
    paths.write_bytes(b"tools/pt4_old.py\0tools/neutral.py\0tools/pt4_old.py\0docs/new.md\0")
    changed = paths_from_git_diff(paths)
    assert changed & protected_paths(set(), set(), changed) == {"tools/pt4_old.py"}
