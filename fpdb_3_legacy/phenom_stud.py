"""Phenom Stud parsing. Deal evidence and showdown evidence remain separate."""

import re

from fpdb_3_legacy import Card
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

STUD_GAMES = {
    "7 Card Stud": "studhi",
    "7 Card Stud Hi/Lo": "studhilo",
    "Razz": "razz",
    "2-7 Razz": "27_razz",
}
STREETS = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
MARKERS = ("3RD STREET", "4TH STREET", "5TH STREET", "6TH STREET", "7TH STREET")
_DEAL = re.compile(r"^Dealt to (.+?) \[([^\]]+)\](?: \[([^\]]+)\])?\s*$", re.MULTILINE)
_CARD = re.compile(r"(?:[2-9TJQKA][cdhs]|X|0x)")
_SHOW = re.compile(r"^(.+?): shows \[([^\]]+)\]", re.MULTILINE)


def _cards(text):
    cards = text.split()
    if not cards or any(not _CARD.fullmatch(c) for c in cards):
        raise FpdbHandPartial("Invalid Phenom Stud cards")
    known = [c for c in cards if c not in ("X", "0x")]
    if len(set(known)) != len(known):
        raise FpdbHandPartial("Duplicate Phenom Stud cards")
    return ["0x" if c == "X" else c for c in cards]


def mark_streets(hand):
    parts = re.split(
        r"^\*\*\* (3RD STREET|4TH STREET|5TH STREET|6TH STREET|7TH STREET|SHOW DOWN|SUMMARY) \*\*\*\s*$",
        hand.handText,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    if len(parts) < 3 or parts[1].upper() != MARKERS[0]:
        raise FpdbHandPartial("Phenom Stud lacks third street")
    expected = 0
    for marker, body in zip(parts[1::2], parts[2::2], strict=True):
        marker = marker.upper()
        if marker in ("SHOW DOWN", "SUMMARY"):
            break
        if expected >= len(MARKERS) or marker != MARKERS[expected]:
            raise FpdbHandPartial("Phenom Stud streets out of order")
        hand.streets[STREETS[expected]] = body
        expected += 1


def read_cards(hand):
    previous = {}
    for index, street in enumerate(STREETS):
        text = hand.streets.get(street) or ""
        seen = set()
        for deal in _DEAL.finditer(text):
            name = deal[1]
            hand.checkPlayerExists(name, "Phenom Stud deal")
            if name in seen:
                raise FpdbHandPartial("Duplicate Phenom Stud street deal")
            seen.add(name)
            down = _cards(deal[2])
            up = _cards(deal[3]) if deal[3] else []
            cards = down + up
            expected = index + 3
            if index == 0:
                if len(cards) != 3:
                    raise FpdbHandPartial("Invalid Phenom Stud third street")
                if "0x" not in down and len(down) == 2:
                    hand.hero = name
                    hand.dealt.add(name)
                hand.addHoleCards(street, name, closed=cards[:2], open=cards[2:])
                previous[name] = cards
                continue
            if len(cards) not in (1, expected):
                raise FpdbHandPartial("Invalid Phenom Stud cumulative deal")
            _add_later_card(hand, previous, name, street, index, cards)


def _add_later_card(hand, previous, name, street, index, cards):
    prior = previous.get(name, ["0x"] * 3)
    if len(cards) == index + 3 and any(a != b and a != "0x" and b != "0x" for a, b in zip(prior, cards[:-1])):
        raise FpdbHandPartial("Phenom Stud deal conflicts with earlier cards")
    if name not in previous:
        hand.addHoleCards("THIRD", name, closed=["0x", "0x"], open=["0x"])
    for missing in STREETS[len(prior) - 2 : index]:
        hand.addHoleCards(missing, name, open=["0x"])
        prior.append("0x")
    card = cards[-1:]
    hand.addHoleCards(street, name, **({"closed": card} if street == "SEVENTH" else {"open": card}))
    previous[name] = prior + card


def read_shows(hand):
    for show in _SHOW.finditer(hand.handText):
        name, cards = show[1], _cards(show[2])
        hand.checkPlayerExists(name, "Phenom Stud show")
        if not 3 <= len(cards) <= 7 or name in hand.phenomStudShows:
            raise FpdbHandPartial("Invalid Phenom Stud show")
        hand.phenomStudShows[name] = cards
        hand.shown.add(name)


def store_shows(hand, name, stats):
    # Stud uses at most seven live cards. Separate slots retain the actual
    # showdown without revealing it on earlier streets during replay.
    for i, card in enumerate(hand.phenomStudShows.get(name, ()), 8):
        stats[f"card{i}"] = Card.encodeCard(card) or -1
    for street in STREETS:
        groups = hand.holecards.get(street, {}).get(name)
        if groups:
            cards = groups[1] + groups[0]
            start = 1 if street == "THIRD" else STREETS.index(street) + 3
            for offset, card in enumerate(cards):
                stats[f"card{start + offset}"] = Card.encodeCard(card) or -1


def restore_shows(hand, name, row):
    live = [row[f"card{i}"] or 0 for i in range(1, 8)]

    def decode(values):
        return [Card.valueSuitFromCard(c) if c > 0 else "0x" for c in values]

    if any(live[:3]):
        initial = decode(live[:3])
        hand.addHoleCards("THIRD", name, closed=initial[:2], open=initial[2:])
    for index, street in enumerate(STREETS[1:], 3):
        if live[index]:
            card = decode(live[index : index + 1])
            hand.addHoleCards(street, name, **({"closed": card} if street == "SEVENTH" else {"open": card}))
    cards = [row[f"card{i}"] or 0 for i in range(8, 15)]
    if any(cards):
        hand.phenomStudShows[name] = [
            Card.valueSuitFromCard(c) if c > 0 else "0x" for c in cards[: max(i for i, c in enumerate(cards, 1) if c)]
        ]
        hand.shown.add(name)


def showdown_cards(hand, name):
    """Return a complete holding for evaluation without changing live cards."""
    shown = hand.phenomStudShows.get(name, [])
    if len(shown) == 7 and all(card not in ("0x", "X") for card in shown):
        return list(shown)
    live = hand.join_holecards(name, asList=True)
    if len(live) == 7 and all(card not in ("0x", "X") for card in live):
        return live
    return None
