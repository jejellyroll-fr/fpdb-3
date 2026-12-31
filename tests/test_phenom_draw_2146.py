"""Synthetic distinct Phenom draw variants."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.PhenomToFpdb import Phenom

VARIANTS = [
    ("Badugi Limit", "badugi", "2c 4d 7h 5s", 3),
    ("Badeucy Limit", "badeucey", "2c 4d 7h 5s Jh", 3),
    ("2-7 Single Draw No Limit", "27_1draw", "2c 4d 7h 5s Jh", 1),
]


def _history(label, cards, rounds):
    history = f"""Phenom Poker Hand #0000000000ad: {label} ($0.50/$1.00 USD) - 2026/05/10 12:00:00 ET
Table 'Example' 6-max Seat #2 is the button
Seat 2: Aster ($20 in chips)
Seat 5: Beryl ($20 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [{cards}]
Aster: raises $1 to $2
Beryl: calls $1
*** FIRST DRAW ***
Aster: discards 1 card [7h]
Aster: draws [8h]
Beryl: discards 2 cards
Beryl: draws 2 cards
Aster: checks
Beryl: checks
"""
    if rounds == 3:
        history += """*** SECOND DRAW ***
Aster: stands pat
Beryl: stands pat
Aster: checks
Beryl: checks
*** THIRD DRAW ***
Aster: stands pat
Beryl: stands pat
"""
    history += """Aster: bets $2
Beryl: folds
Aster collected $3.80 from pot
*** SUMMARY ***
Total pot $6 | Rake $0.20
"""
    return history


@pytest.mark.parametrize(("label", "category", "cards", "rounds"), VARIANTS)
def test_draw_variant_and_exchange_count(tmp_path, legacy_config, label, category, cards, rounds):
    path = tmp_path / "synthetic.txt"
    path.write_text(_history(label, cards, rounds), encoding="utf-8")
    (hand,) = Phenom(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert hand.gametype["category"] == category
    assert hand.totalpot == 4
    assert hand.totalcollected == Decimal("3.80")
    assert sum(a[1] == "discards" for a in hand.actions["DRAWONE"]) == 2
    assert len(hand.join_holecards("Aster", True, "DEAL")) == len(cards.split())
    assert ("DRAWTWO" in hand.actionStreets) is (rounds == 3)


@pytest.mark.parametrize(("label", "category", "cards", "rounds"), VARIANTS)
def test_draw_variant_import_duplicate_and_reload(tmp_path, importer, fresh_db, legacy_config, label, category, cards, rounds):
    from fpdb_3_legacy.Hand import hand_factory

    path = tmp_path / "synthetic.txt"
    path.write_text(_history(label, cards, rounds), encoding="utf-8")
    assert importer.addImportFile(str(path))
    assert importer.runImport()[:2] == (1, 0)
    retry = tmp_path / "retry.txt"
    retry.write_bytes(path.read_bytes())
    assert importer.addImportFile(str(retry))
    assert importer.runImport()[:2] == (0, 1)
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
    finally:
        cursor.close()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    assert hand.gametype["category"] == category
    assert len(hand.join_holecards("Aster", True, "DEAL")) == len(cards.split())
    assert ("DRAWTWO" in hand.actionStreets) is (rounds == 3)


def test_full_draw_deal_does_not_create_a_second_exchange(tmp_path, legacy_config):
    history = """Phenom Poker Hand #0000000000ae: Badugi Limit ($0.50/$1.00 USD) - 2026/05/10 12:00:00 ET
Table 'Example' 6-max Seat #2 is the button
Seat 2: Aster ($20 in chips)
Seat 5: Beryl ($20 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [2c 4d 7h 5s]
Aster: raises $1 to $2
Beryl: calls $1
*** FIRST DRAW ***
Aster: discards 1 card
Aster: draws 1 card
Dealt to Aster [2c 4d 8h 5s]
Beryl: checks
Aster: bets $1
Beryl: folds
Aster collected $3.80 from pot
*** SUMMARY ***
Total pot $5 | Rake $0.20
"""
    path = tmp_path / "synthetic.txt"
    path.write_text(history, encoding="utf-8")
    (hand,) = Phenom(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert sum(a[1] == "discards" for a in hand.actions["DRAWONE"]) == 1
    assert set(hand.join_holecards("Aster", asList=True, street="DRAWONE")) == {"2c", "4d", "8h", "5s"}


def test_single_draw_rejects_a_second_draw_marker(legacy_config):
    from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

    history = _history("2-7 Single Draw No Limit", "2c 4d 7h 5s Jh", 3)
    parser = Phenom(config=legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbHandPartial, match="draw markers out of order"):
        parser.processHand(history)


@pytest.mark.parametrize("label", ["Badugi Limit", "Badeucy Limit", "2-7 Single Draw No Limit"])
def test_tournament_headers_remain_unsupported(legacy_config, label):
    from fpdb_3_legacy.HandHistoryConverter import FpdbParseError

    history = f"Phenom Poker Hand #0000000000ad: Tournament #example-uuid, {label} - Level 1 (1/2) - "
    parser = Phenom(config=legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbParseError, match="Unsupported"):
        parser.determineGameType(history)


def test_full_deal_fills_unknown_kept_cards(legacy_config):
    history = _history("Badugi Limit", "2c 4d 7h 5s", 1)
    history = history.replace("discards 1 card [7h]", "discards 1 card").replace(
        "draws [8h]", "draws [8h]\nDealt to Aster [2c 4d 8h 5s]"
    )
    hand = Phenom(config=legacy_config, in_path="synthetic.txt", autostart=False).processHand(history)
    assert sum(a[1] == "discards" for a in hand.actions["DRAWONE"] if a[0] == "Aster") == 1
    assert set(hand.join_holecards("Aster", asList=True, street="DRAWONE")) == {"2c", "4d", "8h", "5s"}


def test_full_deal_cannot_keep_an_explicitly_discarded_card_instead_of_a_kept_card(legacy_config):
    from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

    history = _history("Badugi Limit", "2c 4d 7h 5s", 1)
    history = history.replace("draws [8h]", "draws 1 card\nDealt to Aster [2c 4d 7h 8h]")
    parser = Phenom(config=legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbHandPartial, match="draw deal differs"):
        parser.processHand(history)


def test_summary_matching_neither_pot_total_is_rejected(legacy_config):
    from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

    history = _history("Badugi Limit", "2c 4d 7h 5s", 1).replace("Total pot $6", "Total pot $99")
    parser = Phenom(config=legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbHandPartial, match="do not reconcile"):
        parser.processHand(history)
