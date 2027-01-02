"""Preserve explicit Phenom replacement lines through SQL and PHH export."""

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.phh_export import export_hand_to_phh, phh_export_capability
from fpdb_3_legacy.phh_import import PHHDocument, build_hand, iter_documents
from tests.test_phenom_converter import HISTORY


@pytest.mark.parametrize("known_discards", [True, False])
def test_phenom_explicit_replacements_survive_reload(tmp_path, importer, fresh_db, known_discards):
    source = tmp_path / "phenom.txt"
    text = HISTORY if known_discards else HISTORY.replace(
        "Aster: discards 2 cards [5s Jh]", "Aster: discards 2 cards"
    )
    text = text.replace("$9.90", "$10.00").replace("Rake $0.10", "Rake $0.00")
    text = text.replace("Seat #2 is the button", "Seat #1 is the button")
    text = text.replace("Seat 2: Aster", "Seat 1: Cinder ($20.00 in chips)\nSeat 2: Aster")
    text = text.replace("Aster: raises", "Cinder: folds\nAster: raises")
    text = text.replace("Beryl: discards 2 cards\nAster: stands pat", "Aster: stands pat\nBeryl: discards 2 cards")
    text = text.replace("Beryl: discards 1 card\nAster: discards", "Aster: discards")
    text = text.replace("Beryl: draws 1 card\nAster: draws [3c 8d]", "Aster: draws [3c 8d]\nBeryl: discards 1 card\nBeryl: draws 1 card")
    text = text.replace("Beryl: stands pat\nAster: discards 1 card [8d]\nAster: draws [6d]",
                        "Aster: discards 1 card [8d]\nAster: draws [6d]\nBeryl: stands pat")
    text = text.replace("Beryl: checks\nAster: bets $1.00", "Aster: bets $1.00")
    text = text.replace("Beryl: checks\nAster: bets $2.00", "Aster: bets $2.00")
    source.write_text(text, encoding="utf-8")
    assert importer.addImportFile(str(source), "Phenom")
    assert importer.runImport()[:2] == (1, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, fresh_db.config, fresh_db)
    assert hand.drawReplacementEvidence["DRAWTWO", "Aster"] == ("3c", "8d")
    assert hand.drawReplacementEvidence["DRAWTHREE", "Aster"] == ("6d",)
    assert ("DRAWONE", "Beryl") not in hand.drawReplacementEvidence
    if not known_discards:
        capability = phh_export_capability(hand)
        assert not capability.supported
        assert "unnamed discard" in capability.reason
        return
    assert phh_export_capability(hand).supported
    exported = export_hand_to_phh(hand)
    assert "3c8d" in exported and "6d" in exported
    copy = tmp_path / "exported.phh"
    copy.write_text(exported, encoding="utf-8")
    rebuilt = build_hand(next(item for item in iter_documents(copy) if isinstance(item, PHHDocument)))
    assert ("3c", "8d") in rebuilt.drawReplacementEvidence.values()
