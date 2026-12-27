"""Profile-local, non-private preferences for Study Explorer discovery.

The preference file is separate from StudyHistory. In particular, changing a
preference never rewrites favorites or recent study variables.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

PREFERENCES_VERSION: Final[int] = 1
DiscoveryMode = Literal["browse", "guided"]


@dataclass(frozen=True)
class DiscoveryPreferences:
    """The only values that can be stored for discovery."""

    game: str | None = None
    tournament: bool | None = None
    mode: DiscoveryMode = "browse"


@dataclass(frozen=True)
class PreferenceRestore:
    """Restored choices and stable reason codes for explaining fallbacks."""

    preferences: DiscoveryPreferences
    reasons: tuple[str, ...] = ()


class StudyDiscoveryPreferences:
    """Read and atomically write an allowlisted profile preference file.

    Supply the installed registry games and formats when constructing this
    object. Optional per-game formats prevent restoring an unsupported pair.
    An unreadable, malformed or newer file is never overwritten.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        games: Iterable[str],
        formats: Iterable[bool] = (False, True),
        guided_available: bool = True,
        game_formats: Mapping[str, Iterable[bool]] | None = None,
    ) -> None:
        self.path = Path(path)
        self.games = frozenset(games)
        self.formats = frozenset(formats)
        self.guided_available = guided_available
        self.game_formats = {game: frozenset(values) for game, values in (game_formats or {}).items()}

    def _read(self) -> tuple[dict | None, str | None]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None, None
        except (UnicodeError, json.JSONDecodeError):
            return None, "invalid-file"
        except OSError:
            return None, "unreadable"
        if not isinstance(raw, dict) or type(raw.get("version")) is not int:
            return None, "invalid-file"
        if raw["version"] > PREFERENCES_VERSION:
            return None, "future-version"
        if raw["version"] != PREFERENCES_VERSION:
            return None, "invalid-file"
        if set(raw) - {"version", "game", "tournament", "mode"}:
            return None, "invalid-file"
        if (
            raw.get("game") is not None and not isinstance(raw["game"], str)
            or raw.get("tournament") is not None and type(raw["tournament"]) is not bool
            or raw.get("mode", "browse") not in ("browse", "guided")
        ):
            return None, "invalid-file"
        return raw, None

    def load(self) -> PreferenceRestore:
        """Restore only supported choices without opening a study or querying data."""
        raw, error = self._read()
        if error:
            return PreferenceRestore(DiscoveryPreferences(), (error,))
        if raw is None:
            return PreferenceRestore(DiscoveryPreferences())
        game = raw.get("game")
        tournament = raw.get("tournament")
        mode = raw.get("mode", "browse")
        reasons = []
        if game is not None and game not in self.games:
            game = None
            reasons.append("game-unavailable")
        if tournament is not None and (
            tournament not in self.formats
            or game in self.game_formats and tournament not in self.game_formats[game]
        ):
            tournament = None
            reasons.append("format-unavailable")
        if mode == "guided" and not self.guided_available:
            mode = "browse"
            reasons.append("guided-unavailable")
        return PreferenceRestore(DiscoveryPreferences(game, tournament, mode), tuple(reasons))

    def save(self, preferences: DiscoveryPreferences) -> bool:
        """Save valid choices, returning False if storage must be preserved or fails.

        Invalid caller values raise ValueError, so a private or unsupported
        value cannot accidentally become a persisted discovery preference.
        """
        if (
            preferences.game is not None and preferences.game not in self.games
            or preferences.tournament is not None and type(preferences.tournament) is not bool
            or preferences.tournament is not None and preferences.tournament not in self.formats
            or preferences.game in self.game_formats
            and preferences.tournament is not None
            and preferences.tournament not in self.game_formats[preferences.game]
            or preferences.mode not in ("browse", "guided")
            or preferences.mode == "guided" and not self.guided_available
        ):
            raise ValueError("Unsupported discovery preferences")
        _, error = self._read()
        if error:
            return False
        payload = {
            "version": PREFERENCES_VERSION,
            "game": preferences.game,
            "tournament": preferences.tournament,
            "mode": preferences.mode,
        }
        temporary = None
        try:
            # Replacing a read-only file can otherwise succeed when its directory
            # is writable. Preserve read-only profiles even in that case.
            writable = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
            for candidate in (self.path, self.path.parent):
                if candidate.exists() and (not candidate.stat().st_mode & writable or not os.access(candidate, os.W_OK)):
                    return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, prefix=self.path.name + ".", delete=False
            ) as output:
                temporary = Path(output.name)
                json.dump(payload, output, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(self.path)
        except OSError:
            return False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return True

    def reset(self) -> bool:
        """Reset discovery independently of favorites and recent studies."""
        return self.save(DiscoveryPreferences())
