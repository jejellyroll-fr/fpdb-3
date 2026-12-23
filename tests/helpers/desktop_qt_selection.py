"""The Qt tests that also run on Windows and macOS, and the check that they really did.

The whole Qt suite runs on Linux only. ci.yml runs this module on the two other
systems, for what a system can change under the same code: the fonts and the style
that size a control, the SVG renderer behind the cards, the keys a list keeps for
itself. Anything after the module's name goes to pytest::

    python -m tests.helpers.desktop_qt_selection --timeout=120 --timeout-method=thread

A test skipped here has not been run at all on that system, and pytest calls that a
success. So does this module only when every entry below had a test that passed, and
none that was skipped.

Offscreen rather than each system's own plugin: a real window is cut to the screen it
opens on, and the runner's is smaller than windows these tests open. But offscreen
finds no font on Windows by itself. Text is then measured as empty boxes, twice as wide
as the real thing, so the system's fonts are given to it.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Sequence
from typing import Any

import pytest

_EVERY_FACE = "tests/unit_legacy/test_deck_pixmaps.py::TestRealArtworkAtEveryTarget::test_every_face_matches_its_aspect_fitted_source"

#: What must hold on every desktop, and the files or tests that hold it.
SELECTION: dict[str, tuple[str, ...]] = {
    "widget geometry": (
        "tests/qt/test_responsive_layout.py",
        "tests/qt/test_filter_sidebar_layout_regression.py",
    ),
    "replayer at half-screen width": ("tests/qt/test_replayer_control_rows_fit.py",),
    "change of game beside the viewer": (
        "tests/qt/test_replayer_game_change.py",
        "tests/qt/test_replayer_autoplay.py::test_the_row_of_the_replayed_hand_is_selected_and_shown",
        "tests/qt/test_replayer_autoplay.py::test_the_replayer_gets_the_hands_as_the_table_shows_them",
    ),
    # One four-colour deck at the smallest and the replayer's size. Every deck at every
    # size is for Linux, and certifying the packs on each system is #1190.
    "decks and four-colour cards": (
        "tests/qt/test_card_pixmaps.py",
        "tests/unit_legacy/test_deck_hidpi.py::TestPhysicalResolution",
        f"{_EVERY_FACE}[1.0-30-42-simple_4color]",
        f"{_EVERY_FACE}[2.0-70-90-simple_4color]",
    ),
    "five and six card hands": ("tests/qt/test_replayer_wide_hands.py",),
    "several boards": (
        "tests/qt/test_replayer_shared_geometry.py::test_two_boards_leave_every_amount_by_its_owner",
        "tests/qt/test_replayer_certification_render.py",
        "tests/test_hud_multi_board_import.py",
    ),
    "keyboard shortcuts": (
        "tests/qt/test_replayer_action_history.py",
        "tests/qt/test_replayer_autoplay.py::test_number_keys_set_the_speed",
        "tests/qt/test_replayer_autoplay.py::test_arrow_keys_work_with_the_focus_on_a_child_widget",
        "tests/qt/test_help_reader.py::test_escape_closes_the_guide_and_returns_the_keyboard",
        "tests/qt/test_help_reader.py::test_page_down_and_home_scroll_the_guide_from_the_keyboard",
        "tests/qt/test_hud_editor_design.py::test_ctrl_z_undoes_the_last_change",
    ),
}


def entries() -> list[str]:
    return [entry for chosen in SELECTION.values() for entry in chosen]


def _belongs(test: str, entry: str) -> bool:
    return test == entry or test.startswith((f"{entry}::", f"{entry}["))


class Witness:
    """A pytest plugin that keeps which tests passed and which were skipped."""

    def __init__(self) -> None:
        self.ran: set[str] = set()
        self.skipped: set[str] = set()

    def pytest_collection_finish(self, session: Any) -> None:
        if session.config.option.collectonly:  # nothing will run: having been found is all there is to see
            self.ran.update(item.nodeid for item in session.items)

    def pytest_collectreport(self, report: Any) -> None:
        if report.skipped:
            self.skipped.add(report.nodeid)

    def pytest_runtest_logreport(self, report: Any) -> None:
        if report.skipped:  # an expected failure is reported as skipped too
            self.skipped.add(report.nodeid)
        elif report.when == "call" and report.passed:
            self.ran.add(report.nodeid)

    def problems(self, chosen: Iterable[str]) -> list[str]:
        """What keeps the run from being evidence, one line each."""
        missing = [entry for entry in chosen if not any(_belongs(test, entry) for test in self.ran)]
        return [f"no test passed: {entry}" for entry in missing] + [f"skipped: {test}" for test in sorted(self.skipped)]


def main(arguments: Sequence[str] = ()) -> int:
    if sys.platform == "win32":
        os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
    witness = Witness()
    status = int(pytest.main(["-m", "qt and not perf", *arguments, *entries()], plugins=[witness]))
    if status not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        return status  # nothing ran, a renamed test for one: pytest has said why
    problems = witness.problems(entries())
    for problem in problems:
        print(f"desktop Qt selection: {problem}", file=sys.stderr)
    return status or int(bool(problems))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
