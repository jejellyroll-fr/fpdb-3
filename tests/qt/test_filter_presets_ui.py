"""Saving and applying presets from the sidebar (#951)."""

from __future__ import annotations

import json

import pytest
from PySide6.QtWidgets import QCheckBox

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.filter_model import FilterState, PeriodValue, RangeValue, Scope, Selection
from fpdb_3_legacy.filter_preset_bar import MINE, PresetBar
from fpdb_3_legacy.filter_presets import PresetRepository
from fpdb_3_legacy.Filters import Filters
from fpdb_3_legacy.stake_keys import parse_stake_keys
from tests.helpers import stake_hands

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class Store:
    """The saved document, and every write it took."""

    def __init__(self) -> None:
        self.raw: str | None = None
        self.writes = 0
        self.fail = False

    def read(self) -> str | None:
        return self.raw

    def write(self, value: str | None) -> None:
        if self.fail:
            raise OSError("the settings file is read-only")
        self.raw = value
        self.writes += 1


@pytest.fixture
def store() -> Store:
    return Store()


def make_bar(qtbot, filters: Filters, store: Store) -> PresetBar:
    """A preset selector whose dialogs answer from the test instead of a window."""
    widget = PresetBar(filters, PresetRepository(store.read, store.write, database="main"), Scope.CASH)
    qtbot.addWidget(widget)
    widget.messages = []  # type: ignore[attr-defined]
    widget.warn = widget.messages.append  # type: ignore[method-assign]
    widget.answers = []  # type: ignore[attr-defined]
    widget.ask_name = lambda title, default="": widget.answers.pop(0)  # type: ignore[method-assign]
    widget.confirm = lambda title, question: True  # type: ignore[method-assign]
    return widget


@pytest.fixture
def report(qtbot, fresh_db):
    """A report's sidebar; ``seats`` is what the graph viewer leaves out.

    The checkbox groups are replaced by a fixed set, so a test knows the option
    ids it edits whatever the fixture database holds.
    """

    def build(*, seats: bool = True) -> Filters:
        widget = Filters(fresh_db, {"Heroes": True, "Sites": True, "Dates": True, "Seats": seats, "UseType": "ring"})
        qtbot.addWidget(widget)
        widget.cbGames = {k: QCheckBox(k, widget) for k in ("holdem", "omahahi", "razz")}
        widget.cbCurrencies = {k: QCheckBox(k, widget) for k in ("EUR", "USD")}
        for group in (widget.cbGames, widget.cbCurrencies):
            for box in group.values():
                box.setChecked(True)
        return widget

    return build


@pytest.fixture
def bars(qtbot, store):
    """Preset selectors for several reports, sharing the one saved document."""
    return lambda filters: make_bar(qtbot, filters, store)


@pytest.fixture
def filters(report) -> Filters:
    return report()


@pytest.fixture
def preset_bar(filters, bars) -> PresetBar:
    return bars(filters)


def checked(boxes) -> list[str]:
    return [key for key, box in boxes.items() if box.isChecked()]


def mine_names(widget: PresetBar) -> list[str]:
    """The names in the user's own list: the shipped ones are not theirs to count (#1090)."""
    return [widget.combo.itemText(index) for index in range(widget.combo.count()) if widget.source_of(index) == MINE]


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
    assert preset_bar.combo.currentText() == "No preset" and mine_names(preset_bar) == ["B"]


def test_a_name_clash_is_confirmed_before_replacing_and_errors_are_shown(preset_bar) -> None:
    preset_bar.answers.extend(["A", "a"])
    preset_bar.save_as()
    preset_bar.confirm = lambda title, question: False  # type: ignore[method-assign]
    preset_bar.save_as()
    assert mine_names(preset_bar) == ["A"]  # not replaced, no duplicate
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


# Writing a preset from another report (#1085): the graph viewer shows no seats
# control, so an update made there used to replace the whole definition with the
# criteria that report could capture.


def test_capture_edit_says_which_criteria_the_screen_shows(report) -> None:
    source, graph = report(), report(seats=False)

    assert "seats" in source.capture_edit().state.criteria()
    assert "seats" not in graph.capture_edit().state.criteria()
    assert graph.capture_edit().options["games"] == ("holdem", "omahahi", "razz")


def test_an_update_from_a_report_without_seats_keeps_them(report, bars, store) -> None:
    source = report()
    source.cbGames["razz"].setChecked(False)
    source.sbSeats["to"].setValue(6)  # seats 2-6
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()

    graph = report(seats=False)
    graph_bar = bars(graph)
    graph_bar.combo.setCurrentIndex(graph_bar.combo.findData(source_bar.selected().id))
    graph_bar._chosen(graph_bar.combo.currentIndex())
    graph.cbGames["holdem"].setChecked(False)  # a field this report does show
    graph_bar.update_selected()

    saved = json.loads(store.raw)["presets"][0]["criteria"]
    assert saved["seats"] == {"low": 2, "high": 6}
    assert saved["games"] == {"mode": "subset", "values": ["omahahi"]}

    saved_id = source_bar.selected().id
    source.reset_filters()
    source_bar.reload()
    source_bar.combo.setCurrentIndex(source_bar.combo.findData(saved_id))
    source_bar._chosen(source_bar.combo.currentIndex())
    assert source.sbSeats["from"].value() == 2
    assert source.sbSeats["to"].value() == 6
    assert checked(source.cbGames) == ["omahahi"]


def test_the_notice_tells_a_preview_from_a_saved_update(report, bars) -> None:
    source = report()
    source.sbSeats["to"].setValue(6)
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()
    assert "Saved 'Grind'" in source_bar.notice.text()
    assert "Number of players" not in source_bar.notice.text()

    graph = report(seats=False)
    graph_bar = bars(graph)
    graph_bar.combo.setCurrentIndex(graph_bar.combo.findData(source_bar.selected().id))
    graph_bar._chosen(graph_bar.combo.currentIndex())
    # Choosing only reads the preset into the sidebar: no wording of a save.
    assert "Saved" not in graph_bar.notice.text()
    assert "Not available in this report" in graph_bar.notice.text()

    graph_bar.update_selected()
    # Updating stores it, and says which criteria this screen could not show it.
    assert "Saved 'Grind'" in graph_bar.notice.text()
    assert "Kept as saved, not shown here: Number of players" in graph_bar.notice.text()


def test_a_save_as_over_the_same_name_keeps_the_criteria_it_cannot_show(report, bars, store) -> None:
    source = report()
    source.sbSeats["to"].setValue(6)
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()

    graph = report(seats=False)
    graph.cbCurrencies["USD"].setChecked(False)
    graph_bar = bars(graph)
    graph_bar.answers.append("grind")
    graph_bar.save_as()

    saved = json.loads(store.raw)["presets"][0]["criteria"]
    assert saved["seats"] == {"low": 2, "high": 6}
    assert saved["currencies"] == {"mode": "subset", "values": ["EUR"]}


def test_a_save_as_that_is_cancelled_writes_nothing(report, bars, store) -> None:
    source = report()
    source_bar = bars(source)

    source_bar.answers.append(None)  # the name dialog was cancelled
    source_bar.save_as()
    assert store.writes == 0 and store.raw is None

    source_bar.answers.extend(["Grind", "Grind"])
    source_bar.save_as()
    written, writes = store.raw, store.writes
    source_bar.confirm = lambda title, question: False  # type: ignore[method-assign]
    source_bar.save_as()
    assert store.raw == written and store.writes == writes


def test_a_write_that_fails_is_reported_and_changes_nothing(report, bars, store) -> None:
    source = report()
    source.sbSeats["to"].setValue(6)
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()
    written, writes = store.raw, store.writes

    store.fail = True
    source.sbSeats["to"].setValue(5)
    source_bar.update_selected()

    assert source_bar.messages and "could not be saved" in source_bar.messages[-1]
    assert store.raw == written and store.writes == writes


@pytest.fixture
def database_report(qtbot, fresh_db):
    """A report's sidebar with the controls the database itself fills in."""

    def build(*, seats: bool = True) -> Filters:
        widget = Filters(
            fresh_db,
            {"Heroes": True, "Games": True, "Limits": True, "Dates": True, "Seats": seats, "UseType": "ring"},
        )
        qtbot.addWidget(widget)
        return widget

    return build


def hand_ids(fresh_db, *, seats: dict, stakes: list[tuple[str, int]]) -> set[int]:
    """The hands a query for these seats and stakes selects: the reference to match."""
    cursor = fresh_db.get_cursor()
    any_stake = " OR ".join(["g.limitType = ? AND g.bigBlind = ?"] * len(stakes))
    cursor.execute(
        "SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId"
        f" WHERE g.maxSeats BETWEEN ? AND ? AND ({any_stake})",
        (seats["from"], seats["to"], *(value for stake in stakes for value in stake)),
    )
    return {row[0] for row in cursor.fetchall()}


def hand_id_of(fresh_db, site_hand_no: int) -> int:
    """The fpdb id of the imported hand the client numbered ``site_hand_no``."""
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands WHERE siteHandNo = ?", (site_hand_no,))
    return int(cursor.fetchone()[0])


def test_the_source_report_selects_the_same_hands_after_a_round_trip(
    importer, fresh_db, tmp_path, database_report, bars
) -> None:
    """Two six-max hands and a nine-max one; seats 2-6 must still hold afterwards (#1085)."""
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.50", "1.00"),
        stake_hands.cash_hand(2, "pl", "0.50", "1.00"),
        stake_hands.cash_hand(3, "nl", "0.50", "1.00").replace("6-max", "9-max"),
    )
    source = database_report()
    source.sbSeats["to"].setValue(6)  # seats 2-6; the stakes and the period stay at everything
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()
    six_max = {"from": 2, "to": 6}

    graph = database_report(seats=False)
    graph_bar = bars(graph)
    graph_bar.combo.setCurrentIndex(graph_bar.combo.findData(source_bar.selected().id))
    graph_bar._chosen(graph_bar.combo.currentIndex())
    graph.cbLimits["100pl"].setChecked(False)  # a field this report does show
    graph_bar.update_selected()

    reopened = database_report()  # the source report, opened again
    reopened_bar = bars(reopened)
    reopened_bar.combo.setCurrentIndex(reopened_bar.combo.findData(source_bar.selected().id))
    reopened_bar._chosen(reopened_bar.combo.currentIndex())

    reference = hand_ids(fresh_db, seats=six_max, stakes=[("nl", 100)])
    assert reference == {hand_id_of(fresh_db, 1)}  # the six-max no-limit hand, and nothing else
    assert reopened.getSeats() == six_max
    assert parse_stake_keys(reopened.getLimits()) == [("nl", 100)]
    assert hand_ids(fresh_db, seats=reopened.getSeats(), stakes=parse_stake_keys(reopened.getLimits())) == reference


# Previewing a preset before it is applied, and telling the association from a
# reset (#1089). Choosing is still an edit: no click on this bar loads anything.


def choose(widget: PresetBar, preset_id: str) -> None:
    """Choose a preset the way the selector does, without a popup."""
    widget.combo.setCurrentIndex(widget.combo.findData(preset_id))
    widget.combo.activated.emit(widget.combo.currentIndex())


def test_a_preview_names_the_changes_and_changes_nothing(report, bars) -> None:
    source = report()
    source.cbGames["holdem"].setChecked(False)
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()

    other = report()  # a sidebar still at everything
    other_bar = bars(other)
    other_bar.combo.setCurrentIndex(other_bar.combo.findData(source_bar.selected().id))

    other_bar.preview_selected()

    assert checked(other.cbGames) == ["holdem", "omahahi", "razz"]  # nothing was applied
    assert other_bar.notice.text().startswith("Will apply: Games")
    assert "Omaha Hi" in other_bar.detail.text() or "2 selected" in other_bar.detail.text()


def test_the_preview_is_a_line_and_the_details_are_the_whole_of_it(report, bars) -> None:
    source = report()
    source.cbGames["holdem"].setChecked(False)
    source.sbSeats["to"].setValue(6)
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()

    graph = report(seats=False)  # no seats control at all
    graph_bar = bars(graph)
    graph_bar.combo.setCurrentIndex(graph_bar.combo.findData(source_bar.selected().id))

    preview = graph_bar.preview()

    assert preview is not None and preview.partial
    assert preview.unsupported == ("Number of players",)
    assert graph_bar.details_button.isHidden()  # nothing has been shown yet
    choose(graph_bar, source_bar.selected().id)
    assert not graph_bar.details_button.isHidden()  # the whole of it is reachable
    assert graph_bar.detail.isHidden()  # and folded away
    graph_bar.details_button.setChecked(True)
    assert not graph_bar.detail.isHidden()
    assert "Number of players" in graph_bar.detail.text()
    assert graph_bar.notice.text().count("\n") == 0  # the line stays one line


def test_a_seat_constraint_is_partial_on_the_graph_viewer_before_any_refresh(report, bars, store) -> None:
    """The acceptance case: the mismatch is visible first, and no field disappears."""
    source = report()
    source.sbSeats["to"].setValue(6)  # seats 2-6
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()

    graph = report(seats=False)
    loads: list[int] = []
    graph.display["Button2"] = True
    graph.Button2 = type("B", (), {"click": lambda self: loads.append(1)})()  # type: ignore[assignment]
    graph_bar = bars(graph)
    graph_bar.combo.setCurrentIndex(graph_bar.combo.findData(source_bar.selected().id))

    graph_bar.preview_selected()  # before anything is loaded
    assert "Not available in this report: Number of players" in graph_bar.notice.text()

    choose(graph_bar, source_bar.selected().id)
    assert not loads  # choosing is still only an edit (#1087)

    saved = json.loads(store.raw)["presets"][0]["criteria"]
    assert saved["seats"] == {"low": 2, "high": 6}


def test_a_criterion_already_at_the_saved_value_says_so(report, bars) -> None:
    """A criterion the screen already holds is not a change: it says so, and it stays."""
    source = report()
    source.cbGames["holdem"].setChecked(False)
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()

    same = report()  # another sidebar on the same screen, already at what the preset holds
    same.cbGames["holdem"].setChecked(False)
    same_bar = bars(same)

    choose(same_bar, source_bar.selected().id)

    assert "Nothing would change" in same_bar.notice.text()
    assert "Will apply" not in same_bar.notice.text()
    assert "Games" in same_bar.detail.text()  # which ones, on request
    assert same_bar.detail.text().startswith("Already as saved:")
    assert checked(same.cbGames) == ["omahahi", "razz"]


def test_no_preset_detaches_without_resetting_the_filters(filters, preset_bar) -> None:
    preset_bar.answers.append("Grind")
    preset_bar.save_as()
    filters.cbCurrencies["USD"].setChecked(False)  # an edit made after choosing it

    choose(preset_bar, "")  # back to "No preset"

    assert preset_bar.selected() is None
    assert checked(filters.cbCurrencies) == ["EUR"]  # the filter is where the reader left it
    assert "Preset detached" in preset_bar.notice.text()
    assert "unchanged" in preset_bar.notice.text()

    filters.reset_filters()  # the report's own button puts everything back
    assert checked(filters.cbCurrencies) == ["EUR", "USD"]


def test_detaching_is_a_menu_action_of_its_own(filters, preset_bar) -> None:
    preset_bar.answers.append("Grind")
    preset_bar.save_as()
    assert preset_bar.actions_by_name["detach"].isEnabled()

    preset_bar.detach()

    assert preset_bar.combo.currentIndex() == 0
    assert preset_bar.actions_by_name["detach"].isEnabled() is False
    assert checked(filters.cbGames) == ["holdem", "omahahi", "razz"]


def test_previewing_choosing_and_detaching_never_query(report, bars) -> None:
    """The #1087 contract, stated for this bar: an edit is an edit until the report's button.

    A preview reads the preset, choosing sets the sidebar, detaching drops the
    association, and a box the user ticks is written back to the sidebar's own
    controls: none of them may load anything.
    """
    source = report()
    source.cbGames["holdem"].setChecked(False)
    source_bar = bars(source)
    source_bar.answers.append("Grind")
    source_bar.save_as()

    graph = report(seats=False)
    loads: list[int] = []
    graph.display["Button2"] = True
    graph.Button2 = type("B", (), {"click": lambda self: loads.append(1)})()  # type: ignore[assignment]
    graph_bar = bars(graph)
    graph_bar.combo.setCurrentIndex(graph_bar.combo.findData(source_bar.selected().id))

    graph_bar.preview_selected()
    choose(graph_bar, source_bar.selected().id)
    graph.cbGames["holdem"].setChecked(False)  # an edit of the sidebar's own controls
    graph_bar.detach()
    graph_bar.combo.setCurrentIndex(graph_bar.combo.findData(source_bar.selected().id))
    graph_bar.preview()

    assert not loads
