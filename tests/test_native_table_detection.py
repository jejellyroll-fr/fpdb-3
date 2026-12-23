"""The table detector against real windows, on each system's own window server.

The ``test_*_table_detector.py`` files replace Win32, Quartz and X11 with fakes:
they hold the logic on every system, and cannot tell when the real API answers
otherwise. This one opens two windows and follows them.

It runs where ``FPDB_NATIVE_WINDOWS`` is set, which ci.yml does in a step of its
own on each system, so that running the suite does not open windows on a
developer's desktop. Once asked for, a missing display fails; it does not skip.
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - fixed argument list below; no shell is used
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.helpers import native_table_windows as probe

ROOT = Path(__file__).resolve().parents[1]
QT_PLATFORM = {"win32": "windows", "darwin": "cocoa"}.get(sys.platform, "xcb")

opens_windows = pytest.mark.skipif(
    not os.environ.get("FPDB_NATIVE_WINDOWS"), reason="opens real windows; set FPDB_NATIVE_WINDOWS=1"
)


def test_ci_asks_for_the_real_windows_on_every_system() -> None:
    """Otherwise the tests below would skip everywhere, and say nothing."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    steps = [step for step in workflow.split("\n      - ") if "tests/test_native_table_detection.py" in step]

    assert ["!cancelled() && runner.os == 'Linux'" in step for step in steps] == [True, False]
    assert "!cancelled() && runner.os != 'Linux'" in steps[1]
    assert all('FPDB_NATIVE_WINDOWS: "1"' in step for step in steps)
    # The version the Linux application installs, not another one.
    pin = next(line for line in (ROOT / "pyproject.toml").read_text(encoding="utf-8").splitlines() if "xcffib==" in line)
    assert pin.split('"')[1] in steps[0]


@pytest.fixture(scope="module")
def seen() -> dict[str, Any]:
    env = {**os.environ, "QT_QPA_PLATFORM": QT_PLATFORM, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
    command = [sys.executable, "-m", "tests.helpers.native_table_windows"]
    done = subprocess.run(  # nosec B603 - fixed argv, no shell  # nosemgrep
        command, env=env, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=150, check=False
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["platform"] == QT_PLATFORM
    assert not result["locked"], "unlock the screen: macOS reports other sizes and positions behind it"
    assert len(result["first"]) == 1 and len(result["second"]) == 1, (result, done.stderr)
    return result


def _assert_changed_by(seen: dict[str, Any], before: str, after: str, change: tuple[int, int, int, int]) -> None:
    """Differences only: whether the frame counts as part of the window depends on the system."""
    actual = [new - old for old, new in zip(seen[before], seen[after], strict=True)]
    assert actual == pytest.approx([part * seen["scale"] for part in change], abs=2), seen


@opens_windows
def test_tables_with_close_titles_are_told_apart(seen: dict[str, Any]) -> None:
    assert seen["first"] != seen["second"]
    assert seen["own"] in (None, seen["first"] + seen["second"])
    assert seen["title"] == probe.FIRST + probe.STAKES
    assert seen["visible"] is True


@opens_windows
def test_the_geometry_follows_a_move_and_a_resize(seen: dict[str, Any]) -> None:
    assert seen["opened"][2] >= probe.SIZE[0] * seen["scale"] - 2
    assert seen["opened"][3] >= probe.SIZE[1] * seen["scale"] - 2
    _assert_changed_by(seen, "opened", "moved", (*probe.MOVED, 0, 0))
    _assert_changed_by(seen, "moved", "grown", (0, 0, *probe.GROWN))
    assert seen["other_after"] == seen["other_opened"], "the other table did not move"


@opens_windows
def test_a_minimized_table_is_reported_as_its_system_reports_it(seen: dict[str, Any]) -> None:
    # Win32 calls a minimized window visible, X11 unmaps it, Quartz takes it off the screen's list.
    assert seen["minimized_visible"] is (sys.platform == "win32")
    # A window manager and Win32 still list it; Quartz is asked for on-screen windows only.
    assert seen["minimized_ids"] == ([] if sys.platform == "darwin" else seen["first"])


@opens_windows
def test_a_restored_table_is_the_same_window_in_the_same_place(seen: dict[str, Any]) -> None:
    assert seen["restored_visible"] is True
    assert seen["restored_ids"] == seen["first"]
    _assert_changed_by(seen, "grown", "restored", (0, 0, 0, 0))


@opens_windows
def test_a_closed_table_is_gone_and_can_be_opened_again(seen: dict[str, Any]) -> None:
    assert seen["closed_ids"] == []
    assert seen["closed_visible"] is False
    assert seen["other_open"] == seen["second"], "closing one table leaves the other"
    assert len(seen["reopened"]) == 1
