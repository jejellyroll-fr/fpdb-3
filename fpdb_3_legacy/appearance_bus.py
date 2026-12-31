"""Tells the open views that the card and table settings changed (#1820).

The ``Configure → Cards and table`` preferences publish one
:class:`~fpdb_3_legacy.appearance_settings.AppearanceChange` per Apply. Each open
Replayer, Hand Viewer and hand preview subscribes with a bound method, which Qt
disconnects when the view is destroyed, and redraws itself once with the new
cards or felt while keeping its hand, frame, filters, selection and playback.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from fpdb_3_legacy.appearance_settings import AppearanceChange


class AppearanceBus(QObject):
    """The process-wide channel of appearance changes."""

    changed = Signal(object)  # AppearanceChange


_BUS: AppearanceBus | None = None


def bus() -> AppearanceBus:
    """The single bus of this process, created on first use."""
    global _BUS  # noqa: PLW0603  # one channel per process, created lazily after the QApplication
    if _BUS is None:
        _BUS = AppearanceBus()
    return _BUS


def subscribe(callback: Callable[[AppearanceChange], None]) -> None:
    """Call ``callback`` with each change. Pass a bound method of a QObject so it goes with its view."""
    bus().changed.connect(callback)


def publish(change: AppearanceChange) -> None:
    """Tell every open view about ``change``."""
    bus().changed.emit(change)
