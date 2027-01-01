"""Synthetic mixed Phenom sessions preserve per-hand boundaries (#1558)."""

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.PhenomToFpdb import Phenom
from tests.test_phenom_converter import HISTORY
from tests.test_phenom_draw_2146 import _history
from tests.test_phenom_stud_2145 import STUD


def _action_facts(hand):
    hand.stats.getStats(hand)
    return [(row["actionNo"], row["street"], row["actionType"], row["numDiscarded"])
            for row in hand.stats.getHandsActions().values()]


@pytest.mark.parametrize("bad_header", ("unsupported_tournament", "malformed_id"))
def test_mixed_session_matches_separate_hands(tmp_path, legacy_config, importer, fresh_db, bad_header):
    bad = HISTORY.replace("0000000000ab", "0000000000af")
    if bad_header == "unsupported_tournament":
        bad = bad.replace("2-7 Triple Draw Limit ($0.50/$1.00 USD) -",
                          "Tournament #example-uuid, A-5 Triple Draw Limit - Level 1 (1/2) -", 1)
    else:
        bad = bad.replace("0000000000af", "000000000af", 1)
    valid = (HISTORY, STUD, _history("Badugi Limit", "2c 4d 7h 5s", 3).replace("0000000000ad", "0000000000ae"))
    expected = [Phenom(config=legacy_config, in_path="unused.txt", autostart=False).processHand(text)
                for text in valid]
    source = tmp_path / "mixed.txt"
    source.write_text("\n".join((valid[0], bad, valid[1], valid[2])), encoding="utf-8")
    converter = Phenom(config=legacy_config, in_path=str(source), autostart=True)
    actual = converter.getProcessedHands()
    assert converter.numErrors + converter.numPartial == 1
    assert [h.handid for h in actual] == [h.handid for h in expected]
    for mixed, single in zip(actual, expected, strict=True):
        assert mixed.gametype == single.gametype
        assert mixed.actions == single.actions
        assert mixed.holecards == single.holecards
        assert mixed.collectees == single.collectees
        assert mixed.totalpot == single.totalpot

    assert importer.addImportFile(str(source), "Phenom")
    assert importer.runImport()[0] == 3
    retry = tmp_path / "retry.txt"
    retry.write_bytes(source.read_bytes())
    assert importer.addImportFile(str(retry), "Phenom")
    assert importer.runImport()[:2] == (0, 3)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY id")
    stored = cursor.fetchall()
    assert len(stored) == 3
    for (hand_id, _site_id), single in zip(stored, expected, strict=True):
        reloaded = hand_factory(hand_id, legacy_config, fresh_db)
        assert reloaded.gametype["category"] == single.gametype["category"]
        assert str(reloaded.handid) == str(single.handid)
        assert reloaded.totalpot == single.totalpot
        reloaded.assembleHand()
        assert _action_facts(reloaded) == _action_facts(single)
