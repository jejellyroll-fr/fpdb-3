"""Source-bound NLHE explanations, using public synthetic histories."""

import shutil
from dataclasses import replace

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_decision_explanations import (
    OPENER_FOLD_TO_THREE_BET,
    OPENER_FOUR_BET,
    ExplanationHandle,
    verify_reference,
)
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.test_wave3_preflop_decisions import FIXTURES


@pytest.fixture
def store(importer, fresh_db, tmp_path):
    for number in ("99000000005", "99000000007", "99000000011"):
        path = tmp_path / (number + ".txt")
        shutil.copyfile(FIXTURES / path.name, path)
        importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
        assert importer.runImport()[0] > 0
    return fresh_db


def test_source_bound_rates(store, legacy_config):
    fold = ExplanationHandle(store, {}, OPENER_FOLD_TO_THREE_BET, batch_size=1)
    four = ExplanationHandle(store, {}, OPENER_FOUR_BET, batch_size=2)
    try:
        fold_rows, four_rows = fold.page(), four.page()
        row = next(r for r in fold_rows if r["reference"] and r["reference"]["site_hand"] == "99000000005")
        other = next(r for r in four_rows if r["database_hand_id"] == row["database_hand_id"])
        assert (row["state"], row["numerator"]) == ("eligible", True)
        assert (other["state"], other["reason"]) == ("excluded", "no_responsive_opponent")
        from fpdb_3_legacy.research_decision_explanations import DecisionReference
        ref = DecisionReference(**row["reference"])
        hand = hand_factory(ref.database_hand_id, legacy_config, store)
        assert verify_reference(hand, ref)
        assert not verify_reference(hand, replace(ref, action_no=ref.action_no - 1))
        assert not verify_reference(hand, replace(ref, room="another room"))
        assert not verify_reference(hand, replace(ref, source_prefix="stale"))
        assert fold.numerator <= fold.counts["eligible"]
        assert fold.page(0, 1) == fold_rows[:1]
    finally:
        fold.close()
        four.close()


def test_cancel_and_filter(store):
    with pytest.raises(InterruptedError):
        ExplanationHandle(store, {}, OPENER_FOUR_BET, cancelled=lambda: True)
    empty = ExplanationHandle(store, {"player": ["absent"]}, OPENER_FOUR_BET)
    try:
        assert empty.rate is None and empty.candidates == 0
    finally:
        empty.close()


@pytest.mark.parametrize("key", ["draw_number", "cards_drawn", "draw_count_known"])
def test_draw_filters_are_rejected(store, key):
    with pytest.raises(ValueError, match="draw filters"):
        ExplanationHandle(store, {key: (1, 1)}, OPENER_FOUR_BET)


def test_missing_selected_action_cannot_disappear(store, legacy_config):
    from fpdb_3_legacy.research_decision_explanations import explain_hand

    handle = ExplanationHandle(store, {}, OPENER_FOLD_TO_THREE_BET)
    try:
        row = handle.page()[0]
        hand = hand_factory(row["database_hand_id"], legacy_config, store)
        with pytest.raises(ValueError, match="Selected decision identity"):
            explain_hand(hand, row["database_hand_id"], {("missing", 99999)}, OPENER_FOUR_BET, handle.snapshot)
    finally:
        handle.close()


@pytest.mark.qt
def test_research_widget_and_replay(store, legacy_config, qtbot):
    from unittest.mock import MagicMock

    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser

    legacy_config.graphics_path = Configuration.GRAPHICS_PATH
    legacy_config.ui.deck_type = "simple"
    legacy_config.ui.card_back = "back03"
    browser = GuiResearchBrowser(legacy_config, store.sql, MagicMock(), db=store)
    qtbot.addWidget(browser)
    handle = ExplanationHandle(store, {}, OPENER_FOLD_TO_THREE_BET, batch_size=1)
    browser._explanation_handle = handle
    browser._render(handle)
    browser.result_table.setSortingEnabled(True)
    browser._on_result_clicked(browser.result_table.item(0, 0))
    dialog = browser._explanation_dialog
    assert dialog is not None
    assert dialog.table.rowCount() == handle.candidates
    dialog.table.selectRow(0)
    import os
    if output := os.environ.get("FPDB_EXPLANATION_SCREENSHOT"):
        dialog.show()
        qtbot.wait(100)
        assert dialog.grab().save(output)
    assert dialog.open_button.isEnabled()
    dialog._open()
    assert browser.replayers
    replay = browser.replayers[-1]
    ref = dialog.rows[0]["reference"]
    assert replay.replay_context().next_action.action_no == ref["action_no"]
    assert replay.replay_context().next_action.actor == ref["player"]
    replay.close()
    qtbot.waitUntil(lambda: replay not in browser.replayers)
    assert dialog.table.currentRow() == 0
    dialog.close()
    handle.close()
    browser._explanation_handle = None


@pytest.mark.qt
def test_replay_return_restores_exact_page_and_decision(qtbot):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from PySide6.QtWidgets import QWidget

    from fpdb_3_legacy.research_decision_dialog import ResearchExplanationDialog
    from fpdb_3_legacy.research_decision_explanations import VERSIONS

    def row(index):
        reference = dict(database_hand_id=1, room="test", site_hand="1", player="A", seat=1,
                         street="PREFLOP", action_no=index + 1, street_index=index,
                         source_prefix=str(index), metric=OPENER_FOUR_BET,
                         rule_version=VERSIONS[OPENER_FOUR_BET], snapshot="test")
        return dict(database_hand_id=1, player="A", action_no=index + 1, observed="calls",
                    state="eligible", reason="legal_four_bet_opportunity", reference=reference)

    handle = SimpleNamespace(_closed=False, metric=OPENER_FOUR_BET, candidates=102, hands=1,
                             snapshot="test", filters={}, page=lambda offset, limit: [
                                 row(i) for i in range(offset, min(offset + limit, 102))
                             ])
    browser = QWidget()
    browser._open_in_replayer = MagicMock(return_value=True)
    qtbot.addWidget(browser)
    dialog = ResearchExplanationDialog(browser, handle)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._page(100)
    dialog.table.selectRow(1)
    dialog._open()
    callback = browser._open_in_replayer.call_args.kwargs["on_replay_closed"]
    dialog._page(0)
    callback()
    assert dialog.offset == 100
    assert dialog.table.currentRow() == 1
    handle._closed = True
    dialog._page(0)
    callback()
    assert dialog.offset == 100


def test_independent_partition_and_mutation_controls():
    """A fixed oracle checks identities and reasons as well as aggregate counts."""
    from collections import Counter
    from types import SimpleNamespace

    from fpdb_3_legacy.research_decision_explanations import _classification

    legal = SimpleNamespace(source_id=True, can_raise=True, responders=("Villain",), remaining_stack=10, to_call=1)
    excluded = SimpleNamespace(source_id=True, can_raise=False, responders=(), remaining_stack=1, to_call=1)
    unknown = SimpleNamespace(source_id=True, can_raise=None)
    rows = []
    for i in range(200):
        decision = legal if i < 160 else excluded if i < 195 else unknown
        action = "raises" if i < 30 else "folds"
        state, reason, event = _classification(OPENER_FOUR_BET, decision, True, action, None)
        rows.append((i, state, reason, event, f"source-{i}"))

    def check(items):
        assert len(items) == len({row[0] for row in items}) == 200
        for i, state, reason, event, source in items:
            expected = ("eligible", "legal_four_bet_opportunity", i < 30) if i < 160 else (
                ("excluded", "no_responsive_opponent", False) if i < 195
                else ("unknown", "unknown_raise_rights", False)
            )
            assert (state, reason, event) == expected
            assert source == f"source-{i}"
        counts = Counter(row[1] for row in items)
        assert counts == {"eligible": 160, "excluded": 35, "unknown": 5}
        assert sum(row[3] for row in items) / counts["eligible"] == 0.1875

    check(rows)
    for index, replacement in (
        (0, (0, "eligible", "wrong reason", True, "source-0")),
        (1, (1, "eligible", "legal_four_bet_opportunity", True, "source-2")),
        (2, rows[1]),
        (100, (100, "excluded", "no_responsive_opponent", False, "source-100")),
    ):
        changed = list(rows)
        changed[index] = replacement
        if index == 100:
            changed[160] = (160, "eligible", "legal_four_bet_opportunity", False, "source-160")
        with pytest.raises(AssertionError):
            check(changed)


def test_zero_and_unknown_rights():
    from types import SimpleNamespace

    from fpdb_3_legacy.research_decision_explanations import _classification

    decision = SimpleNamespace(source_id=True, can_fold=True, can_raise=False, responders=(), remaining_stack=5, to_call=1)
    assert _classification(OPENER_FOLD_TO_THREE_BET, decision, True, "calls", None) == (
        "eligible", "legal_fold_response", False
    )
    assert _classification(OPENER_FOUR_BET, decision, True, "folds", None) == (
        "excluded", "no_responsive_opponent", False
    )
    decision.can_fold = None
    assert _classification(OPENER_FOLD_TO_THREE_BET, decision, True, "folds", None)[0] == "unknown"
    assert _classification(OPENER_FOUR_BET, None, False, "folds", "unsupported_betting_structure")[0] == "unsupported"


def test_changed_saved_action_refused(store, legacy_config):
    from fpdb_3_legacy.research_decision_explanations import DecisionReference

    handle = ExplanationHandle(store, {}, OPENER_FOLD_TO_THREE_BET)
    try:
        ref = DecisionReference(**handle.page(0, 1)[0]["reference"])
        cursor = store.get_cursor()
        cursor.execute("UPDATE HandsActions SET streetActionNo = streetActionNo + 100 "
                       "WHERE handId = ? AND actionNo = ?", (ref.database_hand_id, ref.action_no))
        store.commit()
        changed = hand_factory(ref.database_hand_id, legacy_config, store)
        assert not verify_reference(changed, ref)
    finally:
        handle.close()


def test_minimum_sample_and_cutoff(store):
    short = ExplanationHandle(store, {"hand_before": "2000-01-01 00:00:00"}, OPENER_FOLD_TO_THREE_BET)
    below = ExplanationHandle(store, {}, OPENER_FOLD_TO_THREE_BET, min_sample=5)
    try:
        assert short.candidates == 0 and short.rate is None
        assert below.counts["eligible"] == 2 and below.rate is None
    finally:
        short.close()
        below.close()


@pytest.mark.qt
def test_widget_paging_invalidation_and_restart(store, importer, legacy_config, tmp_path, qtbot):
    from unittest.mock import MagicMock

    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser
    from tests.test_wave3_preflop_decisions import source

    path = tmp_path / "paged.txt"
    source_text = source("99000000005")
    path.write_text("\n\n".join(source_text.replace("99000000005", str(98000000000 + i), 1)
                                for i in range(102)))
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 102
    browser = GuiResearchBrowser(legacy_config, store.sql, MagicMock(), db=store)
    qtbot.addWidget(browser)
    handle = ExplanationHandle(store, {}, OPENER_FOLD_TO_THREE_BET)
    browser._explanation_handle = handle
    browser._render(handle)
    browser._on_result_clicked(browser.result_table.item(0, 0))
    dialog = browser._explanation_dialog
    assert dialog.table.rowCount() == 100
    dialog.next.click()
    assert dialog.offset == 100 and dialog.table.rowCount() == 4
    dialog.previous.click()
    assert dialog.offset == 0
    browser._on_filters_changed()
    assert handle._closed
    fresh = ExplanationHandle(store, {"player": ["Btn"]}, OPENER_FOLD_TO_THREE_BET)
    try:
        assert fresh.candidates == 104
        assert fresh.snapshot != handle.snapshot
    finally:
        fresh.close()
    browser.close()
    restarted = GuiResearchBrowser(legacy_config, store.sql, MagicMock(), db=store)
    qtbot.addWidget(restarted)
    rebuilt = ExplanationHandle(store, {}, OPENER_FOLD_TO_THREE_BET)
    restarted._explanation_handle = rebuilt
    restarted._render(rebuilt)
    restarted._on_result_clicked(restarted.result_table.item(0, 0))
    dialog = restarted._explanation_dialog
    assert dialog is not None
    dialog.browser._open_in_replayer = MagicMock(side_effect=[False, True])
    dialog._open()
    assert "unavailable" in dialog.status.text()
    dialog._open()
    assert "unavailable" not in dialog.status.text()
    row = restarted._filter_rows[0]
    restarted._remove_filter_row(row)
    assert rebuilt._closed and restarted._explanation_dialog is None


def test_deep_opener_four_bet_reconciles(importer, fresh_db, legacy_config, tmp_path):
    from fpdb_3_legacy.opener_four_bet_rederivation import rederive_nlhe_four_bets
    from tests.test_wave3_preflop_decisions import source

    text = (source("99000000005").replace("99000000005", "99000000055")
            .replace("Big ($1 in chips)", "Big ($10 in chips)")
            .replace("to $1 and is all-in", "to $1"))
    path = tmp_path / "deep.txt"
    path.write_text(text)
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    handle = ExplanationHandle(fresh_db, {}, OPENER_FOUR_BET)
    try:
        row = handle.page()[0]
        hand = hand_factory(row["database_hand_id"], legacy_config, fresh_db)
        flags = rederive_nlhe_four_bets(hand).opener["Btn"]
        assert flags.chance and not flags.done
        assert (row["state"], row["numerator"]) == ("eligible", False)
        assert handle.rate == 0
    finally:
        handle.close()
