"""Saving and applying presets from the sidebar (#951)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QCheckBox

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.filter_model import FilterState, PeriodValue, RangeValue, Scope, Selection
from fpdb_3_legacy.filter_preset_bar import PresetBar
from fpdb_3_legacy.filter_presets import PresetRepository
from fpdb_3_legacy.Filters import Filters

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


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
def preset_bar(qtbot, filters):
    store = Store()
    repository = PresetRepository(store.read, store.write, database="main")
    widget = PresetBar(filters, repository, Scope.CASH)
    qtbot.addWidget(widget)
    widget.messages = []  # type: ignore[attr-defined]
    widget.warn = widget.messages.append  # type: ignore[method-assign]
    widget.answers = []  # type: ignore[attr-defined]
    widget.ask_name = lambda title, default="": widget.answers.pop(0)  # type: ignore[method-assign]
    widget.confirm = lambda title, question: True  # type: ignore[method-assign]
    return widget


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


def test_save_choose_and_the_period_stays_relative(filters, preset_bar) -> None:
    filters.cbGames["holdem"].setChecked(False)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.LAST_7_DAYS))
    preset_bar.answers.append("My PLO grind")
    preset_bar.save_as()
    assert preset_bar.combo.currentText() == "My PLO grind"
    saved = preset_bar.selected()
    assert saved is not None and saved.criteria["period"]["start"] is None

    filters.reset_filters()
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.ALL_HISTORY))
    preset_bar.combo.setCurrentIndex(0)
    preset_bar.combo.setCurrentIndex(preset_bar.combo.findData(saved.id))
    preset_bar._chosen(preset_bar.combo.currentIndex())
    assert checked(filters.cbGames) == ["omahahi", "razz"]
    assert filters.date_preset.currentData() == dp.LAST_7_DAYS


def test_choosing_a_preset_queries_nothing(filters, preset_bar) -> None:
    calls: list[int] = []
    filters.display["Button2"] = True
    filters.Button2 = type("B", (), {"click": lambda self: calls.append(1)})()  # type: ignore[assignment]
    filters.cbGames["holdem"].setChecked(False)
    preset_bar.answers.append("Grind")
    preset_bar.save_as()
    preset_bar._chosen(preset_bar.combo.currentIndex())
    assert not calls


def test_a_preset_that_cannot_fully_apply_says_so(filters, preset_bar) -> None:
    filters.cbGames["holdem"].setChecked(False)
    preset_bar.answers.append("Grind")
    preset_bar.save_as()  # saved as: omahahi, razz
    del filters.cbGames["razz"]  # the value left the database
    preset_bar._chosen(preset_bar.combo.currentIndex())
    assert not preset_bar.notice.isHidden()
    assert "1" in preset_bar.notice.text()
    assert "razz" in preset_bar.notice.toolTip()
    assert checked(filters.cbGames) == ["omahahi"]


def test_rename_duplicate_update_delete(filters, preset_bar) -> None:
    preset_bar.answers.append("A")
    preset_bar.save_as()
    preset_bar.answers.append("B")
    preset_bar.rename_selected()
    assert preset_bar.combo.currentText() == "B"
    preset_bar.duplicate_selected()
    assert preset_bar.combo.currentText() == "B (copy)"
    filters.cbGames["holdem"].setChecked(False)
    preset_bar.update_selected()
    assert preset_bar.selected().criteria["games"]["mode"] == "subset"
    preset_bar.delete_selected()
    assert preset_bar.combo.currentText() == "No preset" and preset_bar.combo.count() == 2


def test_a_name_clash_is_confirmed_before_replacing_and_errors_are_shown(preset_bar) -> None:
    preset_bar.answers.extend(["A", "a"])
    preset_bar.save_as()
    preset_bar.confirm = lambda title, question: False  # type: ignore[method-assign]
    preset_bar.save_as()
    assert preset_bar.combo.count() == 2  # not replaced, no duplicate
    preset_bar.answers.append("   ")
    preset_bar.save_as()
    assert preset_bar.messages and "name" in preset_bar.messages[0]


def test_actions_need_a_chosen_preset(preset_bar) -> None:
    assert not preset_bar.actions_by_name["rename"].isEnabled()
    assert preset_bar.actions_by_name["save"].isEnabled()


def test_the_sidebar_shows_the_bar_only_when_asked(qtbot, fresh_db) -> None:
    plain = Filters(fresh_db, {"Heroes": True})
    qtbot.addWidget(plain)
    assert not hasattr(plain, "preset_bar")


def test_the_menu_opens_the_filters_guide(preset_bar, monkeypatch) -> None:
    from fpdb_3_legacy import help_links

    opened: list[str] = []
    monkeypatch.setattr(help_links, "open_help", lambda topic, **_kw: opened.append(topic) or True)
    preset_bar.actions_by_name["help"].trigger()
    assert opened == ["filters"]
    assert help_links.help_topic("filters").exists()
