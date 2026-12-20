"""Which table skin the replayer draws, and where the choice comes from (#1114).

Qt-free, like ``deck_preferences``: it reads the configuration through duck-typed
accessors and never draws.

Precedence, from the strongest to the weakest:

1. ``FPDB_REPLAY_SKIN``: a folder an artist or a developer is working on. It wins for
   as long as the variable is set, even when the folder has nothing usable, so a typo
   shows the built-in table instead of some other skin. It is never saved.
2. The saved choice: the ``<general>`` attribute :data:`SKIN_ATTR`, either
   ``pack:<name>`` for a skin shipped with fpdb or the path of a folder.
3. Neither: the built-in table.

A pack is saved by name, not by path: the folder of a portable build moves with it, and
a path saved yesterday would be gone after an update.

The choice is the replayer's own. The card deck (#1187) is another setting, and neither
one touches the other.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: The developer override, a folder.
SKIN_ENV = "FPDB_REPLAY_SKIN"
#: The ``<general>`` attribute holding the user's choice. Absent for the built-in table.
SKIN_ATTR = "replayer_skin"
#: How a shipped skin is written in the configuration.
PACK_PREFIX = "pack:"
#: The folder of the shipped skins, inside ``gfx``: one folder each.
PACKS_FOLDER = "replay-skins"

#: Where a choice comes from.
FROM_ENVIRONMENT = "environment"
SAVED = "saved"
BUILT_IN = "built-in"


@dataclass(frozen=True)
class SkinChoice:
    """The skin to draw: its origin, the value as written, and the folder it names."""

    source: str = BUILT_IN
    value: str | None = None
    folder: Path | None = None


def packs_directory(graphics_path: str | Path | None) -> Path | None:
    """The folder of the shipped skins, or None when the graphics folder is unknown."""
    return Path(graphics_path) / PACKS_FOLDER if isinstance(graphics_path, (str, Path)) and graphics_path else None


def bundled_packs(graphics_path: str | Path | None) -> list[str]:
    """The names of the skins shipped in ``gfx/replay-skins``, sorted; empty when there is none."""
    packs = packs_directory(graphics_path)
    if packs is None or not packs.is_dir():
        return []
    return sorted(entry.name for entry in packs.iterdir() if entry.is_dir() and any(entry.glob("*.svg")))


def skin_folder(value: str | None, graphics_path: str | Path | None) -> Path | None:
    """The folder a saved value names, whether or not it is still there."""
    if not value:
        return None
    if not value.startswith(PACK_PREFIX):
        return Path(value)
    name = value.removeprefix(PACK_PREFIX)
    packs = packs_directory(graphics_path)
    # One folder of the packs directory, never a way out of it.
    if packs is None or not name or name != Path(name).name or name in {".", ".."} or "\\" in name:
        return None
    return packs / name


def saved_skin(config: Any) -> str | None:
    """The saved value, or None for the built-in table and for a config that has no such setting."""
    general = getattr(config, "general", None)
    raw = general.get(SKIN_ATTR) if isinstance(general, Mapping) else None
    return (raw.strip() or None) if isinstance(raw, str) else None


def resolve_skin(config: Any, environ: Mapping[str, str] | None = None) -> SkinChoice:
    """The skin the replayer must draw now. See the module docstring for the precedence."""
    override = (os.environ if environ is None else environ).get(SKIN_ENV)
    if override:
        return SkinChoice(FROM_ENVIRONMENT, override, Path(override))
    value = saved_skin(config)
    if value is None:
        return SkinChoice()
    return SkinChoice(SAVED, value, skin_folder(value, getattr(config, "graphics_path", None)))
