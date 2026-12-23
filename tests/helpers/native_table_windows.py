"""Open real windows titled like poker tables and record what the table detector sees.

Run as a script by ``tests/test_native_table_detection.py``, in a process of its
own: it needs the system's real Qt platform plugin, where the suite uses the
offscreen one. It prints one JSON object and judges nothing.

The windows belong to the process that looks for them. macOS shows a window's
title to its own process, and to others only with Screen Recording permission,
which a CI runner has no one to grant.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import astuple
from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QWidget

from fpdb.infrastructure.platform import get_table_detector

#: The title of the first table starts the title of the second, as tables 1 and 10 do.
FIRST, SECOND = "FPDB probe table 1", "FPDB probe table 10"
STAKES = " - Hold'em No Limit 0,50€/1€"
SIZE = (480, 340)
MOVED = (70, 50)
GROWN = (120, 80)
#: Window managers and compositors answer late, and animate.
DEADLINE = 8.0


def pump(seconds: float = 0.05) -> None:
    """Let Qt and the window system exchange events."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def settled(read: Callable[[], Any], unlike: Any = None) -> Any:
    """What ``read`` returns once it has stopped changing, away from ``unlike``; the last value at the deadline."""
    end = time.monotonic() + DEADLINE
    value, seen = read(), 0
    while time.monotonic() < end:
        pump()
        latest = read()
        seen = seen + 1 if latest == value and latest != unlike else 0
        value = latest
        if seen >= 6:
            break
    return value


def open_table(name: str, x: int, y: int) -> QWidget:
    window = QWidget()
    window.setWindowTitle(name + STAKES)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.resize(*SIZE)
    window.move(x, y)
    window.show()
    return window


def screen_locked() -> bool:
    """macOS shrinks the desktop behind a locked screen and leaves closed windows listed."""
    if sys.platform != "darwin":
        return False
    from Quartz import CGSessionCopyCurrentDictionary

    return bool((CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    detector = get_table_detector()

    def find(name: str) -> list[int]:
        # No fallback: AppleScript would answer for Quartz, after a permission prompt.
        return [int(table.window_id) for table in detector.find_tables(f"^{name} - ", allow_fallback=False)]

    def geometry(window_id: int) -> list[int] | None:
        found = detector.get_window_geometry(window_id)
        return None if found is None else list(astuple(found))

    first, second = open_table(FIRST, 120, 120), open_table(SECOND, 220, 180)
    seen: dict[str, Any] = {
        "platform": app.platformName(),
        "locked": screen_locked(),
        # Quartz measures in points, as Qt does; Win32 and X11 in pixels.
        "scale": 1.0 if sys.platform == "darwin" else first.devicePixelRatioF(),
        "first": settled(lambda: find(FIRST), unlike=[]),
        "second": settled(lambda: find(SECOND), unlike=[]),
        # On macOS winId() is a view, not the window's number.
        "own": None if sys.platform == "darwin" else [int(first.winId()), int(second.winId())],
    }
    if len(seen["first"]) != 1 or len(seen["second"]) != 1:
        print(json.dumps(seen))
        return 0
    table, other = seen["first"][0], seen["second"][0]

    pump(1.0)  # let the system finish opening them
    seen["title"] = detector.get_window_title(table)
    seen["visible"] = detector.is_window_visible(table)
    seen["opened"] = settled(lambda: geometry(table))
    seen["other_opened"] = settled(lambda: geometry(other))

    first.move(first.pos() + QPoint(*MOVED))
    seen["moved"] = settled(lambda: geometry(table), unlike=seen["opened"])
    first.resize(SIZE[0] + GROWN[0], SIZE[1] + GROWN[1])
    seen["grown"] = settled(lambda: geometry(table), unlike=seen["moved"])
    seen["other_after"] = geometry(other)

    first.showMinimized()
    pump(1.0)
    seen["minimized_visible"] = settled(lambda: detector.is_window_visible(table))
    seen["minimized_ids"] = settled(lambda: find(FIRST))
    first.showNormal()
    seen["restored_visible"] = settled(lambda: detector.is_window_visible(table), unlike=False)
    seen["restored"] = settled(lambda: geometry(table))
    seen["restored_ids"] = settled(lambda: find(FIRST), unlike=[])

    first.close()
    seen["closed_ids"] = settled(lambda: find(FIRST), unlike=[table])
    seen["closed_visible"] = settled(lambda: detector.is_window_visible(table), unlike=True)
    seen["other_open"] = find(SECOND)

    again = open_table(FIRST, 160, 160)
    seen["reopened"] = settled(lambda: find(FIRST), unlike=[])
    again.close()
    second.close()
    pump()
    print(json.dumps(seen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
