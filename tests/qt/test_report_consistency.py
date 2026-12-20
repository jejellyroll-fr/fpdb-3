"""The draft, the request and the displayed results of the eight report screens (#1087).

``tests/qt/test_report_data.py`` says what each report shows for the corpus and
``tests/qt/test_report_matrix.py`` how it lays it out. This file asks the third question:
whether the filter sidebar, the request it sent and the results on screen describe the
same population. They are assembled through the same harness (``tools.report_screens``),
so every case runs on the report's own widgets and its own queries, and the expectations
are read off the report rather than from a mock of it.

The cases are the ones the issue lists: applying A then B with A answering late, a load
that fails, one that is cancelled, one that matches nothing, the automatic first load, the
Refresh button, a reset, removing an applied chip while another edit is pending, and a
rebuild after an import.
"""

from __future__ import annotations

import contextlib
from typing import Any

import pyqtgraph as pg
import pytest
from PySide6.QtCore import QDate

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.filter_model import FilterState, LoadStatus, PeriodValue, Selection
from tools import report_screens as screens
from tools.report_corpus import PROFILE, build_corpus, select_hero

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

SIZE = (1280, 800)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory):
    """One populated database for the whole module: importing it costs a couple of seconds."""
    return build_corpus(tmp_path_factory.mktemp("report-consistency"))


@pytest.fixture
def open_screen(corpus):
    """Open a report on the corpus, keep it alive for the test, and let it go afterwards."""
    opened: list[Any] = []

    def open_(name: str, *, load: bool = True) -> Any:
        assembly = screens.assemble(name, corpus, load=load)
        assembly.show(*SIZE)
        opened.append(assembly)
        return assembly

    yield open_
    for assembly in opened:
        screens.close(assembly)


def _published(assembly) -> tuple[Any, ...]:
    """The chips the screen publishes for what it shows, in order."""
    return assembly.page.filters.applied_chips()


def _displayed_generation(assembly) -> int:
    """The generation of the population the screen shows; 0 before it shows one."""
    displayed = assembly.page.filters.controller.displayed
    return displayed.generation if displayed is not None else 0


def _reload(assembly) -> None:
    """Refresh a screen and wait for the new population: four of them answer on a worker."""
    before = _displayed_generation(assembly)
    screens.reload(assembly)
    screens.settle(lambda: _displayed_generation(assembly) > before)


def _narrow_one_group(filters) -> str:
    """Uncheck one value of the first group that offers a choice; returns its criterion."""
    for criterion, _title, boxes, through_row in filters._chip_groups():
        offered = filters._offered_boxes(boxes, through_row=through_row)
        if len(offered) > 1:
            boxes[offered[0]].setChecked(False)
            return criterion
    raise AssertionError("this screen offers no multi-value criterion with a choice")


@contextlib.contextmanager
def _recorded_popups(monkeypatch):
    """Keep an empty-state popup off the screen: a test clicking a chip is outside the harness.

    ``tools.report_screens`` records those popups while it loads a screen; the cases below
    click the bar themselves, so the modal a report opens would wait for a reader that is
    not there.
    """
    popups: list[Any] = []
    monkeypatch.setattr(
        "fpdb_3_legacy.gui_empty_state.show_no_data", lambda *args, **_kwargs: popups.append(args)
    )
    yield popups


@pytest.mark.parametrize("name", sorted(screens.SCREENS))
def test_the_chips_describe_the_population_the_report_shows(name: str, open_screen) -> None:
    """Chips, hero and request agree, and nothing is left pending once a load succeeded."""
    assembly = open_screen(name)
    filters = assembly.page.filters
    controller = filters.controller

    assert controller.status is LoadStatus.LOADED, f"{assembly.name} never published its load"
    displayed = controller.displayed
    assert displayed is not None
    assert displayed.hero == filters.heroList.currentText()
    # One generation per load, and it is the one on screen.
    assert controller.requested is displayed
    assert filters.is_current_request(displayed)
    assert not filters.has_pending_changes(), "a load that went through leaves nothing pending"

    # The chips are the displayed state's own, criterion by criterion.
    frozen = filters.describe_population(displayed.state, displayed.hero)
    assert [chip.criterion for chip in _published(assembly)] == [chip.criterion for chip in frozen]
    assert [chip.text for chip in _published(assembly)] == [chip.text for chip in frozen]
    hero_chips = [chip for chip in _published(assembly) if chip.criterion == "hero"]
    assert len(hero_chips) == 1 and hero_chips[0].text == displayed.hero
    assert not hero_chips[0].removable

    # Narrow one criterion and load again: the bar, the request and the chips agree again.
    narrowed = _narrow_one_group(filters)
    _reload(assembly)
    current = filters.controller.displayed
    assert current is not None and current.generation == displayed.generation + 1
    assert narrowed in current.state.criteria()
    assert [chip.text for chip in assembly.chips_bar.chips] == [chip.text for chip in filters.applied_chips()]
    assert [chip.criterion for chip in assembly.chips_bar.chips].count(narrowed) == 1
    assert not filters.has_pending_changes()


def test_a_reload_of_the_same_filters_keeps_one_population_per_load(open_screen) -> None:
    """Refresh again: one more generation, the same chips, the same rows."""
    assembly = open_screen("tournament player stats")
    filters = assembly.page.filters
    first = filters.controller.displayed
    before = assembly.page.model.rowCount()

    _reload(assembly)

    second = filters.controller.displayed
    assert first is not None and second is not None
    assert second.generation == first.generation + 1, "one click, one request"
    assert second.state == first.state and second.hero == first.hero
    frozen = filters.describe_population(second.state, second.hero)
    assert [chip.text for chip in assembly.chips_bar.chips] == [chip.text for chip in frozen]
    assert assembly.page.model.rowCount() == before


def test_a_failed_reload_keeps_the_previous_view_and_says_so(open_screen) -> None:
    """No query runs when the filters resolve nobody: the plot, the chips and the rows stand."""
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    before = filters.controller.displayed
    shown = filters.applied_chips()
    plot = assembly.page.plot_widget.getPlotItem()
    canvas_notes = [item.textItem.toPlainText() for item in plot.items if isinstance(item, pg.TextItem)]
    assert any("Profit curves hidden: mixed currencies" in note for note in canvas_notes)

    filters.get_selected_players = lambda: []  # a hero the filters resolve to nobody
    screens.reload(assembly)

    assert assembly.popups, "the report loaded no data and said nothing"
    assert filters.controller.status is LoadStatus.FAILED
    assert filters.controller.displayed is before, "a failed load is not a new population"
    assert filters.applied_chips() == shown
    assert [chip.text for chip in assembly.chips_bar.chips] == [chip.text for chip in shown]
    assert assembly.chips_bar.status, "the bar says the last load failed"
    # The previous mixed-currency explanation is still the one on screen.
    current_notes = [item.textItem.toPlainText() for item in plot.items if isinstance(item, pg.TextItem)]
    assert current_notes == canvas_notes


def test_a_report_that_clears_its_view_for_a_failure_drops_the_chips(open_screen) -> None:
    """The Session Viewer tears its results down: an empty screen must not keep the chips."""
    assembly = open_screen("session viewer")
    filters = assembly.page.filters
    assert filters.applied_chips()

    filters.get_selected_players = lambda: []
    screens.reload(assembly)

    assert filters.controller.status is LoadStatus.FAILED
    assert not filters.applied_chips()
    assert not assembly.chips_bar.chips
    assert not filters.has_pending_changes(), "there is nothing on screen to be pending against"


def test_an_empty_population_has_its_own_applied_state(open_screen) -> None:
    """Valid filters that match no hand are an answer: the chips follow them, and say so."""
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    before = filters.controller.displayed

    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.CUSTOM))
    filters.start_date.setDate(QDate(2020, 1, 1))
    filters.end_date.setDate(QDate(2020, 1, 31))
    filters._sync_date_preset()  # pylint: disable=protected-access
    screens.reload(assembly)

    assert assembly.popups, "an empty population is reported to the reader"
    displayed = filters.controller.displayed
    assert displayed is not None and before is not None
    assert displayed is not before, "an empty result still replaces the population on screen"
    assert filters.controller.status is LoadStatus.LOADED, "empty is a result, not a failure"
    assert assembly.page.plot_widget is None
    assert displayed.state.get("period") == PeriodValue(dp.CUSTOM, "2020-01-01", "2020-01-31")
    assert any(chip.criterion == "period" for chip in assembly.chips_bar.chips)
    assert not filters.has_pending_changes()


def test_the_automatic_first_load_publishes_its_population(open_screen) -> None:
    """A tab that loads itself (#943) goes through the same request and the same chips."""
    assembly = open_screen("session viewer", load=False)
    filters = assembly.page.filters
    assert filters.controller.status is LoadStatus.IDLE
    assert not filters.applied_chips()

    _reload(assembly)  # the tab's own first show

    displayed = filters.controller.displayed
    assert displayed is not None and displayed.generation == 1
    assert filters.controller.status is LoadStatus.LOADED
    assert [chip.criterion for chip in _published(assembly)], "an automatic load publishes its chips too"


def test_a_reset_is_pending_until_the_next_apply(open_screen) -> None:
    """Reset is an edit: the results, and their chips, stay until the reader applies it."""
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    screens.select_currency(filters, "EUR")
    screens.reload(assembly)
    shown = filters.applied_chips()
    displayed = filters.controller.displayed

    filters.reset_filters()

    assert filters.applied_chips() == shown, "the results on screen are still the applied ones"
    assert filters.controller.displayed is displayed
    assert filters.has_pending_changes(), "Reset is not applied until Apply"

    _reload(assembly)
    assert filters.controller.displayed is not displayed
    assert filters.has_pending_changes() is False


def test_removing_an_applied_chip_re_reads_the_display_on_screen(open_screen) -> None:
    """A chip removal loads what is on screen minus that criterion, and keeps other edits pending."""
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    displayed = filters.controller.displayed
    assert displayed is not None and "games" in displayed.state.criteria()

    # An edit elsewhere, which the chip removal must not query nor commit.
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))

    assembly.chips_bar.chipRemoveRequested.emit("games")

    request = filters.controller.requested
    assert request is not None
    assert request.state.get("games") == Selection.all(), "the criterion is back to its default"
    assert request.state.get("period") == displayed.state.get("period"), "the edit is not queried"
    assert filters.date_preset.currentData() == dp.THIS_YEAR
    assert filters.has_pending_changes(), "the edit stays pending"
    assert not any(chip.criterion == "games" for chip in _published(assembly))


def test_the_report_queries_the_population_a_chip_removal_prepared(open_screen, monkeypatch) -> None:
    """The reload asks for what is on screen, not for the edits waiting in the widgets.

    After a load in USD, changing the draft to another currency and another period and then
    removing a chip must re-read the *displayed* population: the currency and the dates the
    query binds are the ones on screen, and the edits stay pending (#1087).
    """
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    displayed = filters.controller.displayed
    assert displayed is not None and "games" in displayed.state.criteria()
    offered_currencies = [c for c in filters.cbCurrencies if filters.cbCurrencies[c].isEnabled()]
    assert len(offered_currencies) > 1, "this corpus offers one currency, so nothing can be excluded"
    queries: list[tuple[tuple[Any, ...], tuple[str, str]]] = []

    def record(*args: Any) -> tuple[None, None, None, None, None, tuple[str, ...]]:
        queries.append((args, filters.getDates()))
        return (None, None, None, None, None, ())

    monkeypatch.setattr(assembly.page, "getRingProfitGraph", record)

    # Two edits elsewhere, neither applied: another currency, another period.
    filters.cbCurrencies[offered_currencies[0]].setChecked(False)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))

    with _recorded_popups(monkeypatch):
        assembly.chips_bar.chipRemoveRequested.emit("games")

    assert queries, "the report ran no query"
    (players, _sites, _limits, _games, currencies, _units), dates = queries[0]
    assert players, "the query names no player: the hero of the load was lost"
    assert currencies == offered_currencies, "the query read the draft's currency, not the one on screen"
    assert dates == displayed.window, "the query read the draft's dates, not the one on screen"
    request = filters.controller.requested
    assert request is not None
    assert request.window == displayed.window
    # The edits are still the reader's, waiting for their own Apply.
    assert filters.has_pending_changes()
    assert not filters.cbCurrencies[offered_currencies[0]].isChecked()


def test_a_chip_removal_after_a_failed_load_reads_the_results_on_screen(open_screen, monkeypatch) -> None:
    """A failed load's criteria are nobody's edit: removing a chip re-reads what is displayed.

    A is on screen, B fails, and the chip belongs to A: the removal must load "A minus that
    criterion", not "B minus it", or the failed load's filters would be committed in silence
    (#1087).
    """
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    shown = filters.controller.displayed
    assert shown is not None and "games" in shown.state.criteria()

    # A load the reader asked for, with another period, which produces no result.
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))
    filters.get_selected_players = lambda: []  # a hero the filters resolve to nobody
    screens.reload(assembly)
    failed = filters.controller.requested
    assert filters.controller.status is LoadStatus.FAILED
    assert failed is not None and failed is not shown
    assert failed.state.get("period") != shown.state.get("period"), "the failed load carried the edit"

    with _recorded_popups(monkeypatch):
        assembly.chips_bar.chipRemoveRequested.emit("games")

    request = filters.controller.requested
    assert request is not None and request is not failed
    assert request.state.get("period") == shown.state.get("period"), "the failed load's period is not an edit"
    assert request.window == shown.window
    assert request.state.get("games") == Selection.all(), "the criterion is back to its default"


def test_a_late_answer_from_the_worker_cannot_replace_a_newer_population(open_screen) -> None:
    """The Session Viewer answers on a thread: the first click's answer must be dropped."""
    assembly = open_screen("session viewer")
    filters = assembly.page.filters
    page = assembly.page

    page.refreshStats(None)  # A
    first = filters.controller.requested
    screens.select_currency(filters, "USD")
    page.refreshStats(None)  # B
    second = filters.controller.requested
    assert first is not None and second is not None and second.generation == first.generation + 1

    screens.settle(lambda: filters.controller.status is LoadStatus.LOADED, timeout_ms=5000)
    displayed = filters.controller.displayed
    assert displayed is not None and displayed.generation == second.generation
    assert not filters.is_current_request(first)


def test_a_closed_tab_stops_publishing(open_screen) -> None:
    """Closing a tab cancels its request: the answer it was waiting for is nobody's view."""
    assembly = open_screen("session viewer")
    filters = assembly.page.filters
    request = filters.controller.requested
    assert request is not None
    assembly.page.shutdown_workers()
    assert filters.controller.status is LoadStatus.CANCELLED
    assert not filters.mark_displayed(request), "a cancelled request cannot become the view"


def test_switching_between_reports_keeps_each_tabs_population(open_screen) -> None:
    """Two tabs, two sidebars: a load in one must not touch the other's chips or request."""
    graph = open_screen("graph viewer")
    session = open_screen("session viewer")
    graph_filters = graph.page.filters
    session_filters = session.page.filters
    graph_filters.cbCurrencies["USD"].setChecked(False)
    screens.reload(graph)
    graph_displayed = graph_filters.controller.displayed
    graph_chips = graph_filters.applied_chips()

    screens.reload(session)  # the other tab loads

    assert graph_filters.controller.displayed is graph_displayed
    assert graph_filters.applied_chips() == graph_chips
    assert session_filters.controller.displayed is not None
    assert session_filters.controller.displayed is not graph_displayed


def test_a_rebuild_after_an_import_keeps_the_hero_the_period_and_the_selection(open_screen) -> None:
    """Rebuilding the controls for new options must not widen the report to everybody (#1087)."""
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    assert filters.heroList.count() > 1, "the corpus offers more than one hero"
    filters.heroList.setCurrentIndex(0)  # start from another hero, so the rebuild has one to keep
    select_hero(filters)
    hero_profile = filters.heroList.currentData()
    assert hero_profile is not None and hero_profile[0] == "profile"

    offered = [key for key, box in filters.cbGames.items() if box.isChecked()]
    assert len(offered) > 1, "the corpus offers more than one game to the hero"
    for key in offered[1:]:
        filters.cbGames[key].setChecked(False)
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.THIS_YEAR))
    screens.reload(assembly)

    filters.rebuild()
    screens.settle()

    assert filters.heroList.currentData() == hero_profile, "the hero must survive the rebuild"
    assert filters.date_preset.currentData() == dp.THIS_YEAR
    at_least = [key for key, box in filters.cbGames.items() if box.isChecked()]
    assert at_least == [offered[0]], "a subset never widens to All after a rebuild"
    assert filters.missing_values == {}

    _reload(assembly)  # the import invalidated the tab: it loads again with the same filters
    displayed = filters.controller.displayed
    assert displayed is not None and displayed.hero == filters._current_hero()
    assert filters.controller.status is LoadStatus.LOADED


def test_a_value_the_database_no_longer_offers_shrinks_and_is_reported(open_screen) -> None:
    """A lost value is reported, and a subset that loses everything never becomes All."""
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    offered = [key for key, box in filters.cbGames.items() if box.isChecked()]
    assert len(offered) > 1

    filters._restore_selection((filters.heroList.currentData(), _games_state([offered[0], "gone"])))
    assert [key for key, box in filters.cbGames.items() if box.isChecked()] == [offered[0]]
    assert filters.missing_values == {"games": ("gone",)}
    assert filters.status_text(), "the bar says the value the database no longer offers"

    filters._restore_selection((filters.heroList.currentData(), _games_state(["gone", "also gone"])))
    assert not any(box.isChecked() for box in filters.cbGames.values()), "nothing left is nothing selected"
    assert filters.missing_values == {"games": ("gone", "also gone")}


def test_capturing_a_preset_after_a_chip_clear_keeps_the_screens_criteria(open_screen) -> None:
    """Clearing a chip leaves the preset capture exactly as it was: what a screen shows (#1085)."""
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters

    before = filters.capture_edit()
    assembly.chips_bar.chipRemoveRequested.emit("games")
    after = filters.capture_edit()

    assert after.options == before.options, "the values this screen offers did not change"
    assert "seats" not in after.state.criteria(), "a screen without a seats control never claims one"
    assert "period" in after.state.criteria()


def _games_state(values: list[str]) -> FilterState:
    """A filter state whose games criterion is ``values``."""
    return FilterState.of({"games": Selection.subset(values), "period": PeriodValue(dp.ALL_HISTORY)})


def test_the_alias_hero_of_a_room_is_the_hero_the_request_carries(open_screen) -> None:
    """The hand viewers resolve one room alias: the request and the chip name that same hero."""
    assembly = open_screen("hand viewer")
    filters = assembly.page.filters
    displayed = filters.controller.displayed
    assert displayed is not None
    assert displayed.hero == filters.heroList.currentText()
    assert filters.controller.status is LoadStatus.LOADED
    assert any(chip.criterion == "hero" and chip.text == displayed.hero for chip in _published(assembly))
    assert not filters.has_pending_changes()


def test_the_hero_profile_spanning_two_rooms_is_one_population(open_screen) -> None:
    """The profile plays in both rooms: the request carries it, and the chips name it once."""
    assembly = open_screen("ring player stats")
    filters = assembly.page.filters
    select_hero(filters)
    _reload(assembly)

    displayed = filters.controller.displayed
    assert displayed is not None
    assert displayed.hero == filters.heroList.currentText()
    assert PROFILE in displayed.hero, "the profile the corpus selects is the one the request names"
    hero_chips = [chip for chip in _published(assembly) if chip.criterion == "hero"]
    assert [chip.text for chip in hero_chips] == [displayed.hero]
    # Both rooms are read for the profile, so neither narrows the population.
    assert "sites" not in displayed.state.criteria() or displayed.state.get("sites") == Selection.all()
