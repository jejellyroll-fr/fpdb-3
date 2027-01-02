"""Synthetic Full Tilt paired draw lines retain their provenance in SQL."""

import pytest

from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

HISTORY = """Full Tilt Poker Game #991001614: Table Sample - $0.05/$0.10 - Limit 5 Card Draw - 12:00:00 ET - 2025/01/01
The button is in seat #1
Seat 1: Alpha ($10)
Seat 2: Hero ($10)
Seat 3: Beta ($10)
Hero posts the small blind of $0.05
Beta posts the big blind of $0.10
*** HOLE CARDS ***
Dealt to Hero [Ac Jd 5h 8s Kc]
Alpha folds
Hero calls $0.05
Beta checks
*** DRAW ***
Hero discards 2 cards [5h 8s]
Dealt to Hero [Ac Jd Kc] [2h 7s]
Beta stands pat
Hero bets $0.10
Beta folds
Uncalled bet ($0.10) returned to Hero
Hero wins the pot ($0.20)
*** SUMMARY ***
Total pot $0.20 | Rake $0
"""


def test_fulltilt_paired_draw_survives_reload(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(HISTORY, encoding="utf-8")
    assert importer.addImportFile(str(source), "Fulltilt")
    assert importer.runImport()[:2] == (1, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, fresh_db.config, fresh_db)
    assert hand.drawReplacementEvidence["DRAWONE", "Hero"] == ("2h", "7s")
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert hand_factory(hand_id, fresh_db.config, fresh_db).drawReplacementEvidence == hand.drawReplacementEvidence


def test_fulltilt_rejects_mismatched_replacement_count(tmp_path, legacy_config):
    source = tmp_path / "invalid.txt"
    source.write_text(HISTORY.replace("discards 2 cards [5h 8s]", "discards 1 card [5h]"), encoding="utf-8")
    with pytest.raises(FpdbHandPartial, match="draw discard"):
        Fulltilt(config=legacy_config, in_path=str(source), autostart=False).processHand(source.read_text())


@pytest.mark.parametrize("change", ["missing", "duplicate"])
def test_fulltilt_rejects_unpaired_or_repeated_replacements(tmp_path, legacy_config, change):
    text = HISTORY
    if change == "missing":
        text = text.replace("Hero discards 2 cards [5h 8s]\n", "")
    else:
        line = "Dealt to Hero [Ac Jd Kc] [2h 7s]"
        text = text.replace(line, f"{line}\n{line}")
    source = tmp_path / "invalid.txt"
    source.write_text(text, encoding="utf-8")
    with pytest.raises(FpdbHandPartial, match="Full Tilt draw replacements"):
        Fulltilt(config=legacy_config, in_path=str(source), autostart=False).processHand(text)
