"""Preserve only explicit PokerNow hole cards through FPDB storage."""

import csv
from io import StringIO

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.pokernow_csv import read_pokernow_csv
from fpdb_3_legacy.pokernow_hand import build_pokernow_hand
from fpdb_3_legacy.pokernow_ledger import LedgerError, validate_pokernow_ledger
from tests.test_pokernow_import_2148 import ENTRIES, config_for, import_file


def entries(show):
    return [
        ENTRIES[0], ENTRIES[1], *ENTRIES[2:4], '"Alpha @ a" raises to 10 and go all in',
        '"Beta @ b" raises to 20 and go all in', 'Uncalled bet of 10 returned to "Beta @ b"',
        "Flop: [J♥, 6♣, 7♣]", "Turn: J♥, 6♣, 7♣ [10♦]", "River: J♥, 6♣, 7♣, 10♦ [A♠]",
        show, '"Alpha @ a" collected 20 from pot', ENTRIES[-1],
    ]


def parse(show):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["entry", "at", "order"])
    writer.writerows((entry, "2026-01-15T21:00:00Z", i) for i, entry in enumerate(entries(show)))
    stream.seek(0)
    return read_pokernow_csv(stream)


def test_explicit_show_cards_survive_database_reload(tmp_path):
    show = '"Alpha @ a" shows a [A♥, K♣].'
    config = config_for(tmp_path)
    parsed = parse(show)
    hand = build_pokernow_hand(config, parsed.hands[0], parsed.identities, "pgl-session1")
    player = hand.players[0][1]
    assert hand.holecards["PREFLOP"][player][1] == ["Ah", "Kc"]
    db = Database(config)
    try:
        db.recreate_tables()
        path = tmp_path / "poker_now_log_pgl-session1.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["entry", "at", "order"])
            writer.writerows((entry, "2026-01-15T21:00:00Z", i) for i, entry in enumerate(entries(show)))
        assert import_file(config, db, path)[0] == 1
        cursor = db.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        restored = hand_factory(cursor.fetchone()[0], config, db)
        assert restored.holecards["PREFLOP"][player][1] == ["Ah", "Kc"]
    finally:
        db.disconnect()


def test_description_does_not_invent_cards():
    parsed = parse('"Alpha @ a" shows a pair of aces (combination: A♠, A♥, J♥, 7♣, 6♣).')
    ledger = validate_pokernow_ledger(parsed.hands[0], parsed.identities)
    assert ledger.shown == {"Alpha @ a": None}


def test_shown_card_cannot_duplicate_board():
    parsed = parse('"Alpha @ a" shows a [A♠, K♣].')
    with pytest.raises(LedgerError, match="duplicate_cards"):
        validate_pokernow_ledger(parsed.hands[0], parsed.identities)
