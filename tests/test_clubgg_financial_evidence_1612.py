"""Source-level financial controls for ClubGG ante-funded bomb pots."""

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars, _clubgg_bomb_evidence_matches

HISTORY = """ClubGG Hand #100001:  Bomb Pot Hold'em No Limit (¥0.05/¥0.10 - Ante ¥1.00 CNY) - 2026/01/01 12:00:00 ET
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


@pytest.mark.parametrize(
    "old,new",
    [
        ("Alpha: posts the ante ¥1.00", "Alpha: posts the ante $1.00"),
        ("Beta collected ¥2.00 from pot", "Beta collected $2.00 from pot"),
        ("Rake ¥0.00", "Rake $0.00"),
        ("Beta collected ¥2.00 from pot", "Alpha collected ¥2.00 from pot"),
        ("Beta collected ¥2.00 from pot", "Gamma collected ¥2.00 from pot"),
        ("Seat 2: Beta collected (¥2.00)", "Seat 1: Alpha collected (¥2.00)"),
    ],
)
def test_conflicting_native_evidence_is_rejected(legacy_config, old, new):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbHandPartial, match="source currency or awards conflict"):
        parser.processHand(HISTORY.replace(old, new))


def test_consistent_native_evidence_is_persisted(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(HISTORY, encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT bombPot FROM Hands WHERE siteHandNo = 100001")
        assert cursor.fetchone() == (200,)
    finally:
        cursor.close()


def test_multiple_award_lines_are_summed_by_source_seat():
    history = HISTORY.replace(
        "Beta collected ¥2.00 from pot",
        "Beta collected ¥1.00 from main pot\nBeta collected ¥1.00 from side pot",
    )
    assert _clubgg_bomb_evidence_matches(history, "¥")
    assert not _clubgg_bomb_evidence_matches(
        history.replace(
            "¥1.00 from side pot",
            "¥0.50 from side pot",
        ),
        "¥",
    )


@pytest.mark.parametrize("verb", ["won", "collected"])
def test_showdown_summary_awards_match_source_seat(verb):
    history = HISTORY.replace("Beta collected (¥2.00)", f"Beta showed [As Kc] and {verb} (¥2.00)")
    assert _clubgg_bomb_evidence_matches(history, "¥")
    assert not _clubgg_bomb_evidence_matches(history.replace("(¥2.00)", "(¥1.00)"), "¥")
