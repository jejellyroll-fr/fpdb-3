"""Versioned launcher registry, migration and preservation guarantees (#1469)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from fpdb_3_legacy.tiramisu import settings
from tests.helpers.tiramisu_copies import make_packaged, make_source


def test_dismissed_archives_survive_restart(tmp_path: Path) -> None:
    key = (str(tmp_path / "download.zip"), 100, 123456)
    chosen = settings.Settings(dismissed_archives=[key])
    path = tmp_path / "launcher.json"
    settings.save(chosen, path)
    assert settings.load(path).dismissed_archives == [key]


def test_legacy_settings_migrate_once_and_keep_choices(tmp_path: Path) -> None:
    release = make_packaged(tmp_path / "release", describe="v3.12.0")
    development = make_source(tmp_path / "development")
    path = tmp_path / "launcher" / "launcher.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "folders": {"release": str(release), "development": str(development)},
                "interpreters": {"development": str(development / ".venv" / "bin" / "python")},
                "test_profiles": ["release"],
                "skin": str(tmp_path / "skins"),
                "check_on_start": False,
                "updates_on_start": True,
            }
        ),
        encoding="utf-8",
    )

    migrated = settings.load(path)
    first_ids = dict(migrated.selections)
    persisted = json.loads(path.read_text(encoding="utf-8"))
    loaded_again = settings.load(path)

    assert persisted["schema_version"] == settings.SCHEMA_VERSION
    assert set(persisted["installations"]) == set(first_ids.values())
    assert migrated.folders == {"release": str(release), "development": str(development)}
    assert migrated.interpreters == {"development": str(development / ".venv" / "bin" / "python")}
    assert migrated.installations[first_ids["release"]].kind == "packaged"
    assert migrated.installations[first_ids["development"]].kind == "source"
    assert migrated.test_profiles == ["release"]
    assert migrated.skin == str(tmp_path / "skins")
    assert not migrated.check_on_start and migrated.updates_on_start
    assert loaded_again.selections == first_ids
    assert len(loaded_again.installations) == 2


def test_legacy_migration_preserves_interpreter_for_shared_installation(tmp_path: Path) -> None:
    source = make_source(tmp_path / "shared-source")
    custom_python = str(tmp_path / "custom-python")
    path = tmp_path / "launcher.json"
    path.write_text(
        json.dumps(
            {
                "folders": {"release": str(source), "development": str(source)},
                "interpreters": {"release": custom_python},
            }
        ),
        encoding="utf-8",
    )

    migrated = settings.load(path)

    assert migrated.selections["release"] == migrated.selections["development"]
    assert migrated.installations[migrated.selections["release"]].interpreter == custom_python
    assert migrated.interpreters == {"release": custom_python, "development": custom_python}


def test_registry_merges_resolved_aliases_but_keeps_distinct_copies(tmp_path: Path) -> None:
    first = make_source(tmp_path / "copies" / "first")
    same_revision = make_source(tmp_path / "copies" / "second")
    settings_store = settings.Settings()

    one = settings_store.register(first, kind="source", alias="worktree", source_metadata={"revision": "a" * 40})
    repeated = settings_store.register(first / ".", kind="source", alias="primary", source_metadata={"branch": "main"})
    two = settings_store.register(same_revision, kind="source", source_metadata={"revision": "a" * 40})
    settings_store.select("release", one.identifier)
    settings_store.select("development", one.identifier)
    path = tmp_path / "launcher.json"

    settings.save(settings_store, path)
    restored = settings.load(path)

    assert one.identifier == repeated.identifier
    assert one.identifier != two.identifier
    assert len(restored.installations) == 2
    assert restored.selections == {"release": one.identifier, "development": one.identifier}
    assert restored.installations[one.identifier].alias == "primary"
    assert restored.installations[one.identifier].source_metadata == {"revision": "a" * 40, "branch": "main"}


def test_restart_keeps_five_source_copies_one_release_and_both_selections(tmp_path: Path) -> None:
    copies = [make_source(tmp_path / "sources" / f"copy-{number}") for number in range(5)]
    release = make_packaged(tmp_path / "release", describe="v3.12.0")
    store = settings.Settings(test_profiles=["development"])
    records = [
        store.register(copy, kind="source", source_metadata={"revision": f"{number:040x}"})
        for number, copy in enumerate(copies)
    ]
    packaged = store.register(release, kind="packaged", alias="stable")
    store.select("release", packaged.identifier)
    store.select("development", records[2].identifier)
    path = tmp_path / "launcher.json"

    settings.save(store, path)
    restarted = settings.load(path)

    assert len(restarted.installations) == 6
    assert sum(item.kind == "source" for item in restarted.installations.values()) == 5
    assert sum(item.kind == "packaged" for item in restarted.installations.values()) == 1
    assert restarted.selections == {"release": packaged.identifier, "development": records[2].identifier}
    assert restarted.test_profiles == ["development"]


def test_manager_visibility_and_explicit_scan_roots_survive_restart(tmp_path: Path) -> None:
    root = tmp_path / "chosen folder"
    store = settings.Settings(manager_visible=True, manager_roots=[str(root)])
    path = tmp_path / "launcher.json"

    settings.save(store, path)
    restarted = settings.load(path)

    assert restarted.manager_visible
    assert restarted.manager_roots == [str(root)]


def test_invalid_manager_scan_roots_are_not_loaded(tmp_path: Path) -> None:
    path = tmp_path / "launcher.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": settings.SCHEMA_VERSION,
                "installations": {},
                "selections": {},
                "manager_roots": ["valid", 7],
            }
        ),
        encoding="utf-8",
    )

    loaded = settings.load(path)

    assert loaded._read_only
    with pytest.raises(settings.SettingsStorageError):
        settings.save(loaded, path)


def test_symlink_aliases_merge_when_the_filesystem_resolves_them(tmp_path: Path) -> None:
    root = make_source(tmp_path / "source")
    alias = tmp_path / "source-alias"
    try:
        alias.symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks are unavailable")
    store = settings.Settings()

    first = store.register(root, kind="source")
    second = store.register(alias, kind="source", alias="linked")

    assert first.identifier == second.identifier
    assert len(store.installations) == 1


def test_case_aliases_follow_the_filesystem_case_semantics(tmp_path: Path) -> None:
    root = make_source(tmp_path / "CaseSensitive")
    alternate = root.with_name(root.name.swapcase())
    store = settings.Settings()

    first = store.register(root, kind="source")
    second = store.register(alternate, kind="source")

    try:
        same_location = os.path.samefile(root, alternate)
    except OSError:
        same_location = False
    assert (first.identifier == second.identifier) is same_location


def test_alias_can_be_cleared_without_changing_the_installation_id(tmp_path: Path) -> None:
    store = settings.Settings()
    record = store.register(tmp_path / "source", kind="source", alias="worktree")

    cleared = store.register(tmp_path / "source", alias="")

    assert cleared.identifier == record.identifier
    assert cleared.alias == ""


def test_an_installation_id_cannot_be_reused_for_another_location(tmp_path: Path) -> None:
    store = settings.Settings()
    record = store.register(tmp_path / "first", kind="source")

    with pytest.raises(ValueError, match="different location"):
        store.register(tmp_path / "second", kind="source", identifier=record.identifier)


def test_relink_keeps_identity_when_the_old_location_is_discovered_again(tmp_path: Path) -> None:
    original = tmp_path / "first"
    moved = tmp_path / "moved"
    store = settings.Settings()
    relinked = store.register(original, kind="source", alias="daily", source_metadata={"revision": "a" * 40})
    store.relink(relinked.identifier, moved, kind="source")

    rediscovered = store.register(original, kind="source", source_metadata={"revision": "b" * 40})

    assert rediscovered.identifier != relinked.identifier
    assert store.installations[relinked.identifier].location == str(moved)
    assert store.installations[relinked.identifier].alias == "daily"
    assert store.installations[relinked.identifier].source_metadata == {"revision": "a" * 40}
    assert store.installations[rediscovered.identifier].location == str(original)


def test_invalid_utf8_settings_are_protected_readonly_defaults(tmp_path: Path) -> None:
    path = tmp_path / "launcher.json"
    path.write_bytes(b'{"skin":"\xff"}')

    loaded = settings.load(path)

    with pytest.raises(settings.SettingsStorageError):
        settings.save(loaded, path)
    assert path.read_bytes() == b'{"skin":"\xff"}'


def test_saving_a_new_legacy_folder_does_not_inspect_it_on_the_ui_thread(tmp_path: Path, monkeypatch) -> None:
    store = settings.Settings(folders={"development": str(tmp_path / "slow-checkout")})
    monkeypatch.setattr(
        settings,
        "_copy_details",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("synchronous inspection")),
    )

    settings.save(store, tmp_path / "launcher.json")

    loaded = settings.load(tmp_path / "launcher.json")
    selected = loaded.installations[loaded.selections["development"]]
    assert selected.location == str(tmp_path / "slow-checkout")
    assert selected.kind == settings.UNKNOWN_KIND


def test_shared_installation_keeps_an_interpreter_choice_across_both_slots(tmp_path: Path) -> None:
    root = tmp_path / "shared-source"
    interpreter = tmp_path / "python"
    store = settings.Settings()
    record = store.register(root, kind="source", slot="release")
    store.select("development", record.identifier)
    store._legacy_folders = dict(store.folders)
    store._legacy_interpreters = dict(store.interpreters)
    store.interpreters["release"] = str(interpreter)
    path = tmp_path / "launcher.json"

    settings.save(store, path)
    loaded = settings.load(path)

    assert loaded.installations[record.identifier].interpreter == str(interpreter)
    assert loaded.interpreters == {"release": str(interpreter), "development": str(interpreter)}


def test_changing_one_shared_slot_does_not_clear_the_other_interpreters(tmp_path: Path) -> None:
    original = tmp_path / "source"
    interpreter = tmp_path / "custom-python"
    store = settings.Settings()
    record = store.register(original, kind="source", interpreter=interpreter, slot="release")
    store.select("development", record.identifier)
    store._legacy_folders = dict(store.folders)
    store._legacy_interpreters = dict(store.interpreters)
    store.folders["release"] = str(tmp_path / "other-copy")
    store.interpreters.pop("release")

    settings.save(store, tmp_path / "launcher.json")
    loaded = settings.load(tmp_path / "launcher.json")

    assert loaded.selections["development"] == record.identifier
    assert loaded.installations[record.identifier].interpreter == str(interpreter)
    assert loaded.interpreters["development"] == str(interpreter)


def test_reselecting_a_known_copy_restores_its_custom_interpreter(tmp_path: Path) -> None:
    original = tmp_path / "original-source"
    replacement = tmp_path / "replacement-source"
    interpreter = tmp_path / "custom-python"
    store = settings.Settings()
    record = store.register(original, kind="source", interpreter=interpreter, slot="release")
    store.register(replacement, kind="source")
    store._legacy_folders = dict(store.folders)
    store._legacy_interpreters = dict(store.interpreters)
    path = tmp_path / "launcher.json"

    store.folders["release"] = str(replacement)
    store.interpreters.pop("release")
    settings.save(store, path)
    store.folders["release"] = str(original)
    settings.save(store, path)
    loaded = settings.load(path)

    assert loaded.selections["release"] == record.identifier
    assert loaded.installations[record.identifier].interpreter == str(interpreter)
    assert loaded.interpreters["release"] == str(interpreter)


def test_loading_duplicate_v2_locations_collapses_alias_records(tmp_path: Path) -> None:
    location = str(tmp_path / "same-copy")
    path = tmp_path / "launcher.json"
    first_id, second_id = "first", "second"
    path.write_text(
        json.dumps(
            {
                "schema_version": settings.SCHEMA_VERSION,
                "installations": {
                    first_id: {"identifier": first_id, "location": location, "kind": "source", "alias": "one"},
                    second_id: {"identifier": second_id, "location": location, "kind": "source", "alias": "two"},
                },
                "selections": {"development": second_id},
            }
        ),
        encoding="utf-8",
    )

    loaded = settings.load(path)

    assert len(loaded.installations) == 1
    assert loaded.selections == {"development": first_id}
    assert loaded.installations[first_id].alias == "two"


def test_moved_installation_keeps_its_id_and_forgetting_only_changes_settings(tmp_path: Path) -> None:
    original = make_source(tmp_path / "before" / "source")
    moved = make_source(tmp_path / "after" / "source")
    store = settings.Settings()
    record = store.register(original, kind="source", slot="development", alias="daily")
    marker = original / "keep-me.txt"
    marker.write_text("untouched", encoding="utf-8")

    relinked = store.relink(record.identifier, moved, kind="source")
    saved = tmp_path / "launcher.json"
    settings.save(store, saved)
    restored = settings.load(saved)
    assert relinked.identifier == record.identifier
    assert restored.selections["development"] == record.identifier
    assert restored.installations[record.identifier].location == str(moved)
    assert store.forget(record.identifier)
    settings.save(store, saved)

    assert marker.read_text(encoding="utf-8") == "untouched"
    assert restored.installations[record.identifier].alias == "daily"
    assert not settings.load(saved).installations


def test_relink_to_a_known_location_collapses_records_and_updates_selections(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    store = settings.Settings()
    lost = store.register(first, kind="source", slot="release")
    known = store.register(second, kind="packaged", slot="development", alias="release copy")

    moved = store.relink(lost.identifier, second, kind="packaged")

    assert moved.identifier == lost.identifier
    assert store.selections == {"release": lost.identifier, "development": lost.identifier}
    assert list(store.installations) == [lost.identifier]
    assert store.installations[lost.identifier].alias == "release copy"
    assert known.identifier != moved.identifier


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{broken",
        '{"folders": {"release": 4}, "check_on_start": "maybe"}',
        '{"schema_version": 2}',
    ],
)
def test_corrupt_settings_are_not_overwritten_by_a_later_save(tmp_path: Path, text: str) -> None:
    path = tmp_path / "launcher.json"
    path.write_text(text, encoding="utf-8")
    loaded = settings.load(path)

    with pytest.raises(settings.SettingsStorageError):
        settings.save(loaded, path)

    assert path.read_text(encoding="utf-8") == text


def test_future_schema_is_kept_intact(tmp_path: Path) -> None:
    path = tmp_path / "launcher.json"
    text = json.dumps({"schema_version": settings.SCHEMA_VERSION + 1, "installations": {"future": {"private": True}}})
    path.write_text(text, encoding="utf-8")
    loaded = settings.load(path)

    with pytest.raises(settings.SettingsStorageError):
        settings.save(loaded, path)

    assert path.read_text(encoding="utf-8") == text


def test_failed_atomic_replace_keeps_previous_file_and_cleans_draft(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "launcher.json"
    path.write_text('{"schema_version":2,"kept":true}', encoding="utf-8")

    def fail_replace(_source: str | os.PathLike[str], _target: str | os.PathLike[str]) -> None:
        raise OSError("simulated interrupted save")

    monkeypatch.setattr(settings.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated interrupted save"):
        settings.save(settings.Settings(), path)

    assert path.read_text(encoding="utf-8") == '{"schema_version":2,"kept":true}'
    assert list(tmp_path.iterdir()) == [path]


def test_launcher_settings_stay_outside_a_readonly_installation(tmp_path: Path, monkeypatch) -> None:
    root = make_packaged(tmp_path / "readonly-install")
    launcher_home = tmp_path / "user-data" / "fpdb-tiramisu"
    monkeypatch.setattr(settings, "launcher_home", lambda: launcher_home)
    target = settings.settings_file()
    if os.name == "nt":
        pytest.skip("Windows read-only folder ACLs are not controlled by chmod")
    entries_before = set(root.iterdir())
    try:
        root.chmod(0o555)
        probe = root / ".write-probe"
        try:
            probe.write_text("probe", encoding="utf-8")
        except OSError:
            pass
        else:
            probe.unlink()
            pytest.skip("chmod does not prevent writes on this filesystem")
        record = settings.Settings().register(root, kind="packaged", slot="release")
        settings.save(
            settings.Settings(installations={record.identifier: record}, selections={"release": record.identifier}),
            target,
        )
        assert target.is_relative_to(launcher_home)
        assert not target.is_relative_to(root)
        assert set(root.iterdir()) == entries_before
    finally:
        root.chmod(0o755)
