"""Verify the offline evaluator and native review with an independently invented hand.

Set FPDB_1692_POKER_EVAL_ROOT and FPDB_1692_POKER_EVAL_BINARY to the local
adapter checkout and its pe-plo4-flop-call-ev executable. Optional SQL engines
use the same FPDB_1692_TEST_ENGINES settings as the existing review tests.
The application never executes the evaluator through this test configuration.
"""

import json
import os
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import plo4_scenario_dialog as dialog
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED
from fpdb_3_legacy.plo4_closing_prefix import extract_closing_prefix
from tests.test_plo4_closing_prefix_1282 import KEY
from tests.test_plo4_scenario_native_1692 import evaluate_bundle

pytest_plugins = ["tests.qt.test_plo4_scenario_replayer_1692"]
pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def synthetic_history():
    return """PokerStars Hand #9000001692: Omaha Pot Limit ($0.50/$1.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic closing' 3-max Seat #1 is the button
Seat 1: Aster ($50.00 in chips)
Seat 2: Beryl ($50.00 in chips)
Seat 3: Cedar ($50.00 in chips)
Beryl: posts small blind $0.50
Cedar: posts big blind $1.00
*** HOLE CARDS ***
Dealt to Aster [Ah Kh Qd Jc]
Aster: raises $2.50 to $3.50
Beryl: calls $3.00
Cedar: calls $2.50
*** FLOP *** [Ks 9d 6d]
Beryl: bets $10.50
Cedar: raises $15.80 to $26.30
Aster: calls $26.30
Beryl: raises $20.20 to $46.50 and is all-in
Cedar: folds
Aster: calls $20.20 and is all-in
*** TURN *** [Ks 9d 6d] [2c]
*** RIVER *** [Ks 9d 6d 2c] [3c]
*** SHOW DOWN ***
Beryl: shows [2d 3d 4s 5s]
Aster: shows [Ah Kh Qd Jc]
Aster collected $129.80 from pot
*** SUMMARY ***
Total pot $129.80 | Rake $0.00
Board [Ks 9d 6d 2c 3c]
Seat 1: Aster showed [Ah Kh Qd Jc] and won ($129.80)
Seat 2: Beryl showed [2d 3d 4s 5s] and lost
Seat 3: Cedar folded on the Flop
"""


def test_native_scenarios_on_synthetic_import(qtbot, review_database, tmp_path, monkeypatch):  # noqa: PLR0915
    root = os.environ.get("FPDB_1692_POKER_EVAL_ROOT")
    binary = os.environ.get("FPDB_1692_POKER_EVAL_BINARY")
    if not root or not binary:
        pytest.skip("Set the local poker-eval checkout and evaluator binary paths")
    config, database, importer = review_database
    source = tmp_path / "synthetic.txt"
    source.write_text(synthetic_history(), encoding="utf-8")
    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    cursor.close()
    replay = GuiReplayer(config, database.sql, MagicMock(), [hand_id], db=database)
    qtbot.addWidget(replay)
    replay.show()
    replay.play_hand(0)
    repo = replay.review_pane.repo
    repo.mark(hand_id)
    repo.set_note_and_status(hand_id, "Existing note", REVIEW_REVIEWED)
    repo.set_tags(hand_id, ["Study"])
    public = extract_closing_prefix(replay.shared_hand, hero=replay.Heroes, key=KEY).public
    assert (public["gross_pot_cents"], public["to_call_cents"]) == (10960, 2020)
    original_board = replay.shared_hand.board
    try:
        replay.shared_hand.board = {**original_board, "TURN": ["Ac"], "RIVER": ["Ad"]}
        assert extract_closing_prefix(replay.shared_hand, hero=replay.Heroes, key=KEY).public == public
    finally:
        replay.shared_hand.board = original_board
    key = tmp_path / "key"
    key.write_bytes(KEY)
    warnings, previews = [], []
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *_args: warnings.append(True))
    for index, opponent in enumerate(("2d3d4s5s", "KcKdAdTd")):
        folder = tmp_path / str(index)
        folder.mkdir()
        bundle = evaluate_bundle(public, opponent, folder, root, binary)
        paths = iter((str(bundle), str(key)))
        monkeypatch.setattr(dialog.QFileDialog, "getOpenFileName", lambda *_args, paths=paths: (next(paths), ""))
        original_frame = replay._frame_on_screen()

        def respond(index=index):
            box = QApplication.activeModalWidget()
            if not isinstance(box, dialog.QMessageBox):
                warnings.append(True)
                return
            previews.append(box.text())
            box.button(dialog.QMessageBox.StandardButton.Yes if index else dialog.QMessageBox.StandardButton.No).click()

        watchdog = QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: QApplication.activeModalWidget().reject() if QApplication.activeModalWidget() else None)
        watchdog.start(10000)
        QTimer.singleShot(0, respond)
        try:
            dialog.review_scenario(replay)
        finally:
            watchdog.stop()
        assert not warnings
        assert ("Incremental call vs fold: -" if index else "Incremental call vs fold: +") in previews[index]
        assert "Model SHA-256:" in previews[index]
        bookmark = repo.get(hand_id)
        assert bookmark.review_status == REVIEW_REVIEWED and bookmark.tags == ("Study",)
        assert bookmark.note.startswith("Existing note\n\n") if index else bookmark.note == "Existing note"
        if not index:
            assert replay._frame_on_screen() == original_frame

    saved = repo.get(hand_id)
    document = json.loads(bundle.read_text())
    document["trace"]["status"] = "abstained"
    bundle.write_text(json.dumps(document))
    paths = iter((str(bundle), str(key)))
    monkeypatch.setattr(dialog.QFileDialog, "getOpenFileName", lambda *_args: (next(paths), ""))
    dialog.review_scenario(replay)
    assert warnings == [True]
    assert repo.get(hand_id) == saved
