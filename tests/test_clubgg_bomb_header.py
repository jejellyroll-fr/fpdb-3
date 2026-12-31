"""ClubGG Bomb Pot headers retain their ante-funded pot semantics."""

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def history():
    return """ClubGG Hand #100001:  Bomb Pot Hold'em No Limit (¥0.05/¥0.10 - Ante ¥1.00 CNY) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Alpha (¥10.00 in chips)
Seat 2: Beta (¥10.00 in chips)
Alpha: posts the ante ¥1.00
Beta: posts the ante ¥1.00
*** HOLE CARDS ***
Dealt to Alpha [As Kc]
*** FLOP *** [2c 3d 4h]
Alpha: checks
Beta: bets ¥1.00
Alpha: folds
Uncalled bet (¥1.00) returned to Beta
Beta collected ¥2.00 from pot
*** SUMMARY ***
Total pot ¥2.00 | Rake ¥0.00
Board [2c 3d 4h]
Seat 1: Alpha folded on the Flop
Seat 2: Beta collected (¥2.00)
"""


def test_ante_funded_bomb_pot(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history())
    assert hand.sitename == "ClubGG"
    assert hand.gametype["currency"] == "CNY"
    assert hand.bombPot == 200
    assert not hand.actions.get("PREFLOP")
    assert hand.totalpot == 2
    assert sum(hand.pot.common.values()) == 2


def test_bomb_pot_is_persisted(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history(), encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT bombPot FROM Hands WHERE siteHandNo = 100001")
        assert cursor.fetchone() == (200,)
    finally:
        cursor.close()


@pytest.mark.parametrize(
    "old,new",
    [
        ("Ante ¥1.00 CNY", "Ante ¥1.00 USD"),
        ("Beta: posts the ante ¥1.00", "Beta: posts the ante ¥0.50"),
        ("Alpha: posts the ante ¥1.00", "Alpha: posts small blind ¥1.00"),
        ("Dealt to Alpha [As Kc]", "Dealt to Alpha [As Kc]\nAlpha: calls ¥1.00"),
        ("Total pot ¥2.00", "Total pot ¥3.00"),
    ],
)
def test_conflicting_bomb_pot_evidence_is_rejected(legacy_config, old, new):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        parser.processHand(history().replace(old, new))
