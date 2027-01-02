"""Synthetic single-board Hi/Lo runouts through the HUD overlay (#1395)."""

from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QPixmap

from fpdb_3_legacy import Card, Mucked
from fpdb_3_legacy.Hud import Hud
from fpdb_3_legacy.hud_read_service import HudReadService
from tests.helpers.declared_history import NATIVE_POKERSTARS

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
BOARD = ("4d", "5h", "8c", "9d", "Tc")


def _hand(five, all_in):
    game = "5 Card Omaha Hi/Lo" if five else "Omaha Hi/Lo"
    hero = "As 2s Kh Qd" + (" Jc" if five else "")
    opponent = "Ac 3c Kd Qh" + (" Ts" if five else "")
    stack = 3 if all_in else 20
    actions = ("Hero: raises $2.00 to $3.00 and is all-in\nOpponent: calls $2.00 and is all-in\n"
               if all_in else "Hero: calls $0.50\nOpponent: checks\n")
    for street, card in (("FLOP", "4d 5h 8c"), ("TURN", "9d"), ("RIVER", "Tc")):
        prior = "" if street == "FLOP" else "[" + ("4d 5h 8c" if street == "TURN" else "4d 5h 8c 9d") + "] "
        actions += f"*** {street} *** {prior}[{card}]\n"
        if not all_in:
            actions += "Opponent: bets $1.00\nHero: calls $1.00\n"
    pot = 6 if all_in else 8
    return (
        f"PokerStars Hand #98700000000{int(five)}{int(all_in)}: {game} Pot Limit ($0.50/$1.00 USD) "
        "- 2026/09/01 20:05:00 ET\nTable 'Synthetic HiLo' 2-max Seat #1 is the button\n"
        f"Seat 1: Hero (${stack:.2f} in chips)\nSeat 2: Opponent (${stack:.2f} in chips)\n"
        "Hero: posts small blind $0.50\nOpponent: posts big blind $1.00\n*** HOLE CARDS ***\n"
        f"Dealt to Hero [{hero}]\n{actions}*** SHOW DOWN ***\n"
        f"Hero: shows [{hero}]\nOpponent: shows [{opponent}]\nHero collected ${pot:.2f} from pot\n"
        f"*** SUMMARY ***\nTotal pot ${pot:.2f} | Rake $0.00\nBoard [4d 5h 8c 9d Tc]\n"
        f"Seat 1: Hero (button) showed [{hero}] and won (${pot:.2f})\n"
        f"Seat 2: Opponent showed [{opponent}] and lost\n"
    )


@pytest.mark.parametrize("five", [False, True])
@pytest.mark.parametrize("all_in", [False, True])
def test_hilo_runout_reaches_both_readers_and_overlay(qapp, importer, fresh_db, tmp_path, five, all_in):
    path = tmp_path / "synthetic.txt"
    path.write_text(_hand(five, all_in), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT h.id, g.category FROM Hands h JOIN Gametypes g ON h.gametypeId = g.id")
    hand_id, category = cursor.fetchone()
    assert category == ("5_omaha8" if five else "omahahilo")
    cursor.execute("SELECT street FROM HandsActions WHERE handId = ? AND allIn = 1", (hand_id,))
    assert [row[0] for row in cursor.fetchall()] == ([0, 0] if all_in else [])
    service = SimpleNamespace(database=fresh_db)
    cards = HudReadService._cards(service, str(hand_id), category)
    assert all(sum(bool(card) for card in cards[seat]) == (5 if five else 4) for seat in (1, 2))
    expected_seats = ("As 2s Kh Qd" + (" Jc" if five else ""), "Ac 3c Kd Qh" + (" Ts" if five else ""))
    for seat, expected in enumerate(expected_seats, 1):
        assert {Card.valueSuitFromCard(c) for c in cards[seat] if c} == set(expected.split())
    classic = SimpleNamespace(db_hud_connection=fresh_db, poker_game=category)
    classic_cards = Hud.get_cards(classic, hand_id)
    assert all(classic_cards[key] == cards[key] for key in (1, 2, "common"))
    assert HudReadService._boards(service, str(hand_id), category) == Hud.get_board_cards(classic, hand_id) == []
    assert tuple(Card.valueSuitFromCard(c or 0) for c in cards["common"]) == BOARD

    images = {0: QPixmap(30, 42)}
    colors = {}
    for suit in "shdc":
        images[suit] = {}
        for rank in range(2, 15):
            color = QColor(rank * 15, "shdc".index(suit) * 60, 120)
            image = QPixmap(30, 42)
            image.fill(color)
            images[suit][rank] = image
            colors[(rank, suit)] = color
    hud = SimpleNamespace(
        parent=SimpleNamespace(deck=SimpleNamespace(get_all_card_images=lambda: images),
                               hud_params={"card_ht": 42, "card_wd": 30}),
        table=SimpleNamespace(x=20, y=20, width=400, height=300, topify=lambda _window: None),
        layout=SimpleNamespace(width=400, height=300, hh_seats=[None, 1, 2],
                               location=[None, (40, 80), (180, 80)], common=(80, 130)),
        max=2, stat_dict={}, site_parameters={}, aux_windows=[], poker_game=category, cards=cards,
    )
    overlay = Mucked.Flop_Mucked(hud, SimpleNamespace(), {"scale": 100, "timeout": 60})
    try:
        overlay.create()
        overlay.update_gui(hand_id)
        common = overlay.m_windows["common"]
        assert common.isVisible()
        pixels = common.seen_cards.pixmap().toImage()
        assert pixels.width() == 150
        for index, card in enumerate(cards["common"]):
            value = Card.valueSuitFromCard(card)
            rank, suit = "23456789TJQKA".index(value[0]) + 2, value[1]
            assert pixels.pixelColor(index * 30 + 15, 20) == colors[(rank, suit)]
        for seat in (1, 2):
            seat_pixels = overlay.m_windows[seat].seen_cards.pixmap().toImage()
            for index, card in enumerate(c for c in cards[seat] if c):
                value = Card.valueSuitFromCard(card)
                rank, suit = "23456789TJQKA".index(value[0]) + 2, value[1]
                assert seat_pixels.pixelColor(index * 30 + 15, 20) == colors[(rank, suit)]
        assert all(window.isVisible() for window in overlay.m_windows.values())
    finally:
        overlay.destroy()
        qapp.processEvents()
