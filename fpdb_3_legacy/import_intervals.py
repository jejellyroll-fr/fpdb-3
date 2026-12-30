"""Auto Import polling intervals, in seconds."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MAX_INTERVAL = 86400
DEFAULT_INTERVAL = 10


def valid_interval(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("Interval must be an integer between 1 and 86400 seconds")
    try:
        number = int(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError("Interval must be an integer between 1 and 86400 seconds") from exc
    if not 1 <= number <= MAX_INTERVAL:
        raise ValueError("Interval must be an integer between 1 and 86400 seconds")
    return number


@dataclass(frozen=True)
class ImportIntervals:
    live: int
    background: int

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> ImportIntervals:
        try:
            live = valid_interval(settings.get("interval", DEFAULT_INTERVAL))
        except ValueError:
            live = DEFAULT_INTERVAL
        background = settings.get("backgroundInterval")
        try:
            background = valid_interval(background) if background not in (None, "") else live
        except ValueError:
            background = live
        return cls(live, background)

    def effective(self, hud_running: bool, override: int | None = None) -> int:
        if override is not None:
            return valid_interval(override)
        return self.live if hud_running else self.background


@dataclass
class ImportPollClock:
    """Track cycle starts using monotonic time across HUD state changes."""

    last_started: float

    def due(self, now: float, interval: int) -> bool:
        return now - self.last_started >= interval

    def mark_started(self, now: float) -> None:
        self.last_started = now
