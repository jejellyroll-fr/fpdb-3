"""The applied-filter chips: what they show, and that removing one goes through apply (#951)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication, QCheckBox, QToolButton

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.active_filter_bar import ActiveFilterBar
from fpdb_3_legacy.filter_chips import Chip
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
    widget.registerButton2Callback(lambda: calls.append(1))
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
    assert filters.controller.applied == request.state
    filters.cbGames["holdem"].setChecked(True)
    assert filters.has_pending_changes()
    assert filters.controller.is_dirty


def test_a_newer_apply_makes_an_older_request_stale(filters) -> None:
    filters.create_active_bar(apply_button=2)
    filters.Button2.click()
    first = filters.last_request
    filters.Button2.click()
    assert first is not None and not filters.is_current_request(first)
    assert filters.last_request is not None and filters.is_current_request(filters.last_request)


def test_changing_the_hero_is_a_pending_change(filters) -> None:
    filters.create_active_bar(apply_button=2)
    filters.Button2.click()
    assert not filters.has_pending_changes()
    filters._applied_hero = "someone else"  # the hero is not part of the state: it is compared by name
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
