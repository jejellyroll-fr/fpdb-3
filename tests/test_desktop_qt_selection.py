"""The Windows and macOS Qt step of ci.yml runs its tests, and says so when it does not (#1530).

The step runs a selection by name. These tests hold the two ways it could go quiet: a
step that no longer runs, and a run in which tests vanished or were skipped, which
pytest reports as a success.
"""

from __future__ import annotations

import os
import re
import subprocess  # nosec B404 - fixed argument list below; no shell is used
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers import desktop_qt_selection as selection

ROOT = Path(__file__).resolve().parents[1]
COMMAND = "python -m tests.helpers.desktop_qt_selection"
CHOSEN = ["tests/qt/test_a.py", "tests/qt/test_b.py::test_b"]


def test_ci_runs_the_selection_on_windows_and_macos_whatever_the_suites_did() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    steps = workflow.split("\n      - ")
    (place,) = [number for number, step in enumerate(steps) if COMMAND in step]
    step = steps[place]

    assert "if: ${{ !cancelled() && runner.os != 'Linux' }}" in step
    assert "continue-on-error" not in step
    assert int(re.search(r"timeout-minutes: (\d+)", step)[1]) <= 15
    assert "QT_QPA_PLATFORM: offscreen" in step
    # A modal .exec() never returns: the test is stopped, and named, before the step is.
    assert "--timeout=120 --timeout-method=thread" in step
    suites = [number for number, other in enumerate(steps) if "python -m pytest" in other and "not perf" in other]
    assert suites and place > max(suites)


def test_every_entry_of_the_selection_names_a_qt_test() -> None:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)}
    command = [sys.executable, "-m", "tests.helpers.desktop_qt_selection", "--collect-only", "-q"]
    done = subprocess.run(  # nosec B603 - fixed argv, no shell  # nosemgrep
        command, env=env, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=110, check=False
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr


def _after(*reports: tuple[str, str, str]) -> list[str]:
    """What is wrong with a run that made these reports: a test, its phase and its outcome."""
    witness = selection.Witness()
    for test, when, outcome in reports:
        witness.pytest_runtest_logreport(
            SimpleNamespace(nodeid=test, when=when, passed=outcome == "passed", skipped=outcome == "skipped")
        )
    return witness.problems(CHOSEN)


A, B = ("tests/qt/test_a.py::TestA::test_one", "call", "passed"), ("tests/qt/test_b.py::test_b[1]", "call", "passed")


def test_a_run_with_a_pass_for_every_entry_is_evidence() -> None:
    assert _after(A, B) == []


@pytest.mark.parametrize(
    ("reports", "problem"),
    [
        ((A,), "no test passed: tests/qt/test_b.py::test_b"),
        ((A, ("tests/qt/test_b.py::test_b[1]", "call", "failed")), "no test passed: tests/qt/test_b.py::test_b"),
        # Its fixture was set up: that is not the test.
        ((A, ("tests/qt/test_b.py::test_b[1]", "setup", "passed")), "no test passed: tests/qt/test_b.py::test_b"),
        # Another test whose name only starts the same way.
        ((A, ("tests/qt/test_b.py::test_better", "call", "passed")), "no test passed: tests/qt/test_b.py::test_b"),
        ((A, B, ("tests/qt/test_a.py::test_two", "setup", "skipped")), "skipped: tests/qt/test_a.py::test_two"),
    ],
)
def test_a_missing_or_skipped_test_is_a_problem(reports: tuple[tuple[str, str, str], ...], problem: str) -> None:
    assert _after(*reports) == [problem]


def test_a_module_skipped_while_it_is_imported_is_a_problem() -> None:
    witness = selection.Witness()
    witness.ran = {A[0], B[0]}
    witness.pytest_collectreport(SimpleNamespace(nodeid="tests/qt/test_a.py", skipped=True))

    assert witness.problems(CHOSEN) == ["skipped: tests/qt/test_a.py"]
