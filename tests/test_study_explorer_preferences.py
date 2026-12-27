"""Profile discovery preferences never contain private analysis context."""

import json
from pathlib import Path

import pytest

from fpdb_3_legacy.research_study_explorer import StudyHistory
from fpdb_3_legacy.research_study_preferences import DiscoveryPreferences, StudyDiscoveryPreferences


def store(path, **kwargs):
    return StudyDiscoveryPreferences(path, games=("holdem", "omahahi", "5_omahahi"), **kwargs)


def test_first_run_and_restart_are_profile_local(tmp_path):
    first = store(tmp_path / "first" / "research_study_preferences.json")
    second = store(tmp_path / "second" / "research_study_preferences.json")
    assert first.load().preferences == DiscoveryPreferences()
    assert first.save(DiscoveryPreferences("holdem", False, "guided"))
    assert second.load().preferences == DiscoveryPreferences()
    assert second.save(DiscoveryPreferences("omahahi", False))
    assert first.load().preferences == DiscoveryPreferences("holdem", False, "guided")
    assert second.load().preferences == DiscoveryPreferences("omahahi", False)
    assert first.reset()
    assert first.load().preferences == DiscoveryPreferences()
    assert second.load().preferences == DiscoveryPreferences("omahahi", False)


def test_legacy_history_is_preserved_and_private_context_is_never_written(tmp_path):
    history_path = tmp_path / "research_study_history.json"
    legacy = {"version": 1, "favorites": ["preflop_rfi"], "recent": [
        {"study_id": "preflop_rfi", "variables": {"position": "btn"}},
    ]}
    history_path.write_text(json.dumps(legacy), encoding="utf-8")
    original = history_path.read_bytes()
    history = StudyHistory(history_path)
    assert history.favorites == ["preflop_rfi"]
    assert history.recent[0]["variables"] == {"position": "btn"}
    preferences = store(tmp_path / "research_study_preferences.json")
    private_ui = {"player": "PRIVATE_PLAYER_MARKER", "tag": "PRIVATE_TAG_MARKER", "date_from": "2026-01-01",
                  "search": "PRIVATE_SEARCH_MARKER", "database": "/PRIVATE_DB_MARKER"}
    assert preferences.save(DiscoveryPreferences("holdem", False, "guided"))
    payload = json.loads(preferences.path.read_text(encoding="utf-8"))
    assert payload == {"version": 1, "game": "holdem", "tournament": False, "mode": "guided"}
    assert all(value not in preferences.path.read_text(encoding="utf-8") for value in private_ui.values())
    assert preferences.reset()
    assert history_path.read_bytes() == original
    assert StudyHistory(history_path).recent == history.recent


def test_missing_game_format_and_guided_are_reported_without_rewriting(tmp_path):
    path = tmp_path / "preferences.json"
    assert store(path).save(DiscoveryPreferences("5_omahahi", True, "guided"))
    original = path.read_bytes()
    restored = StudyDiscoveryPreferences(path, games=("holdem",), formats=(False,), guided_available=False).load()
    assert restored.preferences == DiscoveryPreferences()
    assert restored.reasons == ("game-unavailable", "format-unavailable", "guided-unavailable")
    assert path.read_bytes() == original
    restored = store(path, game_formats={"5_omahahi": (False,)}).load()
    assert restored.preferences == DiscoveryPreferences("5_omahahi", None, "guided")
    assert restored.reasons == ("format-unavailable",)


@pytest.mark.parametrize("contents,reason", [
    ("{broken", "invalid-file"),
    ("null", "invalid-file"),
    ('{"version": 99, "future": {"keep": true}}', "future-version"),
    ('{"version": 1, "mode": "browse", "other": "keep"}', "invalid-file"),
    ('{"version": 1, "tournament": 0}', "invalid-file"),
])
def test_unrecognized_or_invalid_file_is_never_overwritten(tmp_path, contents, reason):
    path = tmp_path / "preferences.json"
    path.write_text(contents, encoding="utf-8")
    preferences = store(path)
    assert preferences.load().reasons == (reason,)
    assert not preferences.save(DiscoveryPreferences("holdem", False))
    assert not preferences.reset()
    assert path.read_text(encoding="utf-8") == contents


def test_write_failure_keeps_previous_file_and_cleans_temporary(tmp_path, monkeypatch):
    path = tmp_path / "preferences.json"
    preferences = store(path)
    assert preferences.save(DiscoveryPreferences("holdem", False))
    original = path.read_bytes()

    def fail_replace(self, target):
        raise PermissionError("read-only profile")

    monkeypatch.setattr(Path, "replace", fail_replace)
    assert not preferences.save(DiscoveryPreferences("omahahi", False))
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_unreadable_file_is_not_overwritten(tmp_path, monkeypatch):
    path = tmp_path / "preferences.json"
    path.write_text('{"version": 1}', encoding="utf-8")
    preferences = store(path)

    def fail_read(self, **kwargs):
        raise PermissionError("read-only profile")

    monkeypatch.setattr(Path, "read_text", fail_read)
    assert preferences.load().reasons == ("unreadable",)
    assert not preferences.save(DiscoveryPreferences("holdem", False))


@pytest.mark.parametrize("value", [
    DiscoveryPreferences("PRIVATE_PLAYER_MARKER", False),
    DiscoveryPreferences("holdem", 0),
    DiscoveryPreferences("holdem", False, "PRIVATE_TAG_MARKER"),
])
def test_invalid_values_cannot_be_persisted(tmp_path, value):
    preferences = store(tmp_path / "preferences.json")
    with pytest.raises(ValueError):
        preferences.save(value)
    assert not preferences.path.exists()


def test_disabled_guided_and_unsupported_game_format_cannot_be_saved(tmp_path):
    preferences = store(tmp_path / "preferences.json", guided_available=False, game_formats={"omahahi": (False,)})
    with pytest.raises(ValueError):
        preferences.save(DiscoveryPreferences("holdem", False, "guided"))
    with pytest.raises(ValueError):
        preferences.save(DiscoveryPreferences("omahahi", True))


def test_read_only_file_and_profile_are_preserved(tmp_path):
    profile = tmp_path / "profile"
    preferences = store(profile / "preferences.json")
    assert preferences.save(DiscoveryPreferences("holdem", False))
    original = preferences.path.read_bytes()
    preferences.path.chmod(0o444)
    try:
        assert not preferences.save(DiscoveryPreferences("omahahi", False))
        assert preferences.path.read_bytes() == original
    finally:
        preferences.path.chmod(0o600)
    profile.chmod(0o555)
    try:
        assert not preferences.reset()
        assert preferences.path.read_bytes() == original
    finally:
        profile.chmod(0o755)
