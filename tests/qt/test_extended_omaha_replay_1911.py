"""Open the extended Omaha range editor from an imported synthetic hand."""

from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.equity import load_poker_eval
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.replay_range_dialog import parse_range

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def synthetic_hand(size, hilo):
    game = f"{size} Card Omaha" + (" Hi/Lo" if hilo else "") + " Pot Limit"
    hero = "As Kc Qd Jh Ts" + (" 9c" if size == 6 else "")
    villain = "Ac Ad 4c 5d 6h" + (" 7s" if size == 6 else "")
    return f"""PokerStars Hand #9911911001: {game} ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [{hero}]
Aster: raises $0.20 to $0.30
Beryl: calls $0.20
*** FLOP *** [2c 3d 8h]
Aster: checks
Beryl: bets $0.20
Aster: calls $0.20
*** TURN *** [2c 3d 8h] [Ks]
Aster: checks
Beryl: bets $0.40
Aster: calls $0.40
*** RIVER *** [2c 3d 8h Ks] [Qs]
Aster: checks
Beryl: bets $0.50
Aster: calls $0.50
*** SHOW DOWN ***
Beryl: shows [{villain}]
Aster: shows [{hero}]
Beryl collected $2.80 from pot
*** SUMMARY ***
Total pot $2.80 | Rake $0.00
Board [2c 3d 8h Ks Qs]
Seat 1: Aster showed [{hero}] and lost
Seat 2: Beryl showed [{villain}] and won ($2.80)
"""


@pytest.mark.skipif(load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize("size,hilo", [(5, False), (6, False), (5, True), (6, True)])
def test_extended_omaha_range_editor_in_replayer(qtbot, tmp_path, importer, fresh_db, legacy_config, size, hilo):
    path = tmp_path / "synthetic.txt"
    path.write_text(synthetic_hand(size, hilo), encoding="utf-8")
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id, = cursor.fetchone()
    cursor.close()
    replayer = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    try:
        replayer.play_hand(0)
        candidates = [
            index for index, state in enumerate(replayer.states)
            if (req := replayer._weighted_range_request(index, replayer._frame_from_state(state))) is not None
            and req.context.street == "RIVER"
        ]
        assert candidates
        replayer.show()
        replayer.select_frame(candidates[-1])
        replayer.weighted_range_clicked()
        dialog = replayer._range_dialog
        assert dialog is not None and dialog.request.game == f"{size}_omaha{'8' if hilo else 'hi'}"
        text = "As Kc Qd Jh Ts" + (" 9c" if size == 6 else "") + " 1"
        assert len(parse_range(text, size)[0].cards) == size
        # Explicit assumptions use cards disjoint from the visible hero and board.
        dialog.range_input.setPlainText("Ac Ad 4c 5d 6h" + (" 7s" if size == 6 else "") + " 1")
        dialog.calculate_button.click()
        qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 1, timeout=30000)
        assert "Equity:" in dialog.summary.text()
        replayer.select_frame(0)
        assert replayer._range_dialog is None
    finally:
        replayer.close()
