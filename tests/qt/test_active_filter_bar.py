"""The applied-filter chips: what they show, and that removing one goes through apply (#951)."""

from __future__ import annotations

from datetime import datetime

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication, QCheckBox, QToolButton

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.active_filter_bar import ActiveFilterBar
from fpdb_3_legacy.filter_chips import Chip
from fpdb_3_legacy.filter_model import LoadStatus, Selection
from fpdb_3_legacy.Filters import Filters

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_bar_hides_when_empty_and_marks_the_hero_as_fixed(qtbot) -> None:
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_chips([])
    assert chips_bar.isHidden()
    chips_bar.set_chips([Chip("hero", "alice", removable=False), Chip("games", "Games: Omaha")])
    assert not chips_bar.isHidden()
    removable = [b for b in chips_bar.findChildren(QToolButton) if b.objectName() == "filterChip"]
    assert [b.property("criterion") for b in removable] == ["games"]
    assert "Remove filter" in removable[0].accessibleName()


def test_removing_a_chip_asks_for_its_criterion(qtbot) -> None:
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_chips([Chip("games", "Games: Omaha")])
    button = next(b for b in chips_bar.findChildren(QToolButton) if b.objectName() == "filterChip")
    with qtbot.waitSignal(chips_bar.chipRemoveRequested) as signal:
        button.click()
    assert signal.args == ["games"]


def test_pending_label_follows_the_flag(qtbot) -> None:
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_chips([Chip("games", "Games: Omaha")])
    chips_bar.set_pending(True)
    assert chips_bar.pending and not chips_bar._pending_label.isHidden()
    chips_bar.set_pending(False)
    assert not chips_bar.pending


@pytest.fixture
def filters(qtbot, fresh_db) -> Filters:
    widget = Filters(fresh_db, {"Heroes": True, "Sites": True, "Games": True, "Dates": True, "Button2": True})
    qtbot.addWidget(widget)
    widget.cbGames = {k: QCheckBox(k, widget) for k in ("holdem", "omahahi")}
    for box in widget.cbGames.values():
        box.setChecked(True)
    calls: list[int] = []
    widget.registerButton2Name("Refresh")

    def load() -> None:
        """What a report does: read the population, then publish what it shows (#1087)."""
        calls.append(1)
        widget.mark_displayed(widget.mark_applied())

    widget.registerButton2Callback(load)
    widget.calls = calls  # type: ignore[attr-defined]
    return widget


def test_nothing_is_applied_until_the_apply_button_runs(qtbot, filters) -> None:
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    assert filters.applied_chips() == ()
    filters.cbGames["holdem"].setChecked(False)
    assert not filters.has_pending_changes()  # nothing applied yet: nothing to be pending against
    filters.Button2.click()
    assert [c.text for c in chips_bar.chips if c.criterion == "games"] == ["Games: omahahi"]


def test_chips_describe_the_applied_state_not_the_edits(qtbot, filters) -> None:
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.cbGames["holdem"].setChecked(False)
    filters.Button2.click()
    filters.cbGames["holdem"].setChecked(True)  # an unapplied edit
    QApplication.processEvents()
    assert any(c.criterion == "games" for c in chips_bar.chips)
    assert filters.has_pending_changes()


def test_clearing_a_chip_restores_the_default_and_reapplies(qtbot, filters) -> None:
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.cbGames["holdem"].setChecked(False)
    filters.Button2.click()
    before = len(filters.calls)
    chips_bar.chipRemoveRequested.emit("games")
    assert all(box.isChecked() for box in filters.cbGames.values())
    assert len(filters.calls) == before + 1  # through the same apply path
    assert not any(c.criterion == "games" for c in chips_bar.chips)
    assert not filters.has_pending_changes()


def test_clearing_the_period_goes_back_to_all_history(qtbot, filters) -> None:
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))
    filters.Button2.click()
    assert any(c.criterion == "period" for c in chips_bar.chips)
    filters.clear_criterion("period")
    assert filters.date_preset.currentData() == dp.ALL_HISTORY
    assert not any(c.criterion == "period" for c in chips_bar.chips)


def test_hidden_values_do_not_make_a_chip(filters) -> None:
    """The hero cascade hides what the hero never played: that is not a narrowed selection."""
    box = filters.cbGames["omahahi"]
    box.setChecked(False)
    box.setEnabled(False)
    box.setVisible(False)
    assert not any(c.criterion == "games" for c in filters.describe_population())


def test_editing_a_custom_date_marks_the_changes_as_not_applied(qtbot, filters) -> None:
    """A custom range is typed into the date fields: the preset selector never hears of it."""
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.Button2.click()
    assert not chips_bar.pending
    filters.start_date.setDate(QDate(2020, 1, 1))
    QApplication.processEvents()
    assert filters.has_pending_changes()
    assert chips_bar.pending


def test_the_pending_state_survives_a_rebuild_of_the_filters(qtbot, filters) -> None:
    """After an import the controls are recreated; the chips_bar outlives them and must follow the new ones."""
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.Button2.click()
    filters.rebuild()
    QApplication.processEvents()
    assert not chips_bar.pending
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))
    QApplication.processEvents()
    assert chips_bar.pending


def test_clearing_the_applied_population_empties_the_chips_and_the_pending_flag(qtbot, filters) -> None:
    """A report showing another tab's selection is not the sidebar's result."""
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.cbGames["holdem"].setChecked(False)
    filters.Button2.click()
    assert any(c.criterion == "games" for c in chips_bar.chips)
    filters.clear_applied()
    assert filters.applied_chips() == ()
    assert not chips_bar.chips
    assert not filters.has_pending_changes()


def test_the_controller_owns_the_draft_and_the_applied_state(filters) -> None:
    from fpdb_3_legacy.filter_model import Selection

    filters.create_active_bar(apply_button=2)
    filters.cbGames["holdem"].setChecked(False)
    filters.Button2.click()
    request = filters.last_request
    assert request is not None and request.state.get("games") == Selection.subset(["omahahi"])
    assert filters.controller.requested is request and filters.controller.displayed is request
    filters.cbGames["holdem"].setChecked(True)
    assert filters.has_pending_changes()
    assert filters.controller.is_dirty


def test_a_newer_apply_makes_an_older_request_stale(filters) -> None:
    filters.create_active_bar(apply_button=2)
    filters.Button2.click()
    first = filters.last_request
    assert first is not None and first.generation == 1
    filters.Button2.click()
    assert filters.last_request is not None and filters.last_request.generation == 2
    assert filters.last_request is not None and filters.is_current_request(filters.last_request)


def test_changing_the_hero_is_a_pending_change(filters, monkeypatch) -> None:
    """The hero is not part of the state: the request carries it and it is compared by name."""
    filters.create_active_bar(apply_button=2)
    monkeypatch.setattr(filters, "_current_hero", lambda: "alice")
    filters.Button2.click()
    assert filters.last_request is not None and filters.last_request.hero == "alice"
    assert not filters.has_pending_changes()
    monkeypatch.setattr(filters, "_current_hero", lambda: "someone else")
    assert filters.has_pending_changes()


def _many_chips() -> list[Chip]:
    return [
        Chip("alice on PokerStars", "hero", removable=False),
        Chip("Games: Texas Holdem", "games"),
        Chip("Stakes: NL 0.05/0.10", "stakes"),
        Chip("Currency: USD", "currencies"),
        Chip("Period: this year", "period"),
    ]


def test_the_flow_layout_reports_and_places_the_rows_the_chips_need(qtbot) -> None:
    """A narrow bar needs more rows, and gives the layout that height instead of one fixed row."""
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_chips(_many_chips())
    chips_bar.resize(900, 200)
    chips_bar.show()
    qtbot.wait(30)
    one_row = chips_bar.heightForWidth(900)
    rows = chips_bar.heightForWidth(200)
    assert rows > one_row, "the chips did not wrap at 200px"
    chips_bar.resize(200, rows)
    qtbot.wait(30)
    flow = chips_bar.layout()
    placed = [flow.itemAt(i) for i in range(flow.count())]
    bottom = max(item.geometry().bottom() for item in placed if item.widget() is not None)
    assert bottom < rows, "a wrapped chip was placed below the height the layout asked for"


def test_the_bar_prefers_one_row(qtbot) -> None:
    """The preferred size is the whole strip, so a container that sizes by a hint reserves one row."""
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_chips(_many_chips())
    chips_bar.resize(900, 200)
    chips_bar.show()
    qtbot.wait(30)
    flow = chips_bar.layout()
    tallest = max(flow.itemAt(i).sizeHint().height() for i in range(flow.count()))
    widest = sum(flow.itemAt(i).sizeHint().width() for i in range(flow.count()))
    hint = chips_bar.sizeHint()
    assert hint.height() == tallest, "the bar asks for more than one row of height"
    assert hint.width() >= widest, "the bar asks for less than its chips side by side"
    assert chips_bar.heightForWidth(hint.width()) == hint.height()


def test_the_pending_note_stays_inside_the_bar(qtbot) -> None:
    """The note is another chip: it wraps with them and must not hang below the bar's rectangle."""
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_chips(_many_chips())
    chips_bar.set_pending(True)
    chips_bar.show()
    qtbot.wait(30)
    note = chips_bar._pending_label
    assert note.isVisible()
    assert chips_bar.height() >= chips_bar.heightForWidth(chips_bar.width())
    assert note.geometry().bottom() < chips_bar.height(), "the pending note is detached from the bar"


# --- the draft, the request and the displayed population (#1087) ----------------------


def _sidebar(qtbot, fresh_db, load) -> Filters:
    """A sidebar wired to ``load`` as a report's button would be."""
    widget = Filters(fresh_db, {"Heroes": True, "Sites": True, "Games": True, "Dates": True, "Button2": True})
    qtbot.addWidget(widget)
    widget.cbGames = {k: QCheckBox(k, widget) for k in ("holdem", "omahahi")}
    for box in widget.cbGames.values():
        box.setChecked(True)
    widget.registerButton2Name("Refresh")
    widget.registerButton2Callback(load)
    return widget


def test_one_click_is_one_request_generation(qtbot, fresh_db) -> None:
    """A report calls mark_applied() at entry, and the wrapper already froze the population."""
    seen: list[int] = []
    widget = _sidebar(qtbot, fresh_db, lambda: seen.extend([widget.mark_applied().generation] * 2))
    widget.create_active_bar(apply_button=2)
    widget.Button2.click()
    assert seen == [1, 1], "the click and the report entry must share one request"
    widget.Button2.click()
    assert seen == [1, 1, 2, 2]


def test_an_unpublished_load_leaves_the_chips_of_the_displayed_population(qtbot, fresh_db) -> None:
    """A load that never says what it shows describes nothing: the chips wait for it."""
    calls: list[int] = []
    widget = _sidebar(qtbot, fresh_db, lambda: calls.append(widget.mark_applied().generation))
    chips_bar = widget.create_active_bar(apply_button=2)
    widget.cbGames["holdem"].setChecked(False)
    widget.Button2.click()
    assert calls == [1]
    assert not widget.applied_chips()
    assert not chips_bar.chips
    assert widget.controller.status is LoadStatus.LOADING


def test_a_late_answer_for_a_superseded_load_is_refused(qtbot, fresh_db) -> None:
    """A then B, with A answering last: A describes a population nobody is looking at."""
    widget = _sidebar(qtbot, fresh_db, lambda: None)
    chips_bar = widget.create_active_bar(apply_button=2)
    widget.cbGames["holdem"].setChecked(False)
    widget.Button2.click()
    first = widget.last_request
    widget.cbGames["omahahi"].setChecked(False)
    widget.Button2.click()
    second = widget.last_request
    assert first is not None and second is not None and first.generation < second.generation

    assert not widget.mark_displayed(first)
    assert not chips_bar.chips and not widget.applied_chips()
    assert widget.mark_displayed(second)
    # Both games unchecked is "none", never "all".
    assert [c.text for c in chips_bar.chips if c.criterion == "games"] == ["Games: none"]


def test_a_failed_load_keeps_the_chips_and_says_so(qtbot, fresh_db) -> None:
    """A failed query is not an empty population: the previous view, and its chips, stand."""
    widget = _sidebar(qtbot, fresh_db, lambda: widget.mark_displayed(widget.mark_applied()))
    chips_bar = widget.create_active_bar(apply_button=2)
    widget.cbGames["holdem"].setChecked(False)
    widget.Button2.click()
    shown = widget.applied_chips()

    widget.cbGames["omahahi"].setChecked(False)  # an edit the next load would query
    request = widget.mark_applied()
    assert widget.mark_failed(request)
    assert widget.applied_chips() == shown
    assert [c.criterion for c in chips_bar.chips] == [c.criterion for c in shown]
    assert chips_bar.status == widget.status_text() and "failed" in chips_bar.status
    assert widget.controller.status is LoadStatus.FAILED
    # The edit was requested but not shown, so it is still pending against the results.
    assert widget.has_pending_changes()
    assert chips_bar.pending, "the bar says the results are not the pending edit's"



def test_a_cancelled_load_keeps_the_chips_and_says_so(qtbot, fresh_db) -> None:
    widget = _sidebar(qtbot, fresh_db, lambda: widget.mark_displayed(widget.mark_applied()))
    chips_bar = widget.create_active_bar(apply_button=2)
    widget.Button2.click()
    assert widget.mark_cancelled(widget.mark_applied())
    assert chips_bar.status == widget.status_text() and "cancelled" in chips_bar.status
    assert widget.controller.status is LoadStatus.CANCELLED


def test_an_empty_population_replaces_the_chips(qtbot, fresh_db) -> None:
    """Nothing matched is an answer about these filters, so its chips describe it."""
    widget = _sidebar(qtbot, fresh_db, lambda: widget.mark_displayed(widget.mark_applied()))
    chips_bar = widget.create_active_bar(apply_button=2)
    for box in widget.cbGames.values():
        box.setChecked(False)
    widget.Button2.click()
    assert widget.controller.status is LoadStatus.LOADED
    assert [c.text for c in chips_bar.chips if c.criterion == "games"] == ["Games: none"]
    assert not widget.has_pending_changes()


def test_clearing_a_chip_does_not_commit_unrelated_edits(qtbot, fresh_db) -> None:
    """Removing a chip re-reads what is shown; an edit made elsewhere stays pending (#1087)."""
    widget = _sidebar(qtbot, fresh_db, lambda: widget.mark_displayed(widget.mark_applied()))
    chips_bar = widget.create_active_bar(apply_button=2)
    widget.cbGames["holdem"].setChecked(False)
    widget.Button2.click()
    applied_period = widget.last_request.state.get("period") if widget.last_request else None

    widget.date_preset.setCurrentIndex(widget.date_preset.findData(dp.THIS_YEAR))
    chips_bar.chipRemoveRequested.emit("games")

    request = widget.last_request
    assert request is not None
    assert request.state.get("games") == Selection.all()  # the cleared criterion, as a default
    assert request.state.get("period") == applied_period, "the unrelated edit must not be queried"
    assert not any(c.criterion == "games" for c in chips_bar.chips)
    assert widget.date_preset.currentData() == dp.THIS_YEAR, "the edit stays in the widgets"
    assert widget.has_pending_changes(), "and it stays pending"


def test_a_relative_period_is_frozen_for_the_load_it_belongs_to(qtbot, fresh_db, monkeypatch) -> None:
    """A query that starts before the poker day turns still reads the days the load froze."""
    widget = _sidebar(qtbot, fresh_db, lambda: None)
    widget.create_active_bar(apply_button=2)
    widget.date_preset.setCurrentIndex(widget.date_preset.findData(dp.TODAY))
    monkeypatch.setattr(widget, "_now", lambda: datetime(2026, 5, 1, 23, 0))
    widget._refresh_relative_preset()

    request = widget.mark_applied()
    assert request.window is not None and request.window[0].startswith("2026-05-01")
    monkeypatch.setattr(widget, "_now", lambda: datetime(2026, 5, 2, 12, 0))  # the day turned
    assert widget.getDates() == request.window, "one load reads one window"

    widget.mark_displayed(request)
    assert widget.getDates()[0].startswith("2026-05-02"), "a later load resolves the new day"


def test_editing_the_draft_runs_no_database_query(qtbot, fresh_db) -> None:
    """A pending edit is the widgets' business: it must not query anything (#1087)."""
    widget = _sidebar(qtbot, fresh_db, lambda: widget.mark_displayed(widget.mark_applied()))
    widget.create_active_bar(apply_button=2)
    widget.Button2.click()

    cursor = widget.db_cursor
    queries: list[str] = []

    class _Counted:
        def __init__(self, inner) -> None:
            self._inner = inner

        def execute(self, *args, **kwargs):
            queries.append(args[0] if args else "")
            return self._inner.execute(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    widget.db_cursor = _Counted(cursor)
    widget.cbGames["holdem"].setChecked(False)
    widget.date_preset.setCurrentIndex(widget.date_preset.findData(dp.THIS_YEAR))
    QApplication.processEvents()
    assert widget.has_pending_changes()
    assert not queries


# What is waiting, named, inside the report (#1089). The sidebar can be collapsed;
# this line and the chips are then all that is left of the filters.


def test_the_pending_line_names_the_criteria_that_differ(qtbot, filters) -> None:
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.Button2.click()
    filters.cbGames["holdem"].setChecked(False)

    qtbot.waitUntil(lambda: "Games" in chips_bar._pending_label.text())

    assert filters.pending_criteria() == ("Games",)
    assert chips_bar._pending_label.text().startswith("Changes not applied")
    assert chips_bar._pending_label.accessibleName() == chips_bar._pending_label.text()


def test_the_pending_line_names_every_criterion_and_keeps_the_report_s_order(qtbot, filters) -> None:
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    filters.Button2.click()
    filters.cbGames["holdem"].setChecked(False)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))

    qtbot.waitUntil(lambda: "Period" in chips_bar._pending_label.text())

    assert filters.pending_criteria() == ("Games", "Period")
    assert chips_bar._pending_label.text().endswith("Games, Period")


def test_a_pending_line_without_a_criterion_still_says_something(qtbot) -> None:
    """The hero is not a criterion of the state: the line still reports a pending edit."""
    chips_bar = ActiveFilterBar()
    qtbot.addWidget(chips_bar)
    chips_bar.set_pending(True)

    assert chips_bar._pending_label.text() == "Changes not applied"


def test_the_pending_line_stays_readable_with_the_sidebar_collapsed(qtbot, filters) -> None:
    chips_bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(chips_bar)
    chips_bar.show()
    filters.Button2.click()
    filters.cbGames["holdem"].setChecked(False)
    qtbot.waitUntil(lambda: chips_bar.pending)

    chips_bar.enable_sidebar_toggle(True)  # "Show filters" on the bar: the sidebar is folded away

    assert chips_bar.isVisible()
    assert not chips_bar._pending_label.isHidden()
    assert "Games" in chips_bar._pending_label.text()
    toggle = chips_bar.findChild(QToolButton, "filterSidebarToggle")
    assert toggle is not None and toggle.text() == "Show filters"
