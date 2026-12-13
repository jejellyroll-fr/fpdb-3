"""Saving and applying presets from the sidebar (#951)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QCheckBox

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.filter_model import FilterState, PeriodValue, RangeValue, Scope, Selection
from fpdb_3_legacy.filter_preset_bar import PresetBar
from fpdb_3_legacy.filter_presets import PresetRepository
from fpdb_3_legacy.Filters import Filters

pytestmark = pytest.mark.qt


class Store:
    raw: str | None = None

    def read(self) -> str | None:
        return self.raw

    def write(self, value: str | None) -> None:
        self.raw = value


@pytest.fixture
def filters(qtbot, fresh_db) -> Filters:
    widget = Filters(fresh_db, {"Heroes": True, "Sites": True, "Dates": True, "Seats": True, "UseType": "ring"})
    qtbot.addWidget(widget)
    widget.cbGames = {k: QCheckBox(k, widget) for k in ("holdem", "omahahi", "razz")}
    widget.cbCurrencies = {k: QCheckBox(k, widget) for k in ("EUR", "USD")}
    for group in (widget.cbGames, widget.cbCurrencies):
        for box in group.values():
            box.setChecked(True)
    return widget


@pytest.fixture
def bar(qtbot, filters):
    store = Store()
    repository = PresetRepository(store.read, store.write, database="main")
    preset_bar = PresetBar(filters, repository, Scope.CASH)
    qtbot.addWidget(preset_bar)
    preset_bar.messages = []  # type: ignore[attr-defined]
    preset_bar.warn = preset_bar.messages.append  # type: ignore[method-assign]
    preset_bar.answers = []  # type: ignore[attr-defined]
    preset_bar.ask_name = lambda title, default="": preset_bar.answers.pop(0)  # type: ignore[method-assign]
    preset_bar.confirm = lambda title, question: True  # type: ignore[method-assign]
    return preset_bar


def checked(boxes) -> list[str]:
    return [key for key, box in boxes.items() if box.isChecked()]


def test_capture_describes_the_population_with_canonical_ids(filters) -> None:
    filters.cbGames["holdem"].setChecked(False)
    filters.cbCurrencies["USD"].setChecked(False)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.LAST_7_DAYS))
    state = filters.capture_state()
    assert state.get("games") == Selection.subset(["omahahi", "razz"])
    assert state.get("currencies") == Selection.subset(["EUR"])
    assert state.get("period") == PeriodValue(dp.LAST_7_DAYS)
    assert state.get("seats") == RangeValue(2, 10)


def test_apply_sets_the_boxes_as_an_edit_and_says_what_it_could_not(filters) -> None:
    state = FilterState.of(
        {
            "games": Selection.subset(["omahahi", "stud"]),  # "stud" is no longer offered
            "currencies": Selection.none(),
            "buyin": Selection.subset(["1,0,EUR"]),  # a cash report has no buy-ins
            "period": PeriodValue(dp.THIS_YEAR),
        },
    )
    outcome = filters.apply_state(state)
    assert checked(filters.cbGames) == ["omahahi"]
    assert checked(filters.cbCurrencies) == []
    assert filters.date_preset.currentData() == dp.THIS_YEAR
    assert outcome.unavailable == {"Games": ["stud"]}
    assert "Buy-in" in outcome.unsupported


def test_criteria_a_preset_does_not_mention_are_left_alone(filters) -> None:
    filters.cbCurrencies["EUR"].setChecked(False)
    filters.apply_state(FilterState.of({"games": Selection.all()}))
    assert checked(filters.cbCurrencies) == ["USD"]


def test_save_choose_and_the_period_stays_relative(filters, bar) -> None:
    filters.cbGames["holdem"].setChecked(False)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.LAST_7_DAYS))
    bar.answers.append("My PLO grind")
    bar.save_as()
    assert bar.combo.currentText() == "My PLO grind"
    saved = bar.selected()
    assert saved is not None and saved.criteria["period"]["start"] is None

    filters.reset_filters()
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.ALL_HISTORY))
    bar.combo.setCurrentIndex(0)
    bar.combo.setCurrentIndex(bar.combo.findData(saved.id))
    bar._chosen(bar.combo.currentIndex())
    assert checked(filters.cbGames) == ["omahahi", "razz"]
    assert filters.date_preset.currentData() == dp.LAST_7_DAYS


def test_choosing_a_preset_queries_nothing(filters, bar) -> None:
    calls: list[int] = []
    filters.display["Button2"] = True
    filters.Button2 = type("B", (), {"click": lambda self: calls.append(1)})()  # type: ignore[assignment]
    filters.cbGames["holdem"].setChecked(False)
    bar.answers.append("Grind")
    bar.save_as()
    bar._chosen(bar.combo.currentIndex())
    assert calls == []


def test_a_preset_that_cannot_fully_apply_says_so(filters, bar) -> None:
    filters.cbGames["holdem"].setChecked(False)
    bar.answers.append("Grind")
    bar.save_as()  # saved as: omahahi, razz
    del filters.cbGames["razz"]  # the value left the database
    bar._chosen(bar.combo.currentIndex())
    assert not bar.notice.isHidden()
    assert "1" in bar.notice.text()
    assert "razz" in bar.notice.toolTip()
    assert checked(filters.cbGames) == ["omahahi"]


def test_rename_duplicate_update_delete(filters, bar) -> None:
    bar.answers.append("A")
    bar.save_as()
    bar.answers.append("B")
    bar.rename_selected()
    assert bar.combo.currentText() == "B"
    bar.duplicate_selected()
    assert bar.combo.currentText() == "B (copy)"
    filters.cbGames["holdem"].setChecked(False)
    bar.update_selected()
    assert bar.selected().criteria["games"]["mode"] == "subset"
    bar.delete_selected()
    assert bar.combo.currentText() == "No preset" and bar.combo.count() == 2


def test_a_name_clash_is_confirmed_before_replacing_and_errors_are_shown(filters, bar) -> None:
    bar.answers.extend(["A", "a"])
    bar.save_as()
    bar.confirm = lambda title, question: False  # type: ignore[method-assign]
    bar.save_as()
    assert bar.combo.count() == 2  # not replaced, no duplicate
    bar.answers.append("   ")
    bar.save_as()
    assert bar.messages and "name" in bar.messages[0]


def test_actions_need_a_chosen_preset(bar) -> None:
    assert not bar.actions_by_name["rename"].isEnabled()
    assert bar.actions_by_name["save"].isEnabled()


def test_the_sidebar_shows_the_bar_only_when_asked(qtbot, fresh_db) -> None:
    plain = Filters(fresh_db, {"Heroes": True})
    qtbot.addWidget(plain)
    assert not hasattr(plain, "preset_bar")
