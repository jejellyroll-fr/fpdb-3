"""The applied-filter chips: what they show, and that removing one goes through apply (#951)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QToolButton

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.active_filter_bar import ActiveFilterBar
from fpdb_3_legacy.filter_chips import Chip
from fpdb_3_legacy.Filters import Filters

pytestmark = pytest.mark.qt


def test_bar_hides_when_empty_and_marks_the_hero_as_fixed(qtbot) -> None:
    bar = ActiveFilterBar()
    qtbot.addWidget(bar)
    bar.set_chips([])
    assert bar.isHidden()
    bar.set_chips([Chip("hero", "alice", removable=False), Chip("games", "Games: Omaha")])
    assert not bar.isHidden()
    removable = [b for b in bar.findChildren(QToolButton) if b.objectName() == "filterChip"]
    assert [b.property("criterion") for b in removable] == ["games"]
    assert "Remove filter" in removable[0].accessibleName()


def test_removing_a_chip_asks_for_its_criterion(qtbot) -> None:
    bar = ActiveFilterBar()
    qtbot.addWidget(bar)
    bar.set_chips([Chip("games", "Games: Omaha")])
    button = next(b for b in bar.findChildren(QToolButton) if b.objectName() == "filterChip")
    with qtbot.waitSignal(bar.chipRemoveRequested) as signal:
        button.click()
    assert signal.args == ["games"]


def test_pending_label_follows_the_flag(qtbot) -> None:
    bar = ActiveFilterBar()
    qtbot.addWidget(bar)
    bar.set_chips([Chip("games", "Games: Omaha")])
    bar.set_pending(True)
    assert bar.pending and not bar._pending_label.isHidden()
    bar.set_pending(False)
    assert not bar.pending


@pytest.fixture
def filters(qtbot, fresh_db) -> Filters:
    widget = Filters(fresh_db, {"Heroes": True, "Sites": True, "Dates": True, "Button2": True})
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
    bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(bar)
    assert filters.applied_chips() == ()
    filters.cbGames["holdem"].setChecked(False)
    assert not filters.has_pending_changes()  # nothing applied yet: nothing to be pending against
    filters.Button2.click()
    assert [c.text for c in bar.chips if c.criterion == "games"] == ["Games: omahahi"]


def test_chips_describe_the_applied_state_not_the_edits(qtbot, filters) -> None:
    bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(bar)
    filters.cbGames["holdem"].setChecked(False)
    filters.Button2.click()
    filters.cbGames["holdem"].setChecked(True)  # an unapplied edit
    QApplication.processEvents()
    assert any(c.criterion == "games" for c in bar.chips)
    assert filters.has_pending_changes()


def test_clearing_a_chip_restores_the_default_and_reapplies(qtbot, filters) -> None:
    bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(bar)
    filters.cbGames["holdem"].setChecked(False)
    filters.Button2.click()
    before = len(filters.calls)
    bar.chipRemoveRequested.emit("games")
    assert all(box.isChecked() for box in filters.cbGames.values())
    assert len(filters.calls) == before + 1  # through the same apply path
    assert not any(c.criterion == "games" for c in bar.chips)
    assert not filters.has_pending_changes()


def test_clearing_the_period_goes_back_to_all_history(qtbot, filters) -> None:
    bar = filters.create_active_bar(apply_button=2)
    qtbot.addWidget(bar)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))
    filters.Button2.click()
    assert any(c.criterion == "period" for c in bar.chips)
    filters.clear_criterion("period")
    assert filters.date_preset.currentData() == dp.ALL_HISTORY
    assert not any(c.criterion == "period" for c in bar.chips)


def test_hidden_values_do_not_make_a_chip(qtbot, filters) -> None:
    """The hero cascade hides what the hero never played: that is not a narrowed selection."""
    box = filters.cbGames["omahahi"]
    box.setChecked(False)
    box.setEnabled(False)
    box.setVisible(False)
    assert not any(c.criterion == "games" for c in filters.describe_population())
