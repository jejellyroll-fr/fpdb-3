"""Exercise the multiway Replayer with a wholly synthetic PLO4 history."""

import re
from dataclasses import replace
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import equity
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from tests.test_plo4_joint_oracle_1911 import FLOP, HERO, SEATS

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def synthetic_hand():
    return f"""PokerStars Hand #9000001911: Omaha Pot Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 3-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Seat 3: Cedar ($10.00 in chips)
Beryl: posts small blind $0.05
Cedar: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [{' '.join(HERO)}]
Aster: calls $0.10
Beryl: calls $0.05
Cedar: checks
*** FLOP *** [{' '.join(FLOP)}]
Beryl: bets $0.20
Cedar: calls $0.20
Aster: calls $0.20
*** TURN *** [{' '.join(FLOP)}] [Jd]
Beryl: bets $0.30
Cedar: folds
Aster: folds
Uncalled bet ($0.30) returned to Beryl
Beryl collected $0.90 from pot
*** SUMMARY ***
Total pot $0.90 | Rake $0.00
Board [{' '.join(FLOP)} Jd]
Seat 1: Aster folded on the Turn
Seat 2: Beryl collected ($0.90)
Seat 3: Cedar folded on the Turn
"""


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_synthetic_joint_result_is_scoped_to_the_frame(qtbot, tmp_path, importer, fresh_db, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(synthetic_hand(), encoding="utf-8")
    assert importer.addImportFile(str(path), site="PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    replayer = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.play_hand(0)
    replayer.resize(1440, 900)
    replayer.show()
    candidates = [i for i, state in enumerate(replayer.states)
                  if (req := replayer._weighted_range_request(i, replayer._frame_from_state(state))) is not None
                  and req.hero_cards == HERO and dict(req.context.board).get("FLOP") == FLOP
                  and len([s for s in req.context.seats if s.status in {"actor", "in_hand", "all_in"}]) == 3]
    assert candidates
    replayer.select_frame(candidates[0])
    replayer.weighted_range_clicked()
    dialog = replayer._range_dialog
    assert dialog is not None and len(dialog.range_inputs) == 2
    delivered = []
    dialog.result_ready.connect(lambda generation, result: delivered.append((generation, result)))
    dialog.request = replace(dialog.request, iterations=40_000, seed=89)
    for editor, pockets in zip(dialog.range_inputs.values(), SEATS, strict=True):
        editor.setPlainText("\n".join(f"{' '.join(pocket)} {weight}"
                                      for pocket, weight in zip(pockets, (1, 2), strict=True)))
    dialog.calculate_button.click()
    qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 3 and len(delivered) == 1, timeout=60000)
    match = re.search(r"Equity: ([\d.]+)%", dialog.summary.text())
    assert match and abs(Decimal(match.group(1)) - Decimal(59900) / Decimal(2664)) < Decimal("1.5")
    assert "Call EV" not in dialog.summary.text()
    generation, result = delivered[0]
    next(iter(dialog.range_inputs.values())).setPlainText("")
    dialog.result_ready.emit(generation, result)
    assert dialog.combinations.rowCount() == 0
    replayer.select_frame(0)
    assert replayer._range_dialog is None and not dialog.analysis.is_current(generation)
