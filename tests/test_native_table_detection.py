"""The table detector against real windows, on each system's own window server.

The ``test_*_table_detector.py`` files replace Win32, Quartz and X11 with fakes:
they hold the logic on every system, and cannot tell when the real API answers
otherwise. This one opens two windows and follows them.

It runs where ``FPDB_NATIVE_WINDOWS`` is set, which ci.yml does in a step of its
own on each system, so that running the suite does not open windows on a
developer's desktop. Once asked for, a missing display fails; it does not skip.

What is expected of the record is in the ``check_*`` functions, which are also
given records of a detector or a window system gone wrong, on every run.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess  # nosec B404 - fixed argument list below; no shell is used
import sys
from collections.abc import Callable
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
    pin = next(
        line for line in (ROOT / "pyproject.toml").read_text(encoding="utf-8").splitlines() if "xcffib==" in line
    )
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


def check_told_apart(seen: dict[str, Any]) -> None:
    assert seen["first"] != seen["second"]
    assert seen["own"] == seen["first"] + seen["second"]
    assert seen["title"] == probe.FIRST + probe.STAKES
    assert seen["visible"] is True


def check_followed(seen: dict[str, Any]) -> None:
    assert seen["opened"][2] >= probe.SIZE[0] * seen["scale"] - 2
    assert seen["opened"][3] >= probe.SIZE[1] * seen["scale"] - 2
    _assert_changed_by(seen, "opened", "moved", (*probe.MOVED, 0, 0))
    _assert_changed_by(seen, "moved", "grown", (0, 0, *probe.GROWN))
    assert seen["other_after"] == seen["other_opened"], "the other table did not move"


def check_minimized(seen: dict[str, Any]) -> None:
    # Without this, a window that never left the screen passes for a minimized one on Windows.
    assert seen["minimized_state"] == "minimized"
    # Win32 calls a minimized window visible, X11 unmaps it, Quartz takes it off the screen's list.
    assert seen["minimized_visible"] is (seen["system"] == "win32")
    # A window manager and Win32 still list it; Quartz is asked for on-screen windows only.
    assert seen["minimized_ids"] == ([] if seen["system"] == "darwin" else seen["first"])


def check_restored(seen: dict[str, Any]) -> None:
    assert seen["restored_state"] == "open"
    assert seen["restored_visible"] is True
    assert seen["restored_ids"] == seen["first"]
    _assert_changed_by(seen, "grown", "restored", (0, 0, 0, 0))


def check_closed(seen: dict[str, Any]) -> None:
    assert seen["closed_state"] == "gone"
    assert seen["closed_ids"] == []
    assert seen["closed_visible"] is False
    assert seen["other_open"] == seen["second"], "closing one table leaves the other"


def check_reopened(seen: dict[str, Any]) -> None:
    # Not that the number is a new one: a window system may use the old one again.
    assert seen["reopened"] == [seen["reopened_own"]]
    assert seen["reopened"] != seen["second"]
    assert seen["reopened_title"] == probe.FIRST + probe.STAKES
    assert seen["reopened_visible"] is True
    shift = [new - old for old, new in zip(probe.OPENED_AT, probe.REOPENED_AT, strict=True)]
    _assert_changed_by(seen, "opened", "reopened_geometry", (shift[0], shift[1], 0, 0))
    assert seen["other_last"] == {"ids": seen["second"], "geometry": seen["other_opened"]}


CHECKS = (check_told_apart, check_followed, check_minimized, check_restored, check_closed, check_reopened)


@opens_windows
@pytest.mark.parametrize("check", CHECKS, ids=lambda check: check.__name__)
def test_the_detector_follows_real_windows(seen: dict[str, Any], check: Callable[[dict[str, Any]], None]) -> None:
    check(seen)


def _record(system: str) -> dict[str, Any]:
    """What a sound detector sees on ``system``."""
    title = probe.FIRST + probe.STAKES
    other = [220, 180, 480, 368]
    return {
        "system": system,
        "scale": 1.0,
        "first": [11],
        "second": [12],
        "own": [11, 12],
        "title": title,
        "visible": True,
        "opened": [120, 120, 480, 368],
        "other_opened": other,
        "moved": [190, 170, 480, 368],
        "grown": [190, 170, 600, 448],
        "other_after": other,
        "minimized_state": "minimized",
        "minimized_visible": system == "win32",
        "minimized_ids": [] if system == "darwin" else [11],
        "restored_state": "open",
        "restored_visible": True,
        "restored": [190, 170, 600, 448],
        "restored_ids": [11],
        "closed_state": "gone",
        "closed_ids": [],
        "closed_visible": False,
        "other_open": [12],
        "reopened": [13],
        "reopened_own": 13,
        "reopened_title": title,
        "reopened_visible": True,
        "reopened_geometry": [160, 160, 480, 368],
        "other_last": {"ids": [12], "geometry": other},
    }


@pytest.mark.parametrize("system", ["linux", "darwin", "win32"])
def test_a_sound_record_passes_every_check(system: str) -> None:
    for check in CHECKS:
        check(_record(system))
    reused = {**_record(system), "reopened": [11], "reopened_own": 11}
    check_reopened(reused)


@pytest.mark.parametrize(
    ("check", "wrong"),
    [
        # Everything else in these records is what Windows gives for a window that is minimized.
        pytest.param(check_minimized, {"minimized_state": "open"}, id="showMinimized did nothing"),
        pytest.param(check_minimized, {"minimized_visible": False}, id="minimized table taken for closed"),
        pytest.param(check_restored, {"restored_state": "minimized"}, id="showNormal did nothing"),
        pytest.param(check_closed, {"closed_state": "open"}, id="close did nothing"),
        pytest.param(check_closed, {"closed_visible": True}, id="closed table still visible"),
        pytest.param(check_reopened, {"reopened": [12]}, id="second table given for the reopened one"),
        pytest.param(check_reopened, {"reopened": [12], "reopened_own": 12}, id="same number as the second table"),
        pytest.param(check_reopened, {"reopened_geometry": [220, 180, 480, 368]}, id="geometry of the second table"),
        pytest.param(check_reopened, {"reopened_visible": False}, id="reopened table not visible"),
        pytest.param(check_reopened, {"other_last": {"ids": [], "geometry": None}}, id="second table lost"),
    ],
)
def test_a_wrong_record_is_refused(check: Callable[[dict[str, Any]], None], wrong: dict[str, Any]) -> None:
    record = copy.deepcopy(_record("win32"))
    with pytest.raises(AssertionError):
        check({**record, **wrong})
