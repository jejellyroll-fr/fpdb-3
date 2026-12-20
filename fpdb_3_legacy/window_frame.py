"""Who draws the frame of the main window, and where the window opens (#1378).

On Linux fpdb draws its own title bar over a frameless window, and on macOS the
system always drew the frame. On Windows the window used to be frameless too, and
that is what kept it from snapping: Windows snaps and resizes a window by its
sizing border (``WS_THICKFRAME``), and Qt leaves that style out of a frameless
window. Moving it through ``QWindow.startSystemMove()`` does not add the style, so
the native frame is what brings snapping, edge resizing, the system menu and a
double-click on the title bar back together.
"""

from __future__ import annotations

import sys
from typing import NamedTuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

__all__ = ["Box", "apply_frame", "client_box", "draws_own_title_bar", "open_inside_the_screen"]


class Box(NamedTuple):
    """A rectangle in logical pixels: where it starts and how large it is."""

    x: int
    y: int
    width: int
    height: int


def draws_own_title_bar(platform: str = sys.platform) -> bool:
    """Whether the main window is frameless and carries fpdb's own title bar."""
    return platform not in ("darwin", "win32")


def apply_frame(window: QWidget, platform: str = sys.platform) -> None:
    """Take the native frame off where fpdb draws its own, and leave it elsewhere."""
    if draws_own_title_bar(platform):
        window.setWindowFlags(Qt.WindowType.FramelessWindowHint)


def client_box(available: Box, margins: tuple[int, int, int, int], wanted: tuple[int, int]) -> Box:
    """Where the contents go so that the contents *and* the frame fit in ``available``.

    ``margins`` are the frame's left, top, right and bottom. A widget's size leaves
    its frame out, so a window given the whole screen had its title bar and borders
    past the edges of it. The contents keep the ``wanted`` size when there is room.
    """
    left, top, right, bottom = margins
    return Box(
        available.x + left,
        available.y + top,
        max(min(wanted[0], available.width - left - right), 1),
        max(min(wanted[1], available.height - top - bottom), 1),
    )


def open_inside_the_screen(window: QWidget, *, placed: bool = False, platform: str = sys.platform) -> None:
    """On Windows, shrink the window, not shown yet, so its native frame stays on the screen.

    A window the user ``placed`` (``--xloc`` / ``--yloc``) keeps its position, and
    only its size is bounded.
    """
    if platform != "win32":
        return
    window.winId()  # the frame's margins are known once the native window exists
    handle = window.windowHandle()
    screen = QApplication.primaryScreen()
    if handle is None or screen is None:
        return
    area, frame = screen.availableGeometry(), handle.frameMargins()
    box = client_box(
        Box(area.x(), area.y(), area.width(), area.height()),
        (frame.left(), frame.top(), frame.right(), frame.bottom()),
        (window.width(), window.height()),
    )
    if placed:
        window.resize(box.width, box.height)
    else:
        window.setGeometry(*box)
