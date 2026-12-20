"""The launcher's own choices, in its own folder (#1358).

Not in an fpdb profile, which may be thrown away, and not beside the program, which may
be read-only. A file that cannot be read is treated as a first start.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from fpdb_3_legacy.tiramisu.profiles import launcher_home

FILE_NAME = "launcher.json"

#: The two copies the launcher knows.
RELEASE = "release"
DEVELOPMENT = "development"
SLOTS = (RELEASE, DEVELOPMENT)


@dataclass
class Settings:
    """What the launcher remembers."""

    #: The folder of each copy, by slot; absent until chosen.
    folders: dict[str, str] = field(default_factory=dict)
    #: The Python of a source copy, when the user chose one.
    interpreters: dict[str, str] = field(default_factory=dict)
    #: The slots started in their test profile rather than on the normal data.
    test_profiles: list[str] = field(default_factory=lambda: [DEVELOPMENT])
    #: The folder of the table skin being worked on.
    skin: str = ""
    #: Check the folders when the launcher opens. Never uses the network.
    check_on_start: bool = True
    #: Ask GitHub about new versions when the launcher opens. Off until the user turns it on.
    updates_on_start: bool = False


def settings_file() -> Path:
    return launcher_home() / FILE_NAME


def _valid(name: str, value: Any) -> bool:
    if name in {"folders", "interpreters"}:
        return isinstance(value, dict) and all(slot in SLOTS and isinstance(path, str) for slot, path in value.items())
    if name == "test_profiles":
        return isinstance(value, list) and all(slot in SLOTS for slot in value)
    return isinstance(value, str if name == "skin" else bool)


def load(path: Path | None = None) -> Settings:
    """The saved settings; whatever is missing or malformed keeps its default."""
    try:
        saved = json.loads((path or settings_file()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if not isinstance(saved, dict):
        return Settings()
    known = {item.name for item in fields(Settings)}
    return Settings(**{name: value for name, value in saved.items() if name in known and _valid(name, value)})


def save(settings: Settings, path: Path | None = None) -> None:
    """Write the settings whole, or leave the previous ones as they were."""
    target = path or settings_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_name(f"{target.name}.{uuid.uuid4().hex}")
    try:
        draft.write_text(json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(draft, target)
    finally:
        draft.unlink(missing_ok=True)
