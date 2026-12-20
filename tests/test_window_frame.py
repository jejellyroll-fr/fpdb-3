"""The native frame that lets the main window snap on Windows (#1378)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy.window_frame import Box, client_box, draws_own_title_bar

ROOT = Path(__file__).resolve().parents[1]
WORK_AREA = Box(0, 0, 1920, 1040)
FRAME = (8, 31, 8, 8)  # left, top, right, bottom of a Windows 10 window at 100 %


@pytest.mark.parametrize(("platform", "drawn"), [("win32", False), ("darwin", False), ("linux", True)])
def test_only_linux_draws_its_own_title_bar(platform, drawn) -> None:
    assert draws_own_title_bar(platform) is drawn


def test_a_window_as_large_as_the_screen_leaves_room_for_its_frame() -> None:
    box = client_box(WORK_AREA, FRAME, (1920, 1040))

    assert box == Box(8, 31, 1904, 1001)
    assert box.x + box.width + FRAME[2] == WORK_AREA.width
    assert box.y + box.height + FRAME[3] == WORK_AREA.height


def test_a_task_bar_on_the_left_or_the_top_is_left_clear() -> None:
    assert client_box(Box(60, 40, 1860, 1040), FRAME, (1920, 1080)) == Box(68, 71, 1844, 1001)


def test_a_window_that_fits_keeps_its_size() -> None:
    assert client_box(WORK_AREA, FRAME, (1200, 800))[2:] == (1200, 800)


#: Builds the two kinds of window on the real Windows desktop and reads their native style.
NATIVE_PROBE = """
import ctypes, json
from PySide6.QtWidgets import QApplication, QMainWindow
from fpdb_3_legacy import window_frame

app = QApplication([])
style_of = ctypes.windll.user32.GetWindowLongW
area = app.primaryScreen().availableGeometry()
seen = {"platform": app.platformName(), "area": [area.x(), area.y(), area.width(), area.height()]}
for name, platform in (("native", "win32"), ("frameless", "linux")):
    window = QMainWindow()
    window_frame.apply_frame(window, platform)
    window.resize(area.size())
    window_frame.open_inside_the_screen(window, platform=platform)
    window.show()
    app.processEvents()
    outer = window.frameGeometry()
    seen[name] = {
        "style": style_of(int(window.winId()), -16) & 0xFFFFFFFF,
        "outer": [outer.x(), outer.y(), outer.width(), outer.height()],
        "maximized": window.isMaximized(),
    }
    window.close()
print(json.dumps(seen))
"""


@pytest.mark.skipif(sys.platform != "win32", reason="reads the native style of a Windows window")
def test_windows_gives_the_window_the_styles_that_snapping_needs() -> None:
    sizing_border, caption, maximize_box = 0x00040000, 0x00C00000, 0x00010000
    env = {**os.environ, "QT_QPA_PLATFORM": "windows", "PYTHONPATH": str(ROOT)}
    command = [sys.executable, "-c", NATIVE_PROBE]
    done = subprocess.run(  # nosec B603 - fixed argv, no shell  # nosemgrep
        command, env=env, cwd=ROOT, capture_output=True, text=True, timeout=90, check=False
    )
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert seen["platform"] == "windows"

    native = seen["native"]
    for style in (sizing_border, caption, maximize_box):
        assert native["style"] & style == style, seen
    assert not seen["frameless"]["style"] & sizing_border, "a frameless window cannot snap: the reason for this change"

    # The whole window, its frame included, opens on the screen and is not maximized.
    (x, y, width, height), (left, top, wide, high) = native["outer"], seen["area"]
    assert not native["maximized"]
    assert x >= left and y >= top, seen
    assert x + width <= left + wide and y + height <= top + high, seen
