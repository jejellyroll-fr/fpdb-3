"""Exercise the range editor in the real post-session Replayer."""

import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton, QTabWidget

from fpdb_3_legacy.equity_async import EquitySubmission
from fpdb_3_legacy.replay_range_dialog import ReplayRangeDialog
from fpdb_3_legacy.replay_weighted_equity import ReplayRangeResult, evaluate_replay_range
from tests.qt import test_replayer_frame_selection
from tests.test_replay_weighted_equity import FixedShare
from tests.test_replay_weighted_equity import request as range_request

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
make_replayer = test_replayer_frame_selection.make_replayer


class QueuedAnalysis:
    def __init__(self):
        self.generation = 0
        self.closed = False
        self.pending = None

    def invalidate(self):
        self.generation += 1

    def is_current(self, generation):
        return not self.closed and self.generation == generation

    def submit(self, request, notify):
        self.generation += 1
        self.pending = (self.generation, request, notify)
        return EquitySubmission.QUEUED

    def close(self):
        self.closed = True
        self.invalidate()

    def deliver(self):
        generation, request, notify = self.pending
        notify(generation, evaluate_replay_range(request, FixedShare("0.45")))


def test_range_editor_results_and_stale_delivery(qtbot):
    analysis = QueuedAnalysis()
    dialog = ReplayRangeDialog(range_request(), analysis=analysis)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.range_input.setPlainText("Ad Jc 2\nAs Qd 1\nAc Ks 1\nKh Ks 0")
    dialog.rake_input.setText("0")
    dialog.calculate_button.click()
    analysis.deliver()
    assert "45.00%" in dialog.summary.text()
    assert "7.50 BB" in dialog.summary.text()
    assert dialog.combinations.rowCount() == 4
    assert "Zero weight: 1" in dialog.summary.text()
    assert "Hero removes 1" in dialog.blocker_summary.text()
    assert "25.00%" in dialog.blocker_summary.text()
    assert "Made hands (remaining weight)" in dialog.blocker_summary.text()
    assert "Draws (may overlap; ignores declared dead cards)" in dialog.blocker_summary.text()
    assert any(dialog.combinations.item(row, 3).text() for row in range(dialog.combinations.rowCount()))
    assert any("Blocked by Hero: Ac" in dialog.combinations.item(row, 1).text()
               for row in range(dialog.combinations.rowCount()))
    assert any(dialog.combinations.item(row, 1).text() == "Zero weight (excluded)"
               for row in range(dialog.combinations.rowCount()))
    dialog.range_input.setPlainText("bad")
    analysis.deliver()
    assert dialog.combinations.rowCount() == 0
    assert not dialog.blocker_summary.text()
    dialog.calculate_button.click()
    assert "nonnegative weight" in dialog.summary.text()
    dialog.reject()
    assert analysis.closed


def test_real_replayer_opens_range_only_on_valid_frame(qtbot, request, monkeypatch):
    replayer = request.getfixturevalue("make_replayer")("holdem/cash_nl_6max.txt")
    candidates = []
    for index, state in enumerate(replayer.states):
        frame = replayer._frame_from_state(state)
        req = replayer._weighted_range_request(index, frame)
        if req is not None and len([s for s in req.context.seats if s.status in {"actor", "in_hand", "all_in"}]) == 2:
            candidates.append(index)
    assert candidates, "the imported cash hand needs a heads-up Hero call"
    replayer.resize(1440, 900)
    replayer.show()
    replayer.inspector.set_collapsed(False)
    replayer.select_frame(candidates[0])
    qtbot.wait(100)
    button = replayer.inspector.findChild(QPushButton, "replayWeightedRange")
    assert button is not None and button.isVisibleTo(replayer.inspector)
    button.click()
    dialog = replayer._range_dialog
    assert dialog is not None and dialog.isVisible()
    dialog.request = replace(dialog.request, iterations=1000)
    known = set(dialog.request.hero_cards) | {card for _, cards in dialog.request.context.board for card in cards}
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs" if rank + suit not in known]
    dialog.range_input.setPlainText(f"{deck[0]} {deck[1]} 2\n{' '.join(dialog.request.hero_cards)} 1")
    dialog.rake_input.setText("0")
    dialog.calculate_button.click()
    qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 2, timeout=30000)
    assert "Equity:" in dialog.summary.text()
    assert "Blocked: 1" in dialog.summary.text()
    if output := os.environ.get("FPDB_RANGE_CAPTURE"):
        directory = Path(output)
        directory.mkdir(parents=True, exist_ok=True)
        qtbot.wait(150)
        replayer.grab().save(str(directory / "replayer.png"))
        qtbot.wait(100)
        dialog.grab().save(str(directory / "range-result.png"))
    replayer.select_frame(0 if candidates[0] else 1)
    assert replayer._range_dialog is None
    replayer.select_frame(candidates[0])
    explanations = []
    monkeypatch.setattr(replayer, "_weighted_range_request", lambda *_args: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: explanations.append(args[-1]))
    replayer.weighted_range_clicked()
    assert len(explanations) == 1 and "eligible live opponents" in explanations[0]

def test_real_plo4_replayer_opens_four_card_editor(qtbot, request):
    replayer = request.getfixturevalue("make_replayer")("review/plo4_closing_1282.txt")
    candidates = [
        index for index, state in enumerate(replayer.states)
        if replayer._weighted_range_request(index, replayer._frame_from_state(state)) is not None
    ]
    assert candidates, "the imported PLO4 hand needs a heads-up Hero call"
    replayer.show()
    replayer.select_frame(candidates[-1])
    replayer.weighted_range_clicked()
    dialog = replayer._range_dialog
    assert dialog is not None and dialog.request.game == "omahahi"
    known = set(dialog.request.hero_cards) | {c for _, cards in dialog.request.context.board for c in cards}
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs" if rank + suit not in known]
    dialog.range_input.setPlainText(f"{' '.join(deck[:4])} 1")
    dialog.rake_input.setText("0")
    dialog.calculate_button.click()
    qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 1, timeout=30000)
    assert "Equity:" in dialog.summary.text()
    dialog.reject()

def test_real_plo4_multiway_ranges_are_bound_to_seats(qtbot, request):
    replayer = request.getfixturevalue("make_replayer")("review/plo4_closing_1282.txt")
    candidates = [
        index for index, state in enumerate(replayer.states)
        if (req := replayer._weighted_range_request(index, replayer._frame_from_state(state))) is not None
        and len([s for s in req.context.seats if s.status in {"actor", "in_hand", "all_in"}]) > 2
    ]
    assert candidates
    replayer.show()
    replayer.select_frame(candidates[0])
    replayer.weighted_range_clicked()
    dialog = replayer._range_dialog
    assert dialog is not None and len(dialog.range_inputs) == 2
    dialog.request = replace(dialog.request, iterations=20)
    known = set(dialog.request.hero_cards) | {c for _, cards in dialog.request.context.board for c in cards}
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs" if rank + suit not in known]
    for i, editor in enumerate(dialog.range_inputs.values()):
        editor.setPlainText(f"{' '.join(deck[i * 4:i * 4 + 4])} 1")
    dialog.calculate_button.click()
    qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 1, timeout=30000)
    assert "Equity:" in dialog.summary.text() and "Joint assignments:" in dialog.summary.text()
    assert "Call EV" not in dialog.summary.text()
    dialog.reject()


def test_multiway_edit_and_seek_discard_pending_results(qtbot, request, monkeypatch):
    analysis = QueuedAnalysis()
    monkeypatch.setattr("fpdb_3_legacy.replay_range_dialog.AsyncReplayRange", lambda: analysis)
    replayer = request.getfixturevalue("make_replayer")("review/plo4_closing_1282.txt")
    candidates = [
        index for index, state in enumerate(replayer.states)
        if (req := replayer._weighted_range_request(index, replayer._frame_from_state(state))) is not None
        and len([s for s in req.context.seats if s.status in {"actor", "in_hand", "all_in"}]) > 2
    ]
    assert candidates
    replayer.show()
    replayer.select_frame(candidates[0])
    replayer.weighted_range_clicked()
    dialog = replayer._range_dialog
    assert dialog is not None
    tabs = dialog.findChild(QTabWidget)
    assert tabs is not None and tabs.count() == 2
    names = tuple(dialog.range_inputs)
    assert tuple(tabs.tabText(i) for i in range(2)) == names
    known = set(dialog.request.hero_cards) | {c for _, cards in dialog.request.context.board for c in cards}
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs" if rank + suit not in known]
    for i, editor in enumerate(dialog.range_inputs.values()):
        tabs.setCurrentIndex(i)
        editor.setPlainText(f"{' '.join(deck[i * 4:i * 4 + 4])} 1")
    dialog.calculate_button.click()
    old_generation, old_request, notify = analysis.pending
    assert tuple(name for name, _ in old_request.opponent_ranges) == names
    tabs.setCurrentIndex(1)
    dialog.range_inputs[names[1]].setPlainText(f"{' '.join(deck[8:12])} 2")
    notify(old_generation, ReplayRangeResult(reason="stale result"))
    assert "stale result" not in dialog.summary.text() and dialog.combinations.rowCount() == 0
    dialog.calculate_button.click()
    generation, new_request, notify = analysis.pending
    assert new_request.opponent_ranges[0] == old_request.opponent_ranges[0]
    assert new_request.opponent_ranges[1] != old_request.opponent_ranges[1]
    result = ReplayRangeResult(equity=Decimal("0.25"), joint_seats=names,
                               joint_holdings=(((tuple(deck[:4]), tuple(deck[8:12])), Decimal(1)),))
    notify(generation, result)
    assert "25.00%" in dialog.summary.text() and dialog.combinations.rowCount() == 1
    replayer.select_frame(0 if candidates[0] else 1)
    assert replayer._range_dialog is None and analysis.closed
    assert not analysis.is_current(generation)

def test_real_hilo_replayer_routes_to_split_pot_evaluator(qtbot, request, tmp_path):
    source = (test_replayer_frame_selection.FIXTURES / "holdem/omaha_hilo.txt").read_text(encoding="utf-8")
    source = source.replace("Dealt to Player1", "Dealt to Player2")
    source = source.replace("Player1: shows [As 2s 3d 4h] (HI: straight, 4 to 8; LO: 8-7-6-5-A)",
                            "Player1: mucks hand")
    path = tmp_path / "synthetic_hilo.txt"
    path.write_text(source, encoding="utf-8")
    replayer = request.getfixturevalue("make_replayer")(str(path))
    candidates = [
        index for index, state in enumerate(replayer.states)
        if replayer._weighted_range_request(index, replayer._frame_from_state(state)) is not None
    ]
    assert candidates
    replayer.show()
    replayer.select_frame(candidates[-1])
    replayer.weighted_range_clicked()
    dialog = replayer._range_dialog
    assert dialog is not None and dialog.request.game == "omahahilo"
    known = set(dialog.request.hero_cards) | {c for _, cards in dialog.request.context.board for c in cards}
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs" if rank + suit not in known]
    dialog.range_input.setPlainText(f"{' '.join(deck[:4])} 1")
    dialog.calculate_button.click()
    qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 1, timeout=30000)
    assert "Equity:" in dialog.summary.text()
    dialog.reject()
