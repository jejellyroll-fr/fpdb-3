"""The launcher's local installation registry and choices (#1358, #1469).

Settings live outside every installation. A registry entry is a record of what the
launcher knows about one location; A/B selections point to those records and profile
choices remain independent of installation identity.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from fpdb_3_legacy.tiramisu.profiles import launcher_home

FILE_NAME = "launcher.json"
SCHEMA_VERSION = 2

RELEASE = "release"
DEVELOPMENT = "development"
SLOTS = (RELEASE, DEVELOPMENT)
UNKNOWN_KIND = "unknown"
_ID_NAMESPACE = uuid.UUID("3f511e7f-89f2-4cf5-8a61-0a575ccdf14f")


@dataclass(frozen=True)
class RegisteredInstallation:
    """One known FPDB copy, including copies that are currently missing."""

    identifier: str
    location: str
    kind: str = UNKNOWN_KIND
    interpreter: str = ""
    alias: str = ""
    source_metadata: dict[str, str] = field(default_factory=dict)


@dataclass
class Settings:
    """What the launcher remembers, plus compatibility views for the two-panel UI."""

    # Kept as mutable compatibility views while the UI migrates to installation IDs.
    folders: dict[str, str] = field(default_factory=dict)
    interpreters: dict[str, str] = field(default_factory=dict)
    test_profiles: list[str] = field(default_factory=lambda: [DEVELOPMENT])
    skin: str = ""
    check_on_start: bool = True
    updates_on_start: bool = False
    manager_visible: bool = False
    manager_roots: list[str] = field(default_factory=list)
    dismissed_archives: list[tuple[str, int, int]] = field(default_factory=list)
    inventory_preferences: dict[str, Any] = field(default_factory=dict)
    installations: dict[str, RegisteredInstallation] = field(default_factory=dict)
    selections: dict[str, str] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION
    _read_only: bool = field(default=False, repr=False, compare=False)
    _legacy_folders: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    _legacy_interpreters: dict[str, str] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        # A registry-first caller may not have supplied the legacy views.
        if not self.folders and self.selections:
            self.folders = {
                slot: self.installations[identifier].location
                for slot, identifier in self.selections.items()
                if slot in SLOTS and identifier in self.installations
            }
        if not self.interpreters and self.selections:
            self.interpreters = {
                slot: self.installations[identifier].interpreter
                for slot, identifier in self.selections.items()
                if slot in SLOTS and identifier in self.installations and self.installations[identifier].interpreter
            }
        self._legacy_folders = dict(self.folders)
        self._legacy_interpreters = dict(self.interpreters)

    def register(
        self,
        location: str | Path,
        *,
        kind: str = UNKNOWN_KIND,
        interpreter: str | Path | None = None,
        alias: str | None = None,
        source_metadata: dict[str, str] | None = None,
        slot: str | None = None,
        identifier: str | None = None,
    ) -> RegisteredInstallation:
        """Add or refresh one location, merging aliases by the filesystem's path semantics."""
        if slot is not None and slot not in SLOTS:
            raise ValueError(f"unknown launcher slot: {slot}")
        display_location = str(Path(location).expanduser().absolute())
        key = _location_key(display_location)
        existing = self.find(display_location)
        if (
            identifier is not None
            and identifier in self.installations
            and existing is None
            and not _same_location(self.installations[identifier].location, display_location)
        ):
            raise ValueError("an installation ID cannot be reused for a different location")
        chosen_id = existing.identifier if existing is not None else identifier or uuid.uuid5(_ID_NAMESPACE, key).hex
        while (
            existing is None
            and identifier is None
            and chosen_id in self.installations
            and not _same_location(self.installations[chosen_id].location, display_location)
        ):
            chosen_id = uuid.uuid4().hex
        current = self.installations.get(chosen_id) or existing
        record = RegisteredInstallation(
            chosen_id,
            display_location,
            kind if kind != UNKNOWN_KIND or current is None else current.kind,
            str(interpreter) if interpreter is not None else (current.interpreter if current else ""),
            alias if alias is not None else (current.alias if current else ""),
            {**(current.source_metadata if current else {}), **(source_metadata or {})},
        )
        self.installations[chosen_id] = record
        if slot is not None:
            self.select(slot, chosen_id)
        return record

    def find(self, location: str | Path) -> RegisteredInstallation | None:
        """Return the record for a resolved filesystem location, if it is known."""
        display_location = str(Path(location).expanduser().absolute())
        return next(
            (item for item in self.installations.values() if _same_location(item.location, display_location)),
            None,
        )

    def select(self, slot: str, identifier: str) -> None:
        """Point a launcher slot at an existing registry entry."""
        if slot not in SLOTS:
            raise ValueError(f"unknown launcher slot: {slot}")
        record = self.installations.get(identifier)
        if record is None:
            raise KeyError(identifier)
        self.selections[slot] = identifier
        self.folders[slot] = record.location
        if record.interpreter:
            self.interpreters[slot] = record.interpreter
        else:
            self.interpreters.pop(slot, None)

    def relink(
        self,
        identifier: str,
        location: str | Path,
        *,
        kind: str | None = None,
        interpreter: str | Path | None = None,
        source_metadata: dict[str, str] | None = None,
    ) -> RegisteredInstallation:
        """Keep the installation ID when its folder moves; do not touch the folder itself."""
        old = self.installations.get(identifier)
        if old is None:
            raise KeyError(identifier)
        target_location = str(Path(location).expanduser().absolute())
        collision = next(
            (
                item
                for item in self.installations.values()
                if item.identifier != identifier and _same_location(item.location, target_location)
            ),
            None,
        )
        if collision is not None:
            for slot, selected_id in tuple(self.selections.items()):
                if selected_id == collision.identifier:
                    self.selections[slot] = identifier
            self.installations.pop(collision.identifier)
        updated = replace(
            old,
            location=target_location,
            kind=kind or old.kind,
            interpreter=str(interpreter)
            if interpreter is not None
            else (old.interpreter or (collision.interpreter if collision else "")),
            alias=old.alias or (collision.alias if collision else ""),
            source_metadata={
                **(collision.source_metadata if collision else {}),
                **old.source_metadata,
                **(source_metadata or {}),
            },
        )
        self.installations[identifier] = updated
        for slot, selected_id in self.selections.items():
            if selected_id == identifier:
                self.folders[slot] = updated.location
                if updated.interpreter:
                    self.interpreters[slot] = updated.interpreter
        return updated

    def forget(self, identifier: str) -> bool:
        """Forget a registry record and its selections, without changing its installation."""
        if identifier not in self.installations:
            return False
        self.installations.pop(identifier)
        for slot, selected_id in tuple(self.selections.items()):
            if selected_id == identifier:
                self.selections.pop(slot)
                self.folders.pop(slot, None)
                self.interpreters.pop(slot, None)
        return True


class SettingsStorageError(OSError):
    """A settings file cannot safely be replaced (for example, it uses a newer schema)."""


def settings_file() -> Path:
    return launcher_home() / FILE_NAME


def _location_key(location: str) -> str:
    expanded = os.path.expanduser(location)
    try:
        resolved = str(Path(expanded).resolve(strict=False))
    except (OSError, RuntimeError):
        resolved = os.path.abspath(expanded)
    key = os.path.normcase(resolved)
    return key


def _same_location(left: str, right: str) -> bool:
    left_key, right_key = _location_key(left), _location_key(right)
    if left_key == right_key:
        return True
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def _copy_details(location: str, interpreter: str = "") -> tuple[str, dict[str, str]]:
    """Read an installation's type and public build identity; never execute it."""
    try:
        from fpdb_3_legacy.tiramisu import installs

        found = installs.inspect(location, interpreter or None)
    except (OSError, ValueError, RuntimeError):
        return UNKNOWN_KIND, {}
    if found is None:
        return UNKNOWN_KIND, {}
    metadata = {"version": found.identity.version, "channel": found.identity.channel}
    if found.revision:
        metadata["revision"] = found.revision
    metadata["git_checkout"] = str(found.git_checkout).lower()
    return found.kind, metadata


def _metadata(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict) or any(
        not isinstance(key, str) or not isinstance(item, str) for key, item in value.items()
    ):
        return None
    return dict(value)


def _record_from_json(identifier: str, value: Any) -> RegisteredInstallation | None:
    if not isinstance(value, dict):
        return None
    location, kind = value.get("location"), value.get("kind", UNKNOWN_KIND)
    interpreter, alias = value.get("interpreter", ""), value.get("alias", "")
    metadata = _metadata(value.get("source_metadata", {}))
    if (
        not isinstance(location, str)
        or not isinstance(kind, str)
        or not isinstance(interpreter, str)
        or not isinstance(alias, str)
    ):
        return None
    if value.get("identifier", identifier) != identifier:
        return None
    if metadata is None:
        return None
    return RegisteredInstallation(identifier, location, kind, interpreter, alias, metadata)


def _valid_legacy(name: str, value: Any) -> bool:
    if name in {"folders", "interpreters"}:
        return isinstance(value, dict) and all(slot in SLOTS and isinstance(path, str) for slot, path in value.items())
    if name == "test_profiles":
        return isinstance(value, list) and all(slot in SLOTS for slot in value)
    if name == "manager_roots":
        return isinstance(value, list) and len(value) <= 64 and all(isinstance(path, str) for path in value)
    return isinstance(value, str if name == "skin" else bool)


def _legacy_settings(saved: dict[str, Any]) -> Settings:
    allowed = (
        "folders",
        "interpreters",
        "test_profiles",
        "skin",
        "check_on_start",
        "updates_on_start",
        "manager_visible",
        "manager_roots",
    )
    data = {name: saved[name] for name in allowed if name in saved and _valid_legacy(name, saved[name])}
    result = Settings(**data)
    for slot, location in result.folders.items():
        interpreter = result.interpreters.get(slot, "")
        kind, metadata = _copy_details(location, interpreter)
        result.register(
            location,
            kind=kind,
            # Multiple legacy slots may point at one copy. An empty later slot
            # must not erase a custom interpreter stored by an earlier slot.
            interpreter=interpreter or None,
            source_metadata=metadata,
            slot=slot,
        )
    return result


def _from_v2(saved: dict[str, Any]) -> Settings | None:
    raw_installations = saved.get("installations", {})
    raw_selections = saved.get("selections", {})
    if (
        "installations" not in saved
        or "selections" not in saved
        or not isinstance(raw_installations, dict)
        or not isinstance(raw_selections, dict)
    ):
        return None
    normalized = Settings()
    remapped: dict[str, str] = {}
    for identifier, value in raw_installations.items():
        if not isinstance(identifier, str) or not identifier:
            return None
        record = _record_from_json(identifier, value)
        if record is None:
            return None
        merged = normalized.register(
            record.location,
            kind=record.kind,
            interpreter=record.interpreter,
            alias=record.alias,
            source_metadata=record.source_metadata,
            identifier=identifier,
        )
        remapped[identifier] = merged.identifier
    selections: dict[str, str] = {}
    for slot, identifier in raw_selections.items():
        if slot not in SLOTS or not isinstance(identifier, str) or identifier not in remapped:
            return None
        selections[slot] = remapped[identifier]
    scalar = {
        name: saved[name]
        for name in ("test_profiles", "skin", "check_on_start", "updates_on_start", "manager_visible", "manager_roots")
        if name in saved and _valid_legacy(name, saved[name])
    }
    if any(
        name in saved and name not in scalar
        for name in ("test_profiles", "skin", "check_on_start", "updates_on_start", "manager_visible", "manager_roots")
    ):
        return None
    dismissed = saved.get("dismissed_archives", [])
    if not isinstance(dismissed, list) or len(dismissed) > 2000 or any(
        not isinstance(item, list) or len(item) != 3 or not isinstance(item[0], str)
        or not isinstance(item[1], int) or isinstance(item[1], bool)
        or not isinstance(item[2], int) or isinstance(item[2], bool) for item in dismissed
    ):
        return None
    inventory = saved.get("inventory_preferences", {})
    if not isinstance(inventory, dict):
        return None
    return Settings(installations=normalized.installations, selections=selections,
                    dismissed_archives=[tuple(item) for item in dismissed], inventory_preferences=inventory, **scalar)


def _migrate_legacy(saved: dict[str, Any], target: Path) -> Settings:
    known = (
        "folders",
        "interpreters",
        "test_profiles",
        "skin",
        "check_on_start",
        "updates_on_start",
        "manager_visible",
        "manager_roots",
    )
    if any(name in saved and not _valid_legacy(name, saved[name]) for name in known):
        return Settings(_read_only=True)
    migrated = _legacy_settings(saved)
    try:
        save(migrated, target)
    except OSError:
        migrated._read_only = True
    return migrated


def load(path: Path | None = None) -> Settings:
    """Load settings, migrating the unversioned two-slot file atomically on first read."""
    target = path or settings_file()
    try:
        raw_text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Settings()
    except (OSError, UnicodeError):
        return Settings(_read_only=True)
    try:
        saved = json.loads(raw_text)
    except (ValueError, TypeError):
        return Settings(_read_only=True)
    if not isinstance(saved, dict):
        return Settings(_read_only=True)

    version = saved.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        return Settings(_read_only=True)
    if version > SCHEMA_VERSION:
        return Settings(_read_only=True)
    if version < SCHEMA_VERSION:
        return _migrate_legacy(saved, target)
    loaded = _from_v2(saved)
    if loaded is None:
        return Settings(_read_only=True)
    return loaded


def _sync_legacy_views(settings: Settings) -> None:
    changed = settings.folders != settings._legacy_folders or settings.interpreters != settings._legacy_interpreters
    mismatched = any(
        slot not in settings.selections
        or settings.selections[slot] not in settings.installations
        or not _same_location(settings.folders[slot], settings.installations[settings.selections[slot]].location)
        for slot in settings.folders
    )
    if not changed and not mismatched:
        return
    changed_interpreters = {
        slot for slot in SLOTS if settings.interpreters.get(slot, "") != settings._legacy_interpreters.get(slot, "")
    }
    for identifier in set(settings.selections.values()):
        record = settings.installations.get(identifier)
        slots = [
            slot
            for slot in SLOTS
            if settings.selections.get(slot) == identifier
            and slot in settings.folders
            and (record is None or _same_location(record.location, settings.folders[slot]))
        ]
        if len(slots) < 2:
            continue
        edited = [slot for slot in slots if slot in changed_interpreters]
        interpreter = settings.interpreters.get(edited[-1], "") if edited else (record.interpreter if record else "")
        for slot in slots:
            if interpreter:
                settings.interpreters[slot] = interpreter
            else:
                settings.interpreters.pop(slot, None)
    for slot in SLOTS:
        location = settings.folders.get(slot)
        if location is None:
            settings.selections.pop(slot, None)
            continue
        interpreter = settings.interpreters.get(slot, "")
        current_id = settings.selections.get(slot)
        current = settings.installations.get(current_id or "")
        existing = settings.find(location)
        if current is not None and _same_location(current.location, location):
            kind, metadata = current.kind, current.source_metadata
        elif existing is not None:
            kind, metadata = existing.kind, existing.source_metadata
            interpreter = interpreter or existing.interpreter
        else:
            # A save is synchronous on the UI thread. The background folder scan fills
            # this record with detected build details once the selection is shown.
            kind, metadata = UNKNOWN_KIND, {}
        settings.register(location, kind=kind, interpreter=interpreter, source_metadata=metadata, slot=slot)
    settings._legacy_folders = dict(settings.folders)
    settings._legacy_interpreters = dict(settings.interpreters)


def save(settings: Settings, path: Path | None = None) -> None:
    """Atomically write settings; future/corrupt schemas and failed writes stay intact."""
    if settings._read_only:
        raise SettingsStorageError(
            "The launcher's settings are unreadable or use a newer schema; the file was kept unchanged."
        )
    _sync_legacy_views(settings)
    target = path or settings_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": SCHEMA_VERSION,
        "installations": {identifier: asdict(record) for identifier, record in settings.installations.items()},
        "selections": dict(settings.selections),
        "test_profiles": list(settings.test_profiles),
        "skin": settings.skin,
        "check_on_start": settings.check_on_start,
        "updates_on_start": settings.updates_on_start,
        "manager_visible": settings.manager_visible,
        "manager_roots": list(settings.manager_roots),
        "dismissed_archives": settings.dismissed_archives,
        "inventory_preferences": settings.inventory_preferences,
    }
    draft = target.with_name(f"{target.name}.{uuid.uuid4().hex}")
    try:
        draft.write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(draft, target)
    finally:
        draft.unlink(missing_ok=True)
