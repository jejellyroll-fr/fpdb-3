"""Translate validated synthetic PokerNow ledgers into FPDB hands."""

import csv
from io import StringIO

import pytest

from fpdb_3_legacy.pokernow_csv import read_pokernow_csv
from fpdb_3_legacy.pokernow_hand import build_pokernow_hand
from fpdb_3_legacy.pokernow_ledger import LedgerError


def read(events, timestamp="2026-01-15T21:00:00Z"):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["entry", "at", "order"])
    entries = [
        '-- starting hand #1 (id: hand1) (No Limit Texas Hold\'em) (dealer: "Alpha") --',
        *events, "-- ending hand #1 --",
    ]
    writer.writerows((entry, timestamp, index) for index, entry in enumerate(entries))
    stream.seek(0)
    return read_pokernow_csv(stream)


FOLD = [
    'Player stacks: #1 "Alpha @ a" (10) | #2 "Beta @ b" (20)',
    '"Alpha @ a" posts a small blind of 1', '"Beta @ b" posts a big blind of 2',
    '"Alpha @ a" folds', 'Uncalled bet of 1 returned to "Beta @ b"', '"Beta @ b" collected 2 from pot',
]


def test_build_hand_preserves_accounting_and_scopes_ids(legacy_config, monkeypatch):
    monkeypatch.setattr(legacy_config, "get_site_id", lambda _site: 168)
    parsed = read(FOLD)
    hand = build_pokernow_hand(legacy_config, parsed.hands[0], parsed.identities, "session1")
    other = build_pokernow_hand(legacy_config, parsed.hands[0], parsed.identities, "session2")
    assert 0 < int(hand.handid) < 2**63
    assert hand.handid != other.handid
    assert hand.players[0][1] != other.players[0][1]
    assert hand.startTime.isoformat() == "2026-01-15T21:00:00"
    assert hand.gametype["currency"] == "play"
    assert hand.buttonpos == 1
    assert hand.totalpot == hand.totalcollected == 2
    assert sorted(hand.net_collected.values()) == [-1, 1]
    assert all(p[1].startswith("PN-") for p in hand.players)
    hand.assembleHand()
    assert len(hand.handsplayers) == 2


def test_missing_time_or_session_is_never_invented(legacy_config):
    parsed = read(FOLD, timestamp="")
    with pytest.raises(LedgerError, match="missing_session_or_utc_time"):
        build_pokernow_hand(legacy_config, parsed.hands[0], parsed.identities, "session")
    parsed = read(FOLD)
    with pytest.raises(LedgerError, match="missing_session_or_utc_time"):
        build_pokernow_hand(legacy_config, parsed.hands[0], parsed.identities, "")


def test_ante_is_included_in_native_profit(legacy_config, monkeypatch):
    monkeypatch.setattr(legacy_config, "get_site_id", lambda _site: 168)
    entries = [
        FOLD[0], '"Alpha @ a" posts an ante of 1', '"Beta @ b" posts an ante of 1',
        *FOLD[1:-1], '"Beta @ b" collected 4 from pot',
    ]
    parsed = read(entries)
    hand = build_pokernow_hand(legacy_config, parsed.hands[0], parsed.identities, "session")
    assert hand.layeredAntes
    assert hand.totalpot == hand.totalcollected == 4
    assert sorted(hand.net_collected.values()) == [-2, 2]
    hand.assembleHand()


def test_all_in_board_and_return_survive_fpdb_model(legacy_config, monkeypatch):
    monkeypatch.setattr(legacy_config, "get_site_id", lambda _site: 168)
    parsed = read([
        FOLD[0], *FOLD[1:3], '"Alpha @ a" raises to 10 and go all in',
        '"Beta @ b" raises to 20 and go all in', 'Uncalled bet of 10 returned to "Beta @ b"',
        "Flop: [J♥, 6♣, 7♣]", "Turn: J♥, 6♣, 7♣ [10♦]", "River: J♥, 6♣, 7♣, 10♦ [A♠]",
        '"Alpha @ a" collected 20 from pot',
    ])
    hand = build_pokernow_hand(legacy_config, parsed.hands[0], parsed.identities, "session")
    assert hand.board["FLOP"] == ["Jh", "6c", "7c"]
    assert hand.board["TURN"] == ["Td"]
    assert hand.getStreetTotals()[1:4] == [20, 20, 20]
    assert hand.totalpot == 20
    assert sorted(hand.net_collected.values()) == [-10, 10]
    hand.assembleHand()
