"""History writes preserve unsupported or damaged profile files."""

import pytest

from fpdb_3_legacy.research_study_explorer import StudyHistory


@pytest.mark.parametrize("contents", [
    b'{"version": 99, "recent": [], "favorites": []}',
    b'{"version": 1, "recent": [{"study_id": "x", "variables": 42}]}',
    b"{invalid",
    b"\xff",
])
def test_invalid_history_is_never_replaced(tmp_path, contents):
    path = tmp_path / "history.json"
    path.write_bytes(contents)
    history = StudyHistory(path)
    history.toggle_favorite("preflop_rfi")
    assert not history.save()
    assert path.read_bytes() == contents


def test_read_only_and_failed_replace_preserve_history(tmp_path, monkeypatch):
    path = tmp_path / "history.json"
    history = StudyHistory(path)
    history.remember("preflop_rfi", {"position": "btn"})
    original = path.read_bytes()
    path.chmod(0o444)
    try:
        assert not history.save()
        assert path.read_bytes() == original
    finally:
        path.chmod(0o600)
    def fail_replace(self, target):
        raise PermissionError("read-only")
    monkeypatch.setattr(type(path), "replace", fail_replace)
    assert not history.save()
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]
