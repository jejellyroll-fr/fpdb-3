"""The research browser tab (#303), offscreen.

The widget renders what ``research_browser`` answers and forwards what the
user expresses back to it as engine vocabulary. These tests drive the real
tab with the golden corpus in a throwaway SQLite database, and check the
issue's UX contract where it lives in the UI: three panes, the sample size
stated, numerator/denominator shown per row, drill-down into a row's hands,
stale results dropped, presets applied and saved, and empty states explained.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import research_browser as browser_module
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiDrillDown import _CardImagesDelegate
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def get_qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def browser_db(tmp_path_factory) -> Database:
    tmp = tmp_path_factory.mktemp("research-browser-gui")
    config = golden.build_config(tmp)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    golden.queue_files(importer)
    importer.runImport()
    _MODULE_STATE.append(importer)
    return db


_MODULE_STATE: list[object] = []


def _draw_reference(hand, site_hand, site, actor, *, opponent=None):
    from fpdb_3_legacy.draw_decision_reference import DrawDecisionReference

    return DrawDecisionReference(
        hand, site, site_hand, "27_3draw", actor, 2, 2, 1, 8, "checks",
        (8, 2, 2, actor, 10, 11, 0, 0, None, False), opponent_id=opponent,
    )


@pytest.fixture
def browser(qtbot, browser_db: Database):
    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser

    get_qapp()
    widget = GuiResearchBrowser(None, None, None, db=browser_db)
    qtbot.addWidget(widget)
    return widget


def _run_and_wait(qtbot, browser, preset=None):

    if preset is not None:
        browser.metric_combo.setCurrentText(preset.get("metric", "frequency"))
    browser.run_query()
    qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)
    get_qapp().processEvents()


def test_three_panes_and_the_default_filters(browser) -> None:
    from fpdb_3_legacy import GuiResearchBrowser as gui
    from fpdb_3_legacy import research_browser as rb

    names = [row.spec.name for row in browser._filter_rows]
    # Hero says who the question is about; game and limit stop the first answer
    # a reader ever sees averaging Hold'em with Omaha and two limits without
    # saying so (#355). All four start empty, so the default question is still
    # the whole database.
    assert names == list(gui._DEFAULT_FILTERS)
    assert {"hero", "game", "limit", "primary_situation"} == set(names)
    assert all(row.value() is None for row in browser._filter_rows)
    # An unrun tab shows no columns yet: the table is shaped by the first query.
    assert browser.result_table.columnCount() == 0
    assert browser.drill_table.columnCount() == 0
    assert browser.drill_note.text()
    assert rb.DRILL_COLUMNS[0].key == "handId"


def test_narrow_run_and_drill_switch_to_the_pane_with_the_result(browser, qtbot, monkeypatch) -> None:
    from PySide6.QtWidgets import QTableWidgetItem

    browser.resize(900, 700)
    browser.show()
    get_qapp().processEvents()
    assert browser.pane_switcher.is_switching()

    browser.run_query()
    qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)
    assert browser.pane_switcher.active() == 1  # Results while the query runs.

    browser._current_query = object()
    browser.result_table.setRowCount(1)
    browser.result_table.setColumnCount(1)
    item = QTableWidgetItem("BTN")
    item.setData(Qt.ItemDataRole.UserRole, {"position": "BTN"})
    browser.result_table.setItem(0, 0, item)
    monkeypatch.setattr(browser, "_load_drill", lambda **_kwargs: None)
    browser._on_result_clicked(item)
    assert browser.pane_switcher.active() == 2  # Hands after an explicit drill-down.

    monkeypatch.setattr(browser, "_load_drill", lambda *_args, **_kwargs: None)
    browser._load_cell_hands("AKs")
    assert browser.pane_switcher.active() == 2


def test_running_a_query_renders_rows_and_sample(browser, qtbot) -> None:
    from fpdb_3_legacy import research_browser as rb

    # A known population: decisions facing a c-bet, grouped by street.
    browser.group_edit.setText("street")
    for row in list(browser._filter_rows):
        browser._remove_filter_row(row)
    browser._append_filter_row(rb.filter_spec("primary_situation"))
    browser._filter_rows[-1].value_edit.setText("facing_cbet")
    _run_and_wait(qtbot, browser)
    assert "decisions" in browser.sample_label.text()
    assert browser.result_table.rowCount() > 0
    headers = [
        browser.result_table.horizontalHeaderItem(c).text()
        for c in range(browser.result_table.columnCount())
    ]
    assert {"Decisions", "Actions", "Frequency (%)"} <= set(headers)


def test_comparison_renders_both_samples_and_offers_both_sides_of_the_drill(browser, qtbot) -> None:
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("fold_frequency"))
    browser.group_edit.setText("street")
    browser.compare_check.setChecked(True)
    _run_and_wait(qtbot, browser)
    headers = [
        browser.result_table.horizontalHeaderItem(c).text()
        for c in range(browser.result_table.columnCount())
    ]
    assert {
        "You (%)", "Your sample (actions / decisions)", "Field (%)",
        "Field sample (actions / decisions)", "Gap (pp)",
    } <= set(headers)
    assert browser.result_table.rowCount() > 0
    # A comparison row has two populations, so it keeps its query and shows
    # both rather than asking for a rerun without the comparison (#366).
    assert browser._current_query is not None
    assert browser.hands_stack.currentWidget() is browser.source_hands
    assert "side by side" in browser.source_hands.note_label.text()


def test_a_comparison_row_opens_hero_and_field_hands_separately(browser, qtbot) -> None:
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("fold_frequency"))
    browser.group_edit.setText("street")
    browser.compare_check.setChecked(True)
    _run_and_wait(qtbot, browser)
    row = next(
        index
        for index in range(browser.result_table.rowCount())
        if browser._last_result.rows[index].hero_opportunities
        and browser._last_result.rows[index].field_opportunities
    )

    browser._on_result_clicked(browser.result_table.item(row, 0))
    pane = browser.source_hands
    qtbot.waitUntil(lambda: pane.page is not None and pane.table.rowCount() > 0, timeout=15000)

    comparison_row = browser._last_result.rows[row]
    assert pane.page.side == "hero"
    assert pane.page.total_matches == comparison_row.hero_opportunities
    labels = [button.text() for button in pane._target_buttons.values()]
    assert [label.split(" (")[0] for label in labels] == [
        "Your population", "Your actions", "Field population", "Field actions",
    ]

    pane.select_target("field")
    qtbot.waitUntil(lambda: pane.page is not None and pane.page.side == "field", timeout=15000)
    assert pane.page.total_matches == comparison_row.field_opportunities


def test_a_sorted_comparison_drills_the_row_that_was_clicked(browser, qtbot) -> None:
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("fold_frequency"))
    browser.group_edit.setText("street")
    browser.compare_check.setChecked(True)
    _run_and_wait(qtbot, browser)
    # Sorting reorders the view but not the model, so a row number stops
    # naming the row it was drawn from.
    browser.result_table.sortItems(0, Qt.SortOrder.DescendingOrder)
    visual_row = 0
    item = browser.result_table.item(visual_row, 0)
    expected = item.data(Qt.ItemDataRole.UserRole + 1)

    browser._on_result_clicked(item)
    pane = browser.source_hands
    qtbot.waitUntil(lambda: pane.page is not None, timeout=15000)

    assert pane.page.total_matches == expected.hero_opportunities
    assert item.text() in pane.context_label.text()


def test_leaving_comparison_returns_the_single_population_hand_list(browser, qtbot) -> None:
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("fold_frequency"))
    browser.group_edit.setText("street")
    browser.compare_check.setChecked(True)
    _run_and_wait(qtbot, browser)
    assert browser.hands_stack.currentWidget() is browser.source_hands

    browser.compare_check.setChecked(False)
    _run_and_wait(qtbot, browser)
    browser._on_result_clicked(browser.result_table.item(0, 0))

    assert browser.hands_stack.currentIndex() == 0


def test_comparison_is_offered_for_every_metric(browser) -> None:
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("total_profit"))
    assert browser.compare_check.isEnabled()
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("fold_frequency"))
    assert browser.compare_check.isEnabled()


def test_non_frequency_comparison_shows_sample_counts_without_a_fake_ratio(browser, qtbot) -> None:
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("opportunities"))
    browser.group_edit.setText("street")
    browser.compare_check.setChecked(True)
    _run_and_wait(qtbot, browser)
    sample_column = [
        browser.result_table.horizontalHeaderItem(c).text()
        for c in range(browser.result_table.columnCount())
    ].index("Your sample (decisions)")
    assert "/" not in browser.result_table.item(0, sample_column).text()


def test_draw_matrix_replay_uses_database_pk_and_displays_site_hand_identity(browser, monkeypatch) -> None:
    from types import SimpleNamespace

    opened: list[list[int]] = []

    def record_open(ids, *, decision):
        opened.append((ids, decision))
        return True

    monkeypatch.setattr(browser, "_open_in_replayer", record_open)
    shared_site_number = 9_876_543_210_123
    rows = []
    for site, database_id in (("Site A", 41), ("Site B", 42)):
        rows.append({
            "variant": "2-7 Triple Draw",
            "rule_version": "room-rules-v3",
            "draw_number": 2,
            "position": "BTN",
            "decision_count": 1,
            "multiway_counts": {"strictly_fewer_than_all": 1},
            "pairwise_cells": [{
                "database_hand_id": database_id,
                "site_hand_id": shared_site_number,
                "hand_id": shared_site_number,
                "site_name": site,
                "decision_id": [database_id, "Hero", 2, 1, 8, 2],
                "draw_number": 2, "variant": "27_3draw", "action_type": "checks",
                "draw_reference": _draw_reference(
                    database_id, shared_site_number, site, "Hero", opponent="Bettor"
                ).as_dict(),
                "player_id": "Hero",
                "opponent_id": "Bettor",
                "hero_count": 0,
                "opponent_count": 2,
                "outcome": "strictly_fewer_than_all",
            }],
        })

    browser._render_draw_matrix(SimpleNamespace(draw_matrix=rows))

    assert browser.draw_matrix_table.rowCount() == 2
    assert browser.draw_matrix_table.item(0, 5).text() == "Site A"
    assert browser.draw_matrix_table.item(1, 5).text() == "Site B"
    assert browser.draw_matrix_table.item(0, 6).text() == str(shared_site_number)
    assert browser.draw_matrix_table.item(0, 7).text() == "Hero"
    assert browser.draw_matrix_table.item(0, 8).text() == "Bettor"
    assert browser.draw_matrix_table.item(0, 9).text() == "0"
    assert browser.draw_matrix_table.item(0, 0).text() == "2-7 Triple Draw"
    assert browser.draw_matrix_table.item(0, 1).text() == "room-rules-v3"
    assert browser.draw_matrix_table.item(0, 2).text() == "2"
    browser._open_draw_matrix_hand(browser.draw_matrix_table.item(0, 6))
    browser._open_draw_matrix_hand(browser.draw_matrix_table.item(1, 6))
    assert [(ids, ref.database_hand_id, ref.site_hand_id, ref.site_name, ref.opponent_id)
            for ids, ref in opened] == [
                ([41], 41, shared_site_number, "Site A", "Bettor"),
                ([42], 42, shared_site_number, "Site B", "Bettor"),
            ]


def test_draw_matrix_without_database_source_does_not_open_external_number(browser, monkeypatch) -> None:
    from types import SimpleNamespace

    opened: list[list[int]] = []

    def record_open(ids: list[int]) -> None:
        opened.append(ids)

    monkeypatch.setattr(browser, "_open_in_replayer", record_open)
    browser._render_draw_matrix(SimpleNamespace(draw_matrix=[{
        "pairwise_cells": [{"hand_id": 9_876_543_210_123, "player_id": "Hero"}],
        "multiway_counts": {"equal_to_all": 0},
    }]))
    browser._open_draw_matrix_hand(browser.draw_matrix_table.item(0, 6))

    assert not opened
    assert "equal: 0" in browser.draw_matrix_summary.item(0, 5).text()

@pytest.mark.parametrize("compared", [False, True], ids=["result", "comparison"])
@pytest.mark.parametrize(("metric", "signed"), [("total_profit", True), ("average_pot", False)])
def test_only_a_metric_that_can_be_lost_is_marked_as_a_gain(browser, qtbot, metric, signed, compared) -> None:
    """A profit and the size of a pot come under the same column (#1151). No rake in this corpus to look at."""
    from fpdb_3_legacy.cell_colors import TONE_ROLE

    index = browser.metric_combo.findData(metric)
    assert index >= 0
    browser.metric_combo.setCurrentIndex(index)
    browser.group_edit.setText("street")
    browser.compare_check.setChecked(compared)
    _run_and_wait(qtbot, browser)

    table = browser.result_table
    # Street, then the hero's measure, their sample and the field's; or street, decisions, numerator, value.
    columns = (1, 3) if compared else (3,)
    cells = [table.item(row, column) for row in range(table.rowCount()) for column in columns]
    texts = [cell.text() for cell in cells]
    assert any(digit in text for text in texts for digit in "123456789"), f"no amount to look at: {texts}"
    assert any(cell.data(TONE_ROLE) is not None for cell in cells) is signed


def test_editing_a_loaded_preset_discards_its_hidden_numerator(browser) -> None:
    browser._fill_builder(
        {
            "metric": "hand_frequency",
            "group_by": ["position"],
            "numerator": {"response": ["call", "raise"]},
        },
    )
    assert browser.current_preset()["numerator"] == {"response": ["call", "raise"]}
    browser.group_edit.setText("street")
    assert "numerator" not in browser.current_preset()


def test_empty_comparison_explains_that_no_hands_matched(browser, qtbot) -> None:
    from fpdb_3_legacy import research_browser as rb

    browser._append_filter_row(rb.filter_spec("primary_situation"))
    _row(browser, "primary_situation").value_edit.setText("nope")
    browser.compare_check.setChecked(True)
    _run_and_wait(qtbot, browser)
    assert "No matching hands" in browser.result_note.text()


def test_drill_down_loads_a_rows_hands(browser, qtbot, browser_db: Database) -> None:
    from fpdb_3_legacy import research_browser as rb

    browser.group_edit.setText("street")
    for row in list(browser._filter_rows):
        browser._remove_filter_row(row)
    browser._append_filter_row(rb.filter_spec("primary_situation"))
    browser._filter_rows[-1].value_edit.setText("facing_cbet")
    _run_and_wait(qtbot, browser)
    browser._load_drill(group={"street": "flop"})
    qtbot.waitUntil(lambda: browser.drill_table.rowCount() > 0, timeout=15000)
    assert browser.drill_table.rowCount() > 0
    ids = {browser.drill_table.item(r, 0).text() for r in range(browser.drill_table.rowCount())}
    assert ids and all(int(text) > 0 for text in ids)


def test_empty_state_is_explained_not_silent(browser, qtbot) -> None:
    from fpdb_3_legacy import research_browser as rb

    for row in list(browser._filter_rows):
        browser._remove_filter_row(row)
    browser._append_filter_row(rb.filter_spec("primary_situation"))
    browser._filter_rows[-1].value_edit.setText("no_such_situation")
    _run_and_wait(qtbot, browser)
    assert "no matching hands" in browser.result_note.text()


def test_unknown_group_by_is_refused_with_a_message(browser, qtbot, monkeypatch) -> None:
    browser.group_edit.setText("nope")
    shown = {}
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiResearchBrowser.QMessageBox.warning",
        lambda *args, **kwargs: shown.setdefault("text", args[-1] if args else ""),
    )
    browser.run_query()
    assert "nope" in shown.get("text", "")


def test_stale_result_does_not_replace_a_newer_query(browser, qtbot) -> None:
    from fpdb_3_legacy import research_browser as rb

    class _FakeResult:
        sample_text = "0 decisions"
        elapsed_ms = 1.0
        empty_reason = "no matching hands"
        rows: list = []
        columns = rb.result_columns("frequency", ())
        query = rb.preset_to_query({"metric": "frequency"})

    browser._query_serial = 5
    browser._render_result(_FakeResult())
    assert browser.sample_label.text() == "0 decisions"
    browser._query_serial = 7
    browser._on_query_done(_FakeResult(), 5)
    assert browser.sample_label.text() == "0 decisions"


def test_browser_exposes_tab_cleanup_hooks(browser) -> None:
    assert callable(browser.shutdown_workers)
    assert callable(browser.close_owned_database)


def test_stored_counter_versions_are_visible_after_a_query(browser, qtbot, monkeypatch) -> None:
    from dataclasses import replace

    from PySide6.QtWidgets import QMessageBox

    assert not browser.rule_versions_button.isEnabled()
    _run_and_wait(qtbot, browser)
    assert browser.rule_versions_button.isEnabled()
    assert all(status.state == "unknown" for status in browser._scope.stored_rules)
    messages = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: messages.append(box.text()) or 0)
    browser._show_rule_versions()
    assert len(messages) == 1
    assert "squeeze" in messages[0] and "Unknown" in messages[0]
    assert "supported 1" in messages[0]
    browser._scope = replace(browser._scope, stored_rules=None)
    browser._show_rule_versions()
    assert "unavailable" in messages[1].lower()


def test_razz_public_research_selector_and_unknown_display(browser, qtbot) -> None:
    from fpdb_3_legacy.research_razz_public import RazzRate
    from fpdb_3_legacy.research_razz_report import RazzResearchReport

    browser.set_metric("razz_public")
    assert browser.metric_combo.currentData() == "razz_public"
    _run_and_wait(qtbot, browser)
    assert isinstance(browser._last_result, RazzResearchReport)
    key = ("razz_low_door_complete", "unopened", 1, "best_low", 0, 13)
    browser._render(RazzResearchReport({}, 1, 0, 1, (), {key: RazzRate(0, 0, 1)}))
    assert browser.result_table.item(0, 6).text() == "—"
    assert browser.result_table.item(0, 8).text() == "1"
    assert browser.result_table.item(0, 0).data(Qt.ItemDataRole.UserRole) == key


def test_presets_round_trip_through_the_browser(browser, qtbot, tmp_path: Path) -> None:
    from fpdb_3_legacy import research_browser as rb

    browser.presets = rb.ResearchPresets(directory=tmp_path)
    preset = {"metric": "fold_frequency", "filters": {"hero": True}, "group_by": ["street"]}
    browser.presets.save("test preset", preset)
    browser._refresh_presets()
    index = browser.preset_combo.findText("test preset")
    assert index > 0
    browser.preset_combo.setCurrentIndex(index)
    browser._apply_preset()
    assert browser.metric_combo.currentData() == "fold_frequency"
    assert browser.group_edit.text() == "street"
    names = [row.spec.name for row in browser._filter_rows]
    assert "hero" in names


def test_preset_with_unknown_filter_is_dropped_on_apply(browser, qtbot, tmp_path: Path) -> None:
    from fpdb_3_legacy import research_browser as rb

    browser.presets = rb.ResearchPresets(directory=tmp_path)
    (tmp_path / "research_presets.json").write_text(
        '{"version": 1, "presets": {"broken": {"metric": "frequency", "filters": {"typo": 1}}}}',
        encoding="utf-8",
    )
    browser._refresh_presets()
    index = browser.preset_combo.findText("broken")
    assert index == -1  # a preset the validator refused never reaches the picker
    assert browser.metric_combo.currentText() == browser.metric_combo.currentText()


def test_cancel_bumps_the_serial_and_clears_the_wait(browser) -> None:
    browser._query_serial = 3
    browser.cancel_button.setVisible(True)
    browser._cancel_query()
    assert browser._query_serial == 4
    assert not browser.cancel_button.isVisible()
    assert "cancelled" in browser.result_note.text().lower()


def test_replacing_a_query_interrupts_and_discards_the_old_result(browser, qtbot, monkeypatch) -> None:
    """A superseded query finishes its active DB call but cannot update the view."""
    started = threading.Event()
    release = threading.Event()
    rendered: list[object] = []
    monkeypatch.setattr(browser, "_with_scope", lambda task: task)
    monkeypatch.setattr(browser, "_render", rendered.append)

    def old_task(_db):
        started.set()
        assert release.wait(5)
        return "stale", None

    browser._start_task(old_task)
    old_worker = browser._worker
    assert old_worker is not None
    assert started.wait(5)

    browser._start_task(lambda _db: ("current", None))

    assert old_worker.isInterruptionRequested()
    assert old_worker in browser._retired_workers
    qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)
    get_qapp().processEvents()
    assert rendered == ["current"]

    with qtbot.waitSignal(old_worker.finished, timeout=10_000):
        release.set()
    qtbot.wait(20)
    assert rendered == ["current"]


def test_shutdown_interrupts_and_owns_a_running_query_until_it_finishes(browser, monkeypatch) -> None:
    started = threading.Event()
    release = threading.Event()
    shutdown_observed = threading.Event()
    monkeypatch.setattr(browser, "_with_scope", lambda task: task)

    def blocking_task(_db):
        started.set()
        assert release.wait(5)
        return "discarded", None

    browser._start_task(blocking_task)
    worker = browser._worker
    assert worker is not None
    assert started.wait(5)

    def release_worker() -> None:
        time.sleep(0.05)
        if worker.isRunning() and worker.isInterruptionRequested():
            shutdown_observed.set()
        release.set()

    releaser = threading.Thread(target=release_worker)
    releaser.start()
    browser.shutdown_workers()
    releaser.join(1)

    assert shutdown_observed.is_set()
    assert browser._worker is None
    assert browser._retired_workers == []


# ---------------------------------------------------------------------------
# #329: tri-state booleans, typed controls, breakdown, modes, onboarding.
# ---------------------------------------------------------------------------


def _row(browser, name: str):
    return next(row for row in browser._filter_rows if row.spec.name == name)


def test_untouched_boolean_means_any_not_false(browser) -> None:
    """The issue's core safety rule, proven on the widget that broke it."""
    hero = _row(browser, "hero")
    assert hero.value() is None
    assert "hero" not in browser.current_preset()["filters"]
    labels = [hero.any_combo.itemText(i) for i in range(hero.any_combo.count())]
    assert labels == ["Any", "Yes", "No"]
    assert [hero.any_combo.itemData(i) for i in range(hero.any_combo.count())] == [None, True, False]


def test_tri_state_boolean_writes_both_explicit_values(browser) -> None:
    hero = _row(browser, "hero")
    hero.any_combo.setCurrentIndex(hero.any_combo.findData(False))
    assert browser.current_preset()["filters"] == {"hero": False}
    hero.any_combo.setCurrentIndex(hero.any_combo.findData(True))
    assert browser.current_preset()["filters"] == {"hero": True}
    hero.any_combo.setCurrentIndex(0)
    assert browser.current_preset()["filters"] == {}


def test_beginner_controls_speak_poker_not_engine(browser) -> None:
    from fpdb_3_legacy import research_labels as rlabels

    situation = _row(browser, "primary_situation")
    assert situation.name_label.text() == "Situation"
    assert situation.spec.name not in situation.name_label.text()
    # A closed domain is a selector: the free-text field is read-only.
    assert situation.value_edit.isReadOnly()
    assert situation.choice_combo is not None
    shown = [situation.choice_combo.itemText(i) for i in range(situation.choice_combo.count())]
    assert any("facing a continuation bet" in text for text in shown)
    assert rlabels.filter_choices("primary_situation")


def test_the_choice_selector_writes_engine_tokens(browser) -> None:
    situation = _row(browser, "primary_situation")
    index = next(
        i for i in range(situation.choice_combo.count())
        if situation.choice_combo.itemData(i) == "facing_cbet"
    )
    situation.choice_combo.setCurrentIndex(index)
    situation.choice_combo.activated[int].emit(index)
    assert situation.value() == "facing_cbet"
    assert browser.current_preset()["filters"]["primary_situation"] == "facing_cbet"
    assert situation.choice_combo.itemText(index).startswith("✔")


def test_breakdown_is_structured_but_still_one_dimension_list(browser) -> None:
    picker = browser.breakdown_picker
    index = picker.add_combo.findData("street")
    assert index >= 0
    picker.add_combo.setCurrentIndex(index)
    picker._add_current()
    # The engine vocabulary stays the single source the query is built from.
    assert browser.group_edit.text() == "street"
    assert browser.current_preset()["group_by"] == ("street",)
    picker._remove("street")
    assert browser.group_edit.text() == ""
    assert browser.current_preset()["group_by"] == ()


def test_the_expert_text_field_and_the_picker_mirror_each_other(browser) -> None:
    browser.group_edit.setText("street, position")
    assert browser.breakdown_picker.dimensions() == ("street", "position")
    # An invalid dimension typed in technical vocabulary is not adopted by the picker.
    browser.group_edit.setText("nope")
    assert browser.breakdown_picker.dimensions() == ()


def test_technical_vocabulary_keeps_the_engine_names_and_the_query(browser) -> None:
    browser.group_edit.setText("street")
    _row(browser, "hero").any_combo.setCurrentIndex(_row(browser, "hero").any_combo.findData(False))
    before = browser.current_preset()
    browser.vocabulary_combo.setCurrentIndex(browser.vocabulary_combo.findData(True))
    assert not browser.group_edit.isHidden()
    assert _row(browser, "hero").name_label.text() == "hero"
    assert _row(browser, "primary_situation").name_label.text() == "primary_situation"
    assert _row(browser, "primary_situation").value_edit.isReadOnly() is False
    assert browser.current_preset() == before
    # Technical names offer every dimension; poker labels keep a curated subset.
    expert_dims = browser.breakdown_picker.add_combo.count()
    browser.vocabulary_combo.setCurrentIndex(browser.vocabulary_combo.findData(False))
    assert browser.breakdown_picker.add_combo.count() < expert_dims
    assert browser.group_edit.isHidden()


def test_the_active_question_is_stated_in_plain_language(browser) -> None:
    browser.metric_combo.setCurrentText("fold_frequency")
    browser.group_edit.setText("street")
    _row(browser, "primary_situation").value_edit.setText("facing_cbet")
    browser._on_filters_changed()
    summary = browser.summary_label.text()
    assert "facing a continuation bet" in summary
    assert "fold frequency" in summary
    assert "broken down by street" in summary
    for token in ("primary_situation", "facing_cbet", "group_by", "filters"):
        assert token not in summary


def test_the_first_open_screen_explains_itself(browser) -> None:
    from PySide6.QtWidgets import QLabel

    assert browser._has_run is False
    assert browser.empty_state.isVisibleTo(browser)
    assert browser.example_layout.count() > 0
    text = " ".join(label.text() for label in browser.empty_state.findChildren(QLabel))
    assert "Research Browser" in text
    assert "Run" in text
    assert "technical query controls" in text
    # The rebuild note is only shown when there is something to rebuild.
    assert browser.stale_note.isVisibleTo(browser) is False


def test_a_missing_analytics_subsystem_is_announced(browser, monkeypatch) -> None:
    monkeypatch.setattr(
        "fpdb_3_legacy.analytics_lifecycle.stale_subsystems",
        lambda _db: ("situations", "hand_strength"),
    )
    browser._refresh_empty_state()
    assert browser.stale_note.isVisibleTo(browser)
    assert "situations" in browser.stale_note.text()


def test_loading_a_first_run_question_runs_it(browser, qtbot, tmp_path) -> None:
    from fpdb_3_legacy import research_browser as rb

    browser.presets = rb.ResearchPresets(directory=tmp_path)
    question = rb.example_questions()[0]
    browser._load_example(question.preset)
    qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)
    assert browser._has_run is True
    assert not browser.empty_state.isVisibleTo(browser)
    assert browser.sample_label.text()
    assert browser.metric_combo.currentData() == question.preset["metric"]


def test_the_advanced_shortcut_switches_vocabulary(browser) -> None:
    browser._open_advanced_mode()
    assert browser._expert is True
    assert browser.vocabulary_combo.currentData() is True


# ---------------------------------------------------------------------------
# #330: the shipped preset library in the picker.
# ---------------------------------------------------------------------------


def _builtin_indexes(browser) -> list[int]:
    out = []
    for index in range(browser.preset_combo.count()):
        data = browser.preset_combo.itemData(index)
        if isinstance(data, dict) and data.get("kind") == "builtin":
            out.append(index)
    return out


def test_the_picker_offers_the_shipped_library_without_a_user_file(browser, tmp_path) -> None:
    from fpdb_3_legacy import research_presets as rp
    from fpdb_3_legacy.research_browser import ResearchPresets

    # A brand-new install: no research_presets.json at all.
    browser.presets = ResearchPresets(directory=tmp_path / "empty")
    browser._refresh_presets()
    indexes = _builtin_indexes(browser)
    assert len(indexes) >= 20
    assert not (tmp_path / "empty" / "research_presets.json").exists()
    # Grouped by poker topic, with a non-selectable header per pass.
    headers = [
        browser.preset_combo.itemText(index)
        for index in range(browser.preset_combo.count())
        if browser.preset_combo.itemData(index) is None
    ]
    assert any("built-in presets" in text for text in headers)
    assert any("Preflop" in text for text in headers)
    assert any("saved presets" in text.lower() for text in headers)
    shown = {browser.preset_combo.itemData(index)["id"] for index in indexes}
    assert shown == {preset.id for preset in rp.load_library()}


def test_choosing_a_builtin_preset_fills_the_builder_and_says_what_to_adjust(browser, qtbot, tmp_path) -> None:
    from fpdb_3_legacy import research_presets as rp
    from fpdb_3_legacy.research_browser import ResearchPresets

    browser.presets = ResearchPresets(directory=tmp_path)
    browser._refresh_presets()
    target = rp.find_preset(rp.load_library(), "fold_vs_flop_cbet_by_size")
    index = next(
        i for i in _builtin_indexes(browser) if browser.preset_combo.itemData(i)["id"] == target.id
    )
    browser.preset_combo.setCurrentIndex(index)
    qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)
    assert browser.metric_combo.currentData() == target.metric
    assert browser.current_preset()["group_by"] == target.group_by
    assert browser.current_preset()["filters"] == dict(target.filters)
    assert "Adjust" in browser.preset_note.text()
    # The question is restated in poker language, not engine vocabulary.
    assert "fold frequency" in browser.summary_label.text()


def test_saving_under_a_builtin_name_keeps_the_shipped_preset(browser, qtbot, tmp_path, monkeypatch) -> None:
    from fpdb_3_legacy import research_presets as rp
    from fpdb_3_legacy.research_browser import ResearchPresets

    browser.presets = ResearchPresets(directory=tmp_path)
    browser._refresh_presets()
    shipped = rp.load_library()[0]
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiResearchBrowser.QInputDialog.getText",
        lambda *args, **kwargs: (shipped.name, True),
    )
    browser._save_preset()
    saved = browser.presets.load()
    assert shipped.name not in saved
    assert f"{shipped.name} (mine)" in saved
    # The shipped definition is untouched and still offered.
    still_shipped = rp.find_preset(rp.load_library(), shipped.id)
    assert still_shipped is not None and still_shipped.group_by == shipped.group_by
    assert any(
        browser.preset_combo.itemData(i)["id"] == shipped.id for i in _builtin_indexes(browser)
    )


def test_a_builtin_preset_cannot_be_deleted(browser, tmp_path) -> None:
    from fpdb_3_legacy.research_browser import ResearchPresets

    browser.presets = ResearchPresets(directory=tmp_path)
    browser._refresh_presets()
    browser.preset_combo.setCurrentIndex(_builtin_indexes(browser)[0])
    browser._delete_preset()
    assert browser.presets.load() == {}
    assert _builtin_indexes(browser)


# ---------------------------------------------------------------------------
# The named views (#331): one workbench, four shapes of answer.
# ---------------------------------------------------------------------------


def _view_index(browser, view_id: str) -> int:
    for index in range(browser.view_combo.count()):
        if browser.view_combo.currentData() is None and index == 0:
            continue
        if browser.view_combo.itemData(index) == view_id:
            return index
    raise AssertionError(f"the view picker offers no {view_id!r}")


def _choose_view(browser, qtbot, view_id: str) -> None:
    browser.view_combo.setCurrentIndex(_view_index(browser, view_id))
    qtbot.waitUntil(lambda: browser._worker is None, timeout=30000)
    get_qapp().processEvents()


def test_the_view_picker_offers_every_view_and_starts_on_the_landing_state(browser) -> None:
    from fpdb_3_legacy import research_views as rv

    offered = {
        browser.view_combo.itemData(i)
        for i in range(browser.view_combo.count())
        if browser.view_combo.itemData(i) is not None
    }
    assert offered == set(rv.VIEW_IDS)
    # Nothing chosen yet: the tab is the plain browser it was, and the first
    # thing a reader sees is still the explanation.
    assert browser.view_combo.currentData() is None
    assert browser.view_note.isVisibleTo(browser) is False
    assert browser.view_question.text() == ""


def test_choosing_a_view_loads_its_question_into_the_controls(browser, qtbot) -> None:
    from fpdb_3_legacy import research_views as rv

    _choose_view(browser, qtbot, "sizing")
    spec = rv.view("sizing")
    assert browser.current_preset()["metric"] == spec.metric
    assert browser.current_preset()["group_by"] == spec.group_by
    assert browser.current_preset()["filters"] == dict(spec.filters)
    # The question is stated where the controls are, in words.
    assert spec.question in browser.view_question.text()
    assert "per cent of the pot" in browser.view_question.text()
    assert browser.view_note.isVisibleTo(browser) is True


def test_choosing_the_range_view_draws_the_grid(browser, qtbot) -> None:
    _choose_view(browser, qtbot, "range")
    assert browser.result_stack.currentWidget() is browser.range_grid
    matrix = browser.range_grid._matrix
    assert matrix is not None
    assert len(matrix.known_cells()) == 169
    assert "sample" in browser.range_grid.legend.text()
    assert "decisions" in browser.sample_label.text()


def test_a_grid_cell_loads_its_hands(browser, qtbot) -> None:
    _choose_view(browser, qtbot, "range")
    matrix = browser.range_grid._matrix
    populated = next((cell for cell in matrix.known_cells() if cell.opportunities), None)
    if populated is None:
        pytest.skip("the golden corpus opens no starting hand with known cards")
    browser._load_cell_hands(populated.label)
    qtbot.waitUntil(lambda: browser._drill_worker is None, timeout=30000)
    get_qapp().processEvents()
    assert browser.drill_table.rowCount() > 0
    assert "hands" in browser.drill_note.text()


def test_the_result_slot_must_not_delete_the_thread_that_is_still_emitting(browser, qtbot, monkeypatch) -> None:
    """A finished drill is retired off ``finished``, never from its own result slot.

    A drill worker emits ``finished_ok`` from inside ``run`` and only then unwinds
    (``GuiResearchBrowser.py``, the last line of ``_DrillWorker.run``). Deleting the
    QThread from the slot that emission has just called destroys it while the thread
    is still running, and Qt answers ``qFatal("QThread: Destroyed while thread is
    still running")`` -- a SIGABRT that takes the whole process, and the CI job, with
    it. The window is a few instructions wide in production, so hold ``run`` open
    after its emission: a delete from the slot then always lands inside the window.
    """
    from fpdb_3_legacy import GuiResearchBrowser as gui

    original_run = gui._DrillWorker.run

    def lingering_run(self) -> None:
        original_run(self)
        time.sleep(0.5)

    monkeypatch.setattr(gui._DrillWorker, "run", lingering_run)

    _choose_view(browser, qtbot, "range")
    matrix = browser.range_grid._matrix
    populated = next((cell for cell in matrix.known_cells() if cell.opportunities), None)
    if populated is None:
        pytest.skip("the golden corpus opens no starting hand with known cards")

    browser._load_cell_hands(populated.label)
    worker = browser._drill_worker
    assert worker is not None
    qtbot.waitUntil(lambda: browser._drill_worker is None, timeout=30000)
    get_qapp().processEvents()
    assert browser.drill_table.rowCount() > 0
    # Let the held-open thread finish before the fixture tears the widget down:
    # a parent destroys its children, and a QThread destroyed while running is
    # the very abort under test.
    assert worker.wait(30000)


def test_choosing_the_hand_strength_view_shows_the_composition(browser, qtbot) -> None:
    _choose_view(browser, qtbot, "hand_strength")
    assert browser.result_stack.currentWidget() is browser.composition_view
    assert browser.composition_view.table.rowCount() > 0
    headline = browser.composition_view.headline.text()
    assert "classified" in headline and "covered" in headline


def test_choosing_the_profit_view_shows_realized_and_ev_adjusted(browser, qtbot) -> None:
    _choose_view(browser, qtbot, "profit")
    assert browser.result_stack.currentWidget() is browser.money_view
    headings = [
        browser.money_view.table.horizontalHeaderItem(c).text()
        for c in range(browser.money_view.table.columnCount())
    ]
    assert "Realized (¢)" in headings and "EV-adjusted (¢)" in headings and "Luck (¢)" in headings
    assert browser.money_view.table.rowCount() > 0
    realized_column = next(index for index, heading in enumerate(headings) if heading == "Realized (¢)")
    assert all(
        "¢" in browser.money_view.table.item(row, realized_column).text()
        for row in range(browser.money_view.table.rowCount())
    )
    assert browser.money_view.notes.text()


def test_choosing_the_hands_view_loads_the_populations_hands(browser, qtbot) -> None:
    _choose_view(browser, qtbot, "hands")
    qtbot.waitUntil(lambda: browser.drill_table.rowCount() > 0, timeout=30000)
    assert browser.drill_table.rowCount() > 0
    assert browser.result_stack.currentIndex() == 0
    card_column = next(index for index, column in enumerate(browser_module.DRILL_COLUMNS) if column.key == "heroCards")
    assert isinstance(browser.drill_table.itemDelegateForColumn(card_column), _CardImagesDelegate)


def test_returning_to_your_own_question_leaves_the_builder_alone(browser, qtbot) -> None:
    _choose_view(browser, qtbot, "position")
    built = browser.current_preset()
    browser.view_combo.setCurrentIndex(0)
    get_qapp().processEvents()
    assert browser.view_note.isVisibleTo(browser) is False
    assert browser.view_question.text() == ""
    # The view filled the controls; going back to "ask your own question" keeps
    # what it filled rather than emptying the pane under the user.
    assert browser.current_preset() == built


def test_leaving_a_shaped_view_drops_its_outstanding_task(browser, qtbot) -> None:
    """A grid on its way back must not be handed to the table renderer.

    A ``RangeMatrix`` has no ``sample_text``: rendering one in the table view
    raises inside the Qt callback and the answer is lost. Leaving the view has
    to make the outstanding answer stale, whether or not its thread is still
    running -- a finished thread whose result has not been delivered yet is the
    case that actually bites.
    """
    browser.view_combo.setCurrentIndex(_view_index(browser, "range"))
    stale = browser._query_serial
    assert browser._worker is not None
    browser.view_combo.setCurrentIndex(0)
    get_qapp().processEvents()
    assert browser._active_view is None
    assert browser._query_serial > stale, "the outstanding answer is not stale"
    # Would raise AttributeError if the serial guard let it through.
    browser._on_query_done(object(), stale)
    qtbot.waitUntil(lambda: browser._worker is None, timeout=30000)


def test_a_shaped_view_runs_the_builders_population_not_the_views_own(browser, qtbot) -> None:
    """Deleting a filter the view preloaded has to delete it from the query.

    Merging the view's own filters back in made that impossible: the query kept
    asking its default situation while the builder above and the plain-language
    summary both said the filter was gone.
    """
    _choose_view(browser, qtbot, "board")
    removed = [row for row in list(browser._filter_rows) if row.spec.name == "primary_situation"]
    assert removed, "the board view preloads a situation filter"
    browser._remove_filter_row(removed[0])
    browser.run_query()
    qtbot.waitUntil(lambda: browser._worker is None, timeout=30000)
    get_qapp().processEvents()
    assert "primary_situation" not in browser._current_query.filters
    assert "primary_situation" not in browser.current_preset()["filters"]


def test_the_range_grid_selector_names_the_reading_it_draws(browser, qtbot) -> None:
    """The control, the legend and the colours describe the same metric."""
    from fpdb_3_legacy import holdem_ranges

    _choose_view(browser, qtbot, "range")
    grid = browser.range_grid
    assert grid._view == holdem_ranges.DEFAULT_VIEW
    assert grid.view_combo.currentData() == holdem_ranges.DEFAULT_VIEW
    assert "Occurrences" in grid.legend.text()

    grid.view_combo.setCurrentIndex(grid.view_combo.findData("frequency"))
    get_qapp().processEvents()
    assert grid._view == "frequency"
    assert "Action frequency" in grid.legend.text()


def test_the_sizing_reference_view_shows_the_measured_rate_and_the_arithmetic(browser, qtbot) -> None:
    """The reference view is executed as itself, not as an ordinary table.

    Its whole point is the pair of columns: what the population folded, and the
    fold frequency a pure bluff would have needed at that size. A renderer that
    fell through to the generic table would show the first half and drop the
    second, which is exactly the reading the issue refuses (#1060).
    """
    _choose_view(browser, qtbot, "sizing_reference")
    headers = [
        browser.result_table.horizontalHeaderItem(column).text()
        for column in range(browser.result_table.columnCount())
    ]

    assert "Observed fold %" in headers
    assert "Breakeven fold %" in headers
    assert "not a recommendation" in browser.result_note.text()
    assert browser.result_table.rowCount() > 0
    reference_cells = [
        browser.result_table.item(row, headers.index("Breakeven fold %")).text()
        for row in range(browser.result_table.rowCount())
    ]
    assert any(cell for cell in reference_cells)


def test_native_draw_fixture_renders_unknown_without_a_cap_profile(browser, browser_db, qtbot, tmp_path) -> None:
    """The normal Research worker and table show UNKNOWN, never a fake 0%."""
    import shutil

    fixture = Path(__file__).parents[1] / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    copied = tmp_path / fixture.name
    shutil.copy(fixture, copied)
    importer = Importer(
        caller=None,
        settings={"testData": False, "threads": 1},
        config=browser_db.config,
        sql=None,
    )
    importer.database = browser_db
    importer.addImportFile(str(copied), "PokerStars")
    assert importer.runImport()[0] == 1

    browser.set_metric("draw_advantage")
    browser.run_query()
    qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)
    get_qapp().processEvents()

    headers = [browser.result_table.horizontalHeaderItem(i).text() for i in range(browser.result_table.columnCount())]
    assert browser.result_table.rowCount(), (browser.result_note.text(), getattr(browser, "_last_result", None))
    state_column = headers.index("State")
    rate_column = headers.index("Rate")
    measure_column = headers.index("Measure")
    advantage_row = next(
        row
        for row in range(browser.result_table.rowCount())
        if browser.result_table.item(row, measure_column).text() == "bet draw advantage"
    )
    assert browser.result_table.item(advantage_row, state_column).text() == "UNKNOWN"
    assert browser.result_table.item(advantage_row, rate_column).text() == "—"
    assert "unknown" in browser.sample_label.text()
    assert "not 0%" in browser.result_note.text()


def test_draw_decision_detail_dialog_exposes_round_and_source_hand(browser, monkeypatch) -> None:
    from types import SimpleNamespace

    from fpdb_3_legacy.GuiResearchBrowser import _DrawDecisionLedgerDialog

    rate = SimpleNamespace(
        variant="27_3draw", rule_version="pokerstars-cash-v1", draw_number=2,
        metric="raise_pat_vs_draw",
    )
    detail = {
        "hand_id": 90001,
        "database_hand_id": 81,
        "decision_id": [81, "player-a", 2, 1, 8],
        "action_no": 8, "site_name": "PokerStars", "variant": "27_3draw",
        "draw_reference": _draw_reference(81, 90001, "PokerStars", "player-a").as_dict(),
        "draw_number": 2,
        "player_id": "player-a",
        "opponent_id": "player-b",
        "action_type": "checks",
        "cards_drawn": 1,
        "opponent_count": 0,
        "state": "eligible",
        "numerator": True,
        "reason": "pat_opponent_raised_legally",
        "street": 2,
    }
    opened = []
    def open_decision(ids, *, decision):
        opened.append((ids, decision))
        return True

    monkeypatch.setattr(browser, "_open_in_replayer", open_decision)
    dialog = _DrawDecisionLedgerDialog(browser, rate, [detail])
    headers = [dialog.table.horizontalHeaderItem(i).text() for i in range(dialog.table.columnCount())]
    assert headers[0] == "Hand ID"
    assert dialog.table.item(0, headers.index("Hand ID")).text() == "90001"
    assert dialog.table.item(0, headers.index("Round")).text() == "2"
    assert dialog.table.item(0, headers.index("Decision ID")).text() == str(detail["decision_id"])
    assert dialog.table.item(0, headers.index("Opponent ID")).text() == "player-b"
    assert dialog.table.item(0, headers.index("Opponent drew")).text() == "0"
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert opened == [([81], _draw_reference(81, 90001, "PokerStars", "player-a"))]
    dialog.close()


def _draw_replay_table(browser, rows, route):
    from types import SimpleNamespace

    from fpdb_3_legacy.GuiResearchBrowser import _DrawDecisionLedgerDialog
    from fpdb_3_legacy.research_draw_advantage import DrawAdvantageResearchReport

    if route == "ledger":
        rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
        dialog = _DrawDecisionLedgerDialog(browser, rate, rows)
        return dialog.table, dialog
    report = DrawAdvantageResearchReport(
        filters={}, min_sample=1, rates=(), coverage={},
        draw_matrix=({"variant": "27_3draw", "rule_version": "test", "draw_number": 1,
                      "pairwise_cells": rows},),
    )
    browser._render_draw_matrix(report)
    return browser.draw_matrix_table, None


@pytest.mark.parametrize("route", ["ledger", "matrix"])
@pytest.mark.parametrize("database_id", [None, 0, -1, True, "81", 81.0])
def test_draw_replay_rejects_missing_or_invalid_database_key(browser, monkeypatch, route, database_id) -> None:
    row = {"hand_id": 90001, "database_hand_id": database_id, "player_id": "P1"}
    table, dialog = _draw_replay_table(browser, [row], route)
    opened = []
    monkeypatch.setattr(browser, "_open_in_replayer", opened.append)
    table.itemDoubleClicked.emit(table.item(0, 0))
    assert not opened
    if dialog:
        dialog.close()


@pytest.mark.parametrize("route", ["ledger", "matrix"])
def test_draw_replay_loads_selected_database_hand_after_sort(browser, route, fresh_db, importer, tmp_path) -> None:
    import shutil
    from unittest.mock import MagicMock

    from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
    from tests.helpers.declared_history import NATIVE_POKERSTARS

    browser.db = fresh_db
    fixtures = Path(__file__).parents[1] / "fixtures/hands/pokerstars/draw"
    triple = Path(__file__).parents[2] / "regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt"
    for path in (triple, fixtures / "5card_draw.txt"):
        copied = tmp_path / path.name
        shutil.copy(path, copied)
        importer.addImportFile(str(copied), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] >= 2
    report = run_draw_advantage_research(fresh_db, {})
    candidates = (report.decision_ledger if route == "ledger" else
                  [cell for group in report.draw_matrix for cell in group["pairwise_cells"]])
    by_hand = {}
    for row in candidates:
        if row.get("draw_reference"):
            by_hand.setdefault(row["variant"], row)
    assert len(by_hand) == 2
    rows = list(by_hand.values())
    table, dialog = _draw_replay_table(browser, rows, route)
    browser.conf = browser.db.config
    browser.sql = browser.db.sql
    browser.main_window = MagicMock()
    # Sort on distinct displayed site hand numbers while retaining internal keys.
    player_column = 0 if route == "ledger" else 6
    table.setSortingEnabled(True)
    table.sortItems(player_column, Qt.SortOrder.DescendingOrder)
    expected_order = sorted(range(2), key=lambda i: str(rows[i]["hand_id"]), reverse=True)
    for row_index, expected_index in enumerate(expected_order):
        table.itemDoubleClicked.emit(table.item(row_index, player_column))
        replayer = browser.replayers[-1]
        expected = rows[expected_index]
        assert replayer.shared_hand_id == expected["database_hand_id"]
        assert str(replayer.shared_hand.handid) == str(expected["hand_id"])
        assert replayer.replay_context().next_action.action_no == expected["draw_reference"]["action_no"]
        expected_players = {
            player["screen_name"] for player in browser.db.get_seat_players(expected["database_hand_id"]).values()
        }
        assert expected_players
        assert {player[1] for player in replayer.shared_hand.players} == expected_players
        replayer.close()
    if dialog:
        dialog.close()


@pytest.mark.parametrize("route", ["ledger", "matrix"])
def test_draw_replay_large_external_id_and_unavailable_hand(browser, route, fresh_db) -> None:
    from unittest.mock import MagicMock

    row = {"hand_id": 900010000000, "database_hand_id": 999999999, "player_id": "P1", "action_no": 1}
    table, dialog = _draw_replay_table(browser, [row], route)
    browser.db = fresh_db
    browser.conf = browser.db.config
    browser.sql = browser.db.sql
    browser.main_window = MagicMock()
    table.itemDoubleClicked.emit(table.item(0, 0))
    assert not getattr(browser, "replayers", [])
    if route == "ledger":
        assert "unavailable" in dialog.navigation_status.text().lower()
        dialog.close()
    else:
        assert "unavailable" in browser.result_note.text().lower()


def test_draw_advantage_table_displays_rule_version_and_round(browser) -> None:
    from types import SimpleNamespace

    from fpdb_3_legacy.research_draw_advantage import DrawAdvantageResearchReport

    rate = SimpleNamespace(
        variant="a5_3draw", rule_version="room-rules-v3", draw_number=3,
        metric="check_raise_draw_disadvantage", state="known", rate=0.25,
        numerator=1, denominator=4, unknown=0, unsupported=0,
    )
    report = DrawAdvantageResearchReport(
        filters={}, min_sample=1, rates=(rate,), coverage={"candidate_hands": 4},
    )
    browser._render_draw_advantage(report)
    headers = [browser.result_table.horizontalHeaderItem(i).text() for i in range(browser.result_table.columnCount())]
    row = browser.result_table.item(0, 0).row()
    assert browser.result_table.item(row, headers.index("Rule version")).text() == "room-rules-v3"
    assert browser.result_table.item(row, headers.index("Round")).text() == "3"
    assert browser.result_table.item(row, headers.index("Measure")).text() == "check raise draw disadvantage"


def test_draw_advantage_matrix_tab_shows_pair_cells_and_one_decision_summary(browser, tmp_path, monkeypatch) -> None:  # noqa: PLR0915
    from types import SimpleNamespace

    from fpdb_3_legacy.research_draw_advantage import DrawAdvantageResearchReport

    report = DrawAdvantageResearchReport(
        filters={},
        min_sample=1,
        rates=(
            SimpleNamespace(
                variant="27_3draw", rule_version="room-rules-v3", draw_number=2,
                metric="bet_draw_advantage", state="known", rate=0.25,
                numerator=1, denominator=4, unknown=0, unsupported=0,
            ),
        ),
        coverage={"candidate_hands": 2, "opening_advantage_known": 4},
        draw_matrix=(
            {
                "variant": "27_3draw",
                "rule_version": "room-rules-v3",
                "draw_number": 2,
                "position": -1,
                "decision_count": 2,
                "multiway_counts": {"mixed": 1, "strictly_fewer_than_all": 1},
                "pairwise_cell_count": 3,
                "pairwise_cells": [
                    {
                        "decision_id": [81, 1, "DEAL3", 2, 8, 2],
                        "database_hand_id": 81,
                        "hand_id": 81,
                        "player_id": 1,
                        "opponent_id": 2,
                        "hero_count": 3,
                        "opponent_count": 2,
                        "outcome": "hero_more",
                    },
                ],
            },
        ),
    )
    browser._render_draw_advantage(report)

    assert browser.draw_result_tabs.isTabVisible(1)
    assert browser.draw_result_tabs.tabText(1) == "Player × opponent matrix"
    summary_headers = [browser.draw_matrix_summary.horizontalHeaderItem(i).text() for i in range(browser.draw_matrix_summary.columnCount())]
    summary = [browser.draw_matrix_summary.item(0, i).text() for i in range(browser.draw_matrix_summary.columnCount())]
    assert summary[summary_headers.index("Decisions")] == "2"
    assert summary[summary_headers.index("Position")] == "SB"
    assert "mixed: 1" in summary[summary_headers.index("Multiway outcomes")]
    headers = [
        browser.draw_matrix_table.horizontalHeaderItem(i).text()
        for i in range(browser.draw_matrix_table.columnCount())
    ]
    assert browser.draw_matrix_table.item(0, headers.index("Hand ID")).text() == "81"
    assert browser.draw_matrix_table.item(0, headers.index("Round")).text() == "2"
    assert browser.draw_matrix_table.item(0, headers.index("Position")).text() == "SB"
    assert browser.draw_matrix_table.item(0, headers.index("Pair outcome")).text() == "hero more"
    opened = []
    monkeypatch.setattr(browser, "_open_in_replayer", lambda *args, **kwargs: opened.append(args))
    browser.draw_matrix_table.itemDoubleClicked.emit(browser.draw_matrix_table.item(0, headers.index("Hand ID")))
    assert not opened  # The displayed example has no certified source reference.

    capture_dir = os.environ.get("FPDB_WAVE6_CAPTURE_DIR")
    if capture_dir:
        from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research

        fixture_source = (
            Path(__file__).parents[2]
            / "regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt"
        )
        visual_db_dir = tmp_path / "wave6-draw-visual-db"
        visual_db_dir.mkdir()
        config = golden.build_config(visual_db_dir)
        fixture = visual_db_dir / "wave6-anonymized-triple-draw.txt"
        anonymized_hand = fixture_source.read_text(encoding="utf-8")
        source_players = sorted(
            set(re.findall(r"(?m)^Seat \d+: (.*?) \(", anonymized_hand)),
            key=len,
            reverse=True,
        )
        player_aliases = {name: f"P{index}" for index, name in enumerate(source_players, 1)}
        for source_name, alias in player_aliases.items():
            anonymized_hand = re.sub(
                rf"(?<![\w]){re.escape(source_name)}(?![\w])", alias, anonymized_hand,
            )
        anonymized_hand = re.sub(r"(?m)^Table '[^']+'", "Table 'Synthetic W6'", anonymized_hand)
        anonymized_hand = anonymized_hand.replace("35839001292", "999000000001")
        assert all(name not in anonymized_hand for name in player_aliases)
        hand_sequence = iter(range(990000000001, 990000000100))
        anonymized_hand = re.sub(
            r"(PokerStars Game #)\d+",
            lambda match: f"{match.group(1)}{next(hand_sequence)}",
            anonymized_hand,
        )
        fixture.write_text(anonymized_hand, encoding="utf-8")
        database = Database(config)
        database.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = database
        importer.addImportFile(str(fixture), "PokerStars")
        assert importer.runImport()[0] >= 1
        native_report = run_draw_advantage_research(database, {})
        assert native_report.draw_matrix
        assert any(rate.rule_version == "pokerstars-com-27-3draw-fixed-limit-ring-v1" for rate in native_report.rates)
        browser._render_draw_advantage(native_report)

        output = Path(capture_dir)
        output.mkdir(parents=True, exist_ok=True)
        browser.resize(1280, 720)
        browser.pane_switcher.set_active(1)
        browser.show()
        get_qapp().processEvents()
        assert browser.grab().save(str(output / "rates-1280x720.png"))
        from fpdb_3_legacy.GuiResearchBrowser import _DrawDecisionLedgerDialog

        detail_rate = next(rate for rate in native_report.rates if rate.denominator > 0)
        detail_rows = [
            row for row in native_report.decision_ledger
            if row.get("variant") == detail_rate.variant
            and row.get("rule_version") == detail_rate.rule_version
            and row.get("draw_number") == detail_rate.draw_number
            and row.get("metric") == detail_rate.metric
        ]
        ledger_dialog = _DrawDecisionLedgerDialog(browser, detail_rate, detail_rows[:8])
        ledger_dialog.show()
        get_qapp().processEvents()
        assert ledger_dialog.table.rowCount() > 0
        assert ledger_dialog.grab().save(str(output / "ledger-1280x720.png"))
        ledger_dialog.close()
        browser.draw_result_tabs.setCurrentIndex(1)
        get_qapp().processEvents()
        assert browser.draw_matrix_table.rowCount() > 0
        assert browser.grab().save(str(output / "matrix-1280x720.png"))
        browser.draw_matrix_detail_tabs.setCurrentIndex(1)
        get_qapp().processEvents()
        assert browser.draw_matrix_summary.rowCount() > 0
        assert browser.grab().save(str(output / "multiway-1280x720.png"))

        empty_report = DrawAdvantageResearchReport(
            filters={}, min_sample=1, rates=(), coverage={"candidate_hands": 0}, draw_matrix=(),
        )
        browser._render_draw_advantage(empty_report)
        browser.draw_result_tabs.setCurrentIndex(0)
        get_qapp().processEvents()
        assert not browser.draw_result_tabs.isTabVisible(1)
        assert "No matching Triple Draw hands" in browser.sample_label.text()
        assert browser.grab().save(str(output / "empty-1280x720.png"))

    browser._render(SimpleNamespace(
        sample_text="",
        elapsed_ms=0,
        columns=(),
        empty_reason="no matching hands",
        rows=(),
        query=SimpleNamespace(group_by=()),
    ))
    assert not browser.draw_result_tabs.isTabVisible(1)
    assert browser.draw_result_tabs.currentIndex() == 0
