"""Exercise the weighted PLO4 flop oracle through the real Replayer."""

import os
import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy import equity
from tests.qt import test_replayer_frame_selection
from tests.test_plo4_joint_oracle_1911 import FLOP, HERO, SEATS

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
make_replayer = test_replayer_frame_selection.make_replayer


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_joint_flop_oracle_in_replayer(qtbot, request, tmp_path):
    source = (test_replayer_frame_selection.FIXTURES / "review/plo4_closing_1282.txt").read_text(encoding="utf-8")
    source = source.replace("Ah Kh Qd Jc", " ".join(HERO)).replace("Ks 9d 6d", " ".join(FLOP))
    path = tmp_path / "synthetic_flop.txt"
    path.write_text(source, encoding="utf-8")
    replayer = request.getfixturevalue("make_replayer")(str(path))
    candidates = [
        index for index, state in enumerate(replayer.states)
        if (req := replayer._weighted_range_request(index, replayer._frame_from_state(state))) is not None
        and req.hero_cards == HERO and dict(req.context.board).get("FLOP") == FLOP
        and len([s for s in req.context.seats if s.status in {"actor", "in_hand", "all_in"}]) == 3
    ]
    assert candidates
    replayer.resize(1440, 900)
    replayer.show()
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
    qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 3, timeout=60000)
    qtbot.waitUntil(lambda: dialog.combinations.viewport().rect().contains(
        dialog.combinations.visualItemRect(dialog.combinations.item(2, 0)).center()
    ))
    match = re.search(r"Equity: ([\d.]+)%", dialog.summary.text())
    assert match and abs(Decimal(match.group(1)) - Decimal(59900) / Decimal(2664)) < Decimal("1.5")
    assert "Joint assignments:" in dialog.summary.text()
    assert "Call EV" not in dialog.summary.text()
    qtbot.waitUntil(lambda: len(delivered) == 1)
    old_generation, old_result = delivered[0]
    old_weights = tuple(dialog.combinations.item(row, 2).text() for row in range(3))
    if output := os.environ.get("FPDB_RANGE_CAPTURE"):
        directory = Path(output)
        directory.mkdir(parents=True, exist_ok=True)
        qtbot.wait(150)
        replayer.grab().save(str(directory / "joint-replayer.png"))
        dialog.grab().save(str(directory / "joint-oracle.png"))
    # A queued result can arrive after a single seat's range was edited.
    editor = next(iter(dialog.range_inputs.values()))
    editor.setPlainText("\n".join(f"{' '.join(pocket)} {weight}"
                                  for pocket, weight in zip(SEATS[0], (3, 2), strict=True)))
    assert dialog.combinations.rowCount() == 0
    assert "Enter an explicit range" in dialog.summary.text()
    dialog.result_ready.emit(old_generation, old_result)
    assert dialog.combinations.rowCount() == 0
    assert "Enter an explicit range" in dialog.summary.text()
    dialog.calculate_button.click()
    qtbot.waitUntil(lambda: dialog.combinations.rowCount() == 3, timeout=60000)
    new_weights = tuple(dialog.combinations.item(row, 2).text() for row in range(3))
    assert new_weights != old_weights
    assert "Call EV" not in dialog.summary.text()
    dialog.result_ready.emit(old_generation, old_result)
    assert tuple(dialog.combinations.item(row, 2).text() for row in range(3)) == new_weights
    replayer.select_frame(0 if candidates[0] else 1)
    assert replayer._range_dialog is None
    assert not dialog.analysis.is_current(old_generation)
