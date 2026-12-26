"""Independent action annotations for a synthetic three-player triple draw."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiResearchBrowser import _DrawDecisionLedgerDialog
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.qt.test_draw_exact_navigation import Browser

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

# Global numbering includes the two blind posts. Draw actions precede betting
# on each street. The annotations below are counted from this source text.
HAND = """PokerStars Game #990000156401:  Triple Draw 2-7 Lowball Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Synthetic' 3-max Seat #1 is the button
Seat 1: Alpha ($10 in chips)
Seat 2: Beta ($10 in chips)
Seat 3: Gamma ($10 in chips)
Beta: posts small blind $0.05
Gamma: posts big blind $0.10
*** DEALING HANDS ***
Dealt to Alpha [2c 3d 4h 7s 9c]
Alpha: raises $0.10 to $0.20
Beta: calls $0.15
Gamma: calls $0.10
*** FIRST DRAW ***
Beta: discards 1 card
Gamma: discards 2 cards
Alpha: stands pat
Beta: checks
Gamma: bets $0.05
Alpha: calls $0.05
Beta: calls $0.05
*** SECOND DRAW ***
Beta: discards 1 card
Gamma: stands pat
Alpha: discards 1 card
Beta: checks
Gamma: bets $0.10
Alpha: calls $0.10
Beta: calls $0.10
*** THIRD DRAW ***
Beta: stands pat
Gamma: discards 1 card
Alpha: stands pat
Beta: checks
Gamma: checks
Alpha: checks
*** SHOW DOWN ***
Alpha: shows [2c 3d 4h 7s 9c] (a 9,7,4,3,2 low)
Alpha collected $0.75 from pot
*** SUMMARY ***
Total pot $0.75 | Rake $0
Seat 1: Alpha showed [2c 3d 4h 7s 9c] and won ($0.75) with a 9,7,4,3,2 low
Seat 2: Beta mucked
Seat 3: Gamma mucked
"""

DECISIONS = {
    9: ("Beta", 1, "checks"),
    10: ("Gamma", 1, "bets"),
    11: ("Alpha", 1, "calls"),
    12: ("Beta", 1, "calls"),
    16: ("Beta", 2, "checks"),
    17: ("Gamma", 2, "bets"),
    18: ("Alpha", 2, "calls"),
}
TRANSITIONS = {
    8: ("Alpha", "break_pat", "stands pat"),
    18: ("Alpha", "call_then_pat", "calls"),
    14: ("Gamma", "break_pat", "stands pat"),
    20: ("Beta", "break_pat", "stands pat"),
}

# This synthetic hand deliberately omits forced bets so the requested action
# numbers begin at the first draw. It is not evidence of room betting rules.
EXACT_HAND = """PokerStars Game #990000156499: Triple Draw 2-7 Lowball Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Alpha ($10 in chips)
Seat 2: Beta ($10 in chips)
*** DEALING HANDS ***
Dealt to Alpha [2c 3d 4h 7s 9c]
*** FIRST DRAW ***
Beta: stands pat
Alpha: discards 1 card
Beta: bets $0.05
Alpha: raises $0.10 to $0.15
Beta: calls $0.10
*** SECOND DRAW ***
Beta: stands pat
Alpha: discards 1 card
Beta: bets $0.10
Alpha: calls $0.10
*** THIRD DRAW ***
Beta: discards 1 card
Alpha: stands pat
Beta: bets $0.10
Alpha: calls $0.10
*** SHOW DOWN ***
Alpha: shows [2c 3d 4h 7s 9c] (a 9,7,4,3,2 low)
Alpha collected $0.65 from pot
*** SUMMARY ***
Total pot $0.65 | Rake $0
Seat 1: Alpha showed [2c 3d 4h 7s 9c] and won ($0.65) with a 9,7,4,3,2 low
Seat 2: Beta mucked
"""

EXACT_DECISIONS = {
    3: ("Beta", 1, "bets"),
    4: ("Alpha", 1, "raises"),
    5: ("Beta", 1, "calls"),
    8: ("Beta", 2, "bets"),
    9: ("Alpha", 2, "calls"),
    12: ("Beta", 3, "bets"),
    13: ("Alpha", 3, "calls"),
}
EXACT_TRANSITIONS = {
    1: ("Beta", "break_pat"),
    6: ("Beta", "break_pat"),
    9: ("Alpha", "call_then_pat"),
    11: ("Alpha", "break_pat"),
}


def check_matrix(browser, report, expected):
    browser._render_draw_matrix(report)
    table = browser.draw_matrix_table
    table.setSortingEnabled(True)
    table.sortItems(4, Qt.SortOrder.DescendingOrder)
    found = set()
    for index in range(table.rowCount()):
        cell = table.item(index, 6).data(Qt.ItemDataRole.UserRole + 3)
        action = cell["decision_id"][4]
        if action not in expected:
            continue
        actor, _draw, word = expected[action]
        browser._open_draw_matrix_hand(table.item(index, 8))
        replay = browser.replayers[-1]
        context = replay.replay_context()
        assert (context.phase, context.next_action.action_no, context.next_action.actor) == (
            PHASE_PRE_ACTION,
            action,
            actor,
        )
        assert replay.replay_contexts.stream[action - 1].word == word
        assert replay.stateSlider.value() == context.frame_index and not replay.playing
        found.add(action)
        replay.close()
    assert found == set(expected)


def test_multiround_ledger_matrix_and_transitions(importer, fresh_db, legacy_config, tmp_path, qtbot):
    path = tmp_path / "synthetic.txt"
    path.write_text(HAND, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)

    def check(row, action, actor, kind, expected_type):
        rate = SimpleNamespace(
            variant=row["variant"],
            rule_version=row["rule_version"],
            draw_number=row["draw_number"],
            metric=row["metric"],
        )
        dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
        qtbot.addWidget(dialog)
        dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
        replay = browser.replayers[-1]
        context = replay.replay_context()
        assert context.phase == PHASE_PRE_ACTION
        assert (context.next_action.action_no, context.next_action.actor) == (action, actor)
        assert replay.replay_contexts.stream[action - 1].word == expected_type
        assert len(context.history) == action - 1
        assert replay.stateSlider.value() == context.frame_index and not replay.playing
        if kind == "transition":
            assert row["transition_kind"] == TRANSITIONS[action][1]
        replay.close()

    try:
        for filtered in (False, True):
            report = run_draw_advantage_research(fresh_db, {})
            ledger = {r["action_no"]: r for r in report.decision_ledger if not filtered or r["draw_number"] == 2}
            expected = {n: v for n, v in DECISIONS.items() if not filtered or v[1] == 2}
            for action, (actor, _draw, word) in expected.items():
                check(ledger[action], action, actor, "ledger", word)
            check_matrix(browser, report, expected)
            transitions = {r["decision_id"][3]: r for r in report.transition_details}
            for action, (actor, _kind, word) in TRANSITIONS.items():
                check(transitions[action], action, actor, "transition", word)
    finally:
        for replay in browser.replayers:
            replay.close()
            replay.deleteLater()


def test_requested_exact_action_numbers(importer, fresh_db, legacy_config, tmp_path, qtbot):
    path = tmp_path / "exact-synthetic.txt"
    path.write_text(EXACT_HAND, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    try:
        empty = run_draw_advantage_research(fresh_db, {"game": ["no_such_game"]})
        assert not empty.decision_ledger
        for filters in ({"game": ["27_3draw"]}, {}):
            report = run_draw_advantage_research(fresh_db, filters)
            check_exact_report(browser, report, qtbot)
    finally:
        for replay in browser.replayers:
            replay.close()
            replay.deleteLater()


def check_exact_report(browser, report, qtbot):
    ledger = {r["action_no"]: r for r in report.decision_ledger}
    assert set(ledger) == set(EXACT_DECISIONS)
    for action, (actor, draw, word) in EXACT_DECISIONS.items():
        assert ledger[action]["draw_number"] == draw
        check_dialog(browser, ledger[action], action, actor, word, qtbot)
    check_matrix(browser, report, EXACT_DECISIONS)
    transitions = {(r["decision_id"][3], r["transition_kind"]): r for r in report.transition_details}
    for action, (actor, kind) in EXACT_TRANSITIONS.items():
        row = transitions[action, kind]
        check_dialog(browser, row, action, actor, "calls" if action == 9 else "stands pat", qtbot)
    reject_other_round(browser, ledger[3])


def check_dialog(browser, row, action, actor, word, qtbot):
    rate = SimpleNamespace(
        variant=row["variant"], rule_version=row["rule_version"], draw_number=row["draw_number"], metric=row["metric"]
    )
    dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
    qtbot.addWidget(dialog)
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    replay = browser.replayers[-1]
    context = replay.replay_context()
    assert (context.phase, context.next_action.action_no, context.next_action.actor) == (
        PHASE_PRE_ACTION,
        action,
        actor,
    )
    assert replay.replay_contexts.stream[action - 1].word == word
    assert len(context.history) == action - 1 and not replay.playing
    assert replay.stateSlider.value() == context.frame_index
    replay.close()


def reject_other_round(browser, row):
    from dataclasses import replace

    from fpdb_3_legacy.draw_decision_reference import persisted_identity, reference_from_row, verified_draw_frame

    ref = reference_from_row(row, surface="ledger")
    assert ref is not None
    assert browser._open_in_replayer([ref.database_hand_id], decision=ref)
    replay = browser.replayers[-1]
    source = persisted_identity(replay.shared_hand, 8)
    assert source is not None and source[3] == ref.player_id
    wrong = replace(ref, action_no=8, street=source[2], street_action_index=source[1] - 1, source_identity=source)
    assert verified_draw_frame(wrong, replay.shared_hand, replay.replay_contexts) is None
    replay.close()
