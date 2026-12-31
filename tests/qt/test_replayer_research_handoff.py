"""From a replayed decision to Research and back (#987), on real Qt.

Two replay windows on the same session, opened on different hands, have two
different cutoffs. Each opens a Research window of its own; each Research window
keeps its replay's population and cutoff whatever the reader then does, and
sends the reader back to its own replay, hand and frame -- even after that
replay moved to another hand.
"""

from __future__ import annotations

import shutil
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from fpdb_3_legacy import research_browser as rb
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser
from fpdb_3_legacy.replay_context import KIND_DECISION, PHASE_PRE_ACTION
from fpdb_3_legacy.replay_research_handoff import CUTOFF_FILTER
from tests.qt.test_replayer_hud import home, imported  # noqa: F401  # pylint: disable=unused-import  # fixtures

pytestmark = pytest.mark.qt

TIMEOUT_MS = 10000


@pytest.fixture
def config(legacy_config, home):  # noqa: F811  # pylint: disable=unused-argument,redefined-outer-name
    return legacy_config


@pytest.fixture
def database(config, imported):  # noqa: F811  # pylint: disable=redefined-outer-name
    from fpdb_3_legacy.Database import Database

    shutil.copy(imported, config.get_db_parameters()["db-databaseName"])
    db = Database(config)
    yield db
    db.disconnect()


@pytest.fixture
def hands(database) -> list[int]:  # pylint: disable=redefined-outer-name
    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY startTime, id")
    return [int(row[0]) for row in cursor.fetchall()]


@pytest.fixture
def open_replayer(qtbot, config, database, hands, monkeypatch):  # pylint: disable=redefined-outer-name
    """Replay windows on the session, past the Session Guard."""
    monkeypatch.setattr(GuiReplayer, "_hud_guard_reason", lambda _self: "")
    windows: list[GuiReplayer] = []

    def make(index: int) -> GuiReplayer:
        window = GuiReplayer(config, database.sql, MagicMock(), list(hands), db=database)
        window.resize(1400, 900)
        qtbot.addWidget(window)
        window.show()
        window.play_hand(index)
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.close()


def decision_frame(replayer: GuiReplayer, nth: int = 0) -> int:
    """The ``nth`` frame of the hand on screen that waits for a betting decision."""
    found = [
        index
        for index in range(replayer.stateSlider.maximum() + 1)
        if (context := replayer.replay_context(index)) is not None
        and context.phase == PHASE_PRE_ACTION
        and context.next_action is not None
        and context.next_action.kind == KIND_DECISION
    ]
    return found[min(nth, len(found) - 1)]


def research(qtbot, replayer: GuiReplayer, nth: int = 0) -> GuiResearchBrowser:
    replayer._seek_slider(decision_frame(replayer, nth))
    browser = replayer.research_clicked()
    assert isinstance(browser, GuiResearchBrowser)
    qtbot.waitUntil(lambda: browser._worker is None and browser._last_result is not None, timeout=TIMEOUT_MS)
    return browser


def test_a_decision_opens_a_research_window_bound_to_its_past(qtbot, open_replayer, hands) -> None:
    replayer = open_replayer(len(hands) - 1)
    frame = decision_frame(replayer)
    browser = research(qtbot, replayer)
    handoff = browser.historical_handoff
    context = replayer.replay_context(frame)

    assert browser.parent() is replayer and browser.isWindow() and browser.isVisible()
    assert handoff.origin.hand_id == replayer.shared_hand_id == hands[-1]
    assert (handoff.origin.action_no, handoff.origin.actor) == (context.next_action.action_no, context.actor)
    assert handoff.player in browser.windowTitle()
    assert browser.historical_banner.isVisible()
    assert handoff.cutoff_text in browser.historical_label.text()
    assert handoff.cutoff_text in browser.summary_label.text()
    preset = browser.current_preset()
    assert preset["filters"][CUTOFF_FILTER] == handoff.cutoff_text
    assert preset["cutoff"]["start_time"] == handoff.cutoff_text
    assert browser._current_query.cutoff == handoff.cutoff
    # Post-session populations of their own cannot be bounded: they are not offered.
    assert not browser.scatter_button.isEnabled()
    assert not browser.shared_history_button.isEnabled()
    # Player names come from hand histories: they are shown, never interpreted as markup.
    for label in (browser.historical_label, browser.summary_label, replayer.hud_status_label):
        assert label.textFormat() == Qt.TextFormat.PlainText
    assert browser.historical_label.toolTip().startswith("<qt>")
    # Side by side, the banner stays one line: the spare height goes to the panes.
    browser.resize(1600, 900)
    qtbot.waitUntil(lambda: not browser.splitter.is_stacked())
    qtbot.wait(50)
    assert browser.historical_banner.height() <= 2 * browser.replay_return_button.sizeHint().height()
    assert browser.splitter.height() > browser.height() // 2


def test_presets_views_and_filters_never_widen_the_bound(qtbot, open_replayer, hands) -> None:
    browser = research(qtbot, open_replayer(len(hands) - 1))
    handoff = browser.historical_handoff
    locked = handoff.locked_filters()

    # A preset that asks about everyone, everywhere, until 2100.
    browser._fill_builder(
        {
            "metric": "fold_frequency",
            "filters": {"game": "holdem", CUTOFF_FILTER: "2100-01-01 00:00:00"},
        }
    )
    preset = browser.current_preset()
    assert {name: preset["filters"][name] for name in locked} == locked
    assert preset["cutoff"]["start_time"] == handoff.cutoff_text

    # Every filter row removed by hand.
    for row in list(browser._filter_rows):
        browser._remove_filter_row(row)
    assert {name: browser.current_preset()["filters"][name] for name in locked} == locked

    # A shipped view.
    browser.view_combo.setCurrentIndex(browser.view_combo.count() - 1)
    qtbot.waitUntil(lambda: browser._worker is None, timeout=TIMEOUT_MS)
    assert {name: browser.current_preset()["filters"][name] for name in locked} == locked
    if browser._current_query is not None:
        assert browser._current_query.cutoff == handoff.cutoff


def test_a_bound_preset_saves_and_loads_with_its_cutoff(qtbot, open_replayer, hands, tmp_path) -> None:
    browser = research(qtbot, open_replayer(len(hands) - 1))
    browser.presets = rb.ResearchPresets(tmp_path)
    browser.presets.save("before", browser.current_preset())
    stored = browser.presets.load()["before"]
    assert stored["cutoff"]["start_time"] == browser.historical_handoff.cutoff_text
    assert stored["filters"][CUTOFF_FILTER] == browser.historical_handoff.cutoff_text


def test_a_measure_that_cannot_be_bounded_is_refused(qtbot, open_replayer, hands, monkeypatch) -> None:
    browser = research(qtbot, open_replayer(len(hands) - 1))
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: warnings.append(text))
    serial = browser._query_serial
    browser.compare_check.setChecked(True)
    browser.run_query()
    assert warnings and browser._query_serial == serial
    browser.compare_check.setChecked(False)
    browser._fill_builder({"metric": rb.DRAW_ADVANTAGE_METRIC})
    browser.set_metric(rb.DRAW_ADVANTAGE_METRIC)
    if browser.selected_metric() == rb.DRAW_ADVANTAGE_METRIC:
        browser.run_query()
        assert len(warnings) == 2 and browser._query_serial == serial


def test_a_frame_without_a_decision_opens_nothing(qtbot, open_replayer, hands) -> None:
    replayer = open_replayer(len(hands) - 1)
    replayer._seek_slider(0)  # the first frame waits for a posted blind
    assert replayer.research_clicked() is None
    assert "Research" in replayer.hud_status_label.text()
    assert replayer._research_windows == []


def test_a_session_in_progress_opens_nothing(qtbot, open_replayer, hands, monkeypatch) -> None:
    replayer = open_replayer(len(hands) - 1)
    monkeypatch.setattr(GuiReplayer, "_hud_guard_reason", lambda _self: "a session is in progress")
    replayer._seek_slider(decision_frame(replayer))
    assert replayer.research_clicked() is None
    assert "a session is in progress" in replayer.hud_status_label.text()


def test_two_replays_return_to_their_own_hand_and_frame(qtbot, open_replayer, hands) -> None:
    first, second = open_replayer(len(hands) - 1), open_replayer(len(hands) // 2)
    first_research, second_research = research(qtbot, first, 1), research(qtbot, second, 0)
    one, two = first_research.historical_handoff, second_research.historical_handoff
    assert one.cutoff != two.cutoff and one.origin.window != two.origin.window
    first_frame, second_frame = first._frame_on_screen(), second._frame_on_screen()

    # Each replay moves on; then each Research window sends its reader back.
    first.play_hand(0)
    second._seek_slider(0)
    with qtbot.waitSignal(first_research.replay_return_requested):
        first_research.replay_return_button.click()
    assert first.current_hand_id() == one.origin.hand_id and first._frame_on_screen() == first_frame
    assert first.replay_context().next_action.action_no == one.origin.action_no
    assert second._frame_on_screen() == 0  # the other replay was not touched
    second_research.replay_return_button.click()
    assert second.current_hand_id() == two.origin.hand_id and second._frame_on_screen() == second_frame

    # An origin is answered by its own replay only.
    assert not first.return_to_decision(two.origin)
    assert not second.return_to_decision(one.origin)
    # Neither window took the other's bound.
    assert first_research.current_preset()["cutoff"]["start_time"] == one.cutoff_text
    assert second_research.current_preset()["cutoff"]["start_time"] == two.cutoff_text
    with pytest.raises(ValueError):
        first_research.bind_to_replay(two, run=False)


def test_closing_the_replay_closes_its_research_windows(qtbot, open_replayer, hands) -> None:
    replayer = open_replayer(len(hands) - 1)
    browser = research(qtbot, replayer)
    with qtbot.waitSignal(browser.destroyed, timeout=TIMEOUT_MS):
        replayer.close()
    assert replayer._research_windows == []
