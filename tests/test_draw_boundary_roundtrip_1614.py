"""Folded players must not acquire draws during SQL reload or export."""

from io import StringIO
from pathlib import Path

import pytest

from fpdb_3_legacy.draw_exchange import DrawExchangeExportWarning
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.declared_history import add_declared_fixture
from tests.test_phenom_converter import HISTORY

SOURCE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/triple_draw.txt"
STREETS = ("DRAWONE", "DRAWTWO", "DRAWTHREE")
EXPECTED = (
    (("rumble1111", "discards", 2), ("cypis28", "discards", 2), ("bakter9", "discards", 1)),
    (("cypis28", "discards", 1), ("bakter9", "stands pat", 0)),
    (("cypis28", "stands pat", 0), ("bakter9", "stands pat", 0)),
)


def _draws(hand):
    return tuple(
        tuple(
            (action[0], action[1], int(action[2]) if action[1] == "discards" else 0)
            for action in hand.actions.get(street, ())
            if action[1] in ("discards", "stands pat")
        )
        for street in STREETS
    )


def test_fold_and_all_in_draw_boundaries_survive_reload_export(importer, fresh_db):
    add_declared_fixture(importer, SOURCE, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[:2] == (1, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, fresh_db.config, fresh_db)
    hand.stats.getStats(hand)
    assert _draws(hand) == EXPECTED
    output = StringIO()
    hand.writeHand(output)
    reparsed = PokerStars(config=fresh_db.config, autostart=False).processHand(output.getvalue())
    assert _draws(reparsed) == EXPECTED
    fresh_db.rebuild_cache(None, None, "HudCache")
    reloaded = hand_factory(hand_id, fresh_db.config, fresh_db)
    reloaded.stats.getStats(reloaded)
    assert _draws(reloaded) == EXPECTED
    importer.clearFileList()
    add_declared_fixture(importer, SOURCE, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[:2] == (0, 1)


def test_partial_hero_exchange_after_sql_reload(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(HISTORY.replace("Aster: discards 2 cards [5s Jh]", "Aster: discards 2 cards"), encoding="utf-8")
    importer.addImportFile(str(source), "Phenom")
    assert importer.runImport()[:2] == (1, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, fresh_db.config, fresh_db)
    hand.stats.getStats(hand)
    cards = hand.join_holecards("Aster", asList=True, street="DRAWTWO")
    assert cards.count("0x") == 3 and set(cards) - {"0x"} == {"3c", "8d"}
    output = StringIO()
    with pytest.warns(DrawExchangeExportWarning, match="partial draw exchange"):
        hand._write_draw_exchange(output, "DRAWTWO", "Aster")
    assert output.getvalue() == ""


def test_walk_before_first_draw_creates_no_exchange(tmp_path, importer, fresh_db):
    source = tmp_path / "walk.txt"
    source.write_text(
        """Phenom Poker Hand #0000000000ac: 2-7 Triple Draw Limit ($0.50/$1.00 USD) - 2026/05/10 12:00:00 ET
Table 'Example' 6-max Seat #2 is the button
Seat 2: Aster ($20.00 in chips)
Seat 5: Beryl ($20.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [2c 4d 7h 5s Jh]
Aster: folds
Uncalled bet ($0.50) returned to Beryl
Beryl collected $0.95 from pot
*** SUMMARY ***
Total pot $1.50 | Rake $0.05
""",
        encoding="utf-8",
    )
    importer.addImportFile(str(source), "Phenom")
    assert importer.runImport()[:2] == (1, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, fresh_db.config, fresh_db)
    hand.stats.getStats(hand)
    assert _draws(hand) == ((), (), ())
    output = StringIO()
    hand.writeHand(output)
    reparsed = PokerStars(config=fresh_db.config, autostart=False).processHand(output.getvalue())
    assert _draws(reparsed) == ((), (), ())


def test_fold_and_return_on_second_draw_do_not_create_third(tmp_path, importer, fresh_db):
    source = (
        HISTORY.split("*** THIRD DRAW ***", 1)[0].replace(
            "Beryl: calls $2.00\n",
            "Beryl: folds\nUncalled bet ($2.00) returned to Aster\nAster collected $5.90 from pot\n",
        )
        + "*** SUMMARY ***\nTotal pot $8.00 | Rake $0.10\n"
    )
    path = tmp_path / "second-draw-fold.txt"
    path.write_text(source, encoding="utf-8")
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[:2] == (1, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, fresh_db.config, fresh_db)
    hand.stats.getStats(hand)
    expected = (
        (("Beryl", "discards", 2), ("Aster", "stands pat", 0)),
        (("Beryl", "discards", 1), ("Aster", "discards", 2)),
        (),
    )
    assert _draws(hand) == expected
    output = StringIO()
    hand.writeHand(output)
    reparsed = PokerStars(config=fresh_db.config, autostart=False).processHand(output.getvalue())
    assert _draws(reparsed) == expected
