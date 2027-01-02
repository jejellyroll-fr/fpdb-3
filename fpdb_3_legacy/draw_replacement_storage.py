"""Persist explicitly dealt draw replacements without inferring hidden cards."""

import json
import re
from enum import StrEnum

STREETS = frozenset(("DRAWONE", "DRAWTWO", "DRAWTHREE"))
CARD = re.compile(r"(?:[2-9TJQKA][cdhs]|0x)\Z")
MAX_BYTES = 16384


class ReplacementLoadState(StrEnum):
    NOT_LOADED = "not_loaded"
    NO_EVIDENCE = "no_evidence"
    KNOWN = "known"
    INVALID = "invalid"


def _valid(street, player, cards):
    return (street in STREETS and isinstance(player, str) and 0 < len(player) <= 255
            and isinstance(cards, (list, tuple)) and 0 < len(cards) <= 5
            and all(isinstance(card, str) and CARD.fullmatch(card) for card in cards)
            and len({card for card in cards if card != "0x"}) == sum(card != "0x" for card in cards))


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate draw evidence key")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("Invalid draw evidence JSON constant")


def decode_replacements(raw):
    """Return the load state and validated evidence from a stored record."""
    if raw is None:
        return ReplacementLoadState.NO_EVIDENCE, {}
    try:
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_BYTES:
            return ReplacementLoadState.INVALID, {}
        record = json.loads(raw, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
        if (not isinstance(record, dict) or (not isinstance(record.get("version"), int) or isinstance(record.get("version"), bool)) or record["version"] != 1
                or not isinstance(record.get("draws"), list)):
            return ReplacementLoadState.INVALID, {}
        result = {}
        for street, player, cards in record["draws"]:
            if not _valid(street, player, cards) or (street, player) in result:
                return ReplacementLoadState.INVALID, {}
            result[street, player] = tuple(cards)
        return (ReplacementLoadState.KNOWN if result else ReplacementLoadState.NO_EVIDENCE), result
    except (ValueError, TypeError, RecursionError):
        return ReplacementLoadState.INVALID, {}


def _decode(raw):
    return decode_replacements(raw)[1]


def _available(db):
    cached = getattr(db, "_draw_replacement_storage", None)
    if cached is not None:
        return cached
    inspect = getattr(db, "_get_table_columns", None)
    if not inspect:
        return False
    available = "drawreplacementevidence" in {column.casefold() for column in inspect("Hands")}
    db._draw_replacement_storage = available
    return available


def store_replacements(db, hands):
    """Store only observations made by a parser, in the hand import transaction."""
    rows = []
    for hand in hands:
        evidence = getattr(hand, "drawReplacementEvidence", {})
        if not evidence:
            continue
        draws = []
        for (street, player), cards in sorted(evidence.items()):
            if not _valid(street, player, cards):
                raise ValueError("Invalid draw replacement evidence")
            draws.append((street, player, cards))
        raw = json.dumps({"version": 1, "draws": draws}, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Draw replacement evidence exceeds the storage limit")
        rows.append((raw, hand.dbid_hands))
    if not rows:
        return
    if not _available(db):
        raise RuntimeError("Draw replacement evidence storage is unavailable")
    cursor = db.get_cursor()
    try:
        statements = {"?": "UPDATE Hands SET drawReplacementEvidence=? WHERE id=?",
                      "%s": "UPDATE Hands SET drawReplacementEvidence=%s WHERE id=%s"}
        cursor.executemany(statements[db.sql.query["placeholder"]], rows)
    finally:
        cursor.close()


def load_replacement_record(db, hand_id):
    """Old databases and malformed records carry no replacement evidence."""
    if not _available(db):
        return ReplacementLoadState.NO_EVIDENCE, {}
    cursor = db.get_cursor()
    try:
        statements = {"?": "SELECT drawReplacementEvidence FROM Hands WHERE id=?",
                      "%s": "SELECT drawReplacementEvidence FROM Hands WHERE id=%s"}
        cursor.execute(statements[db.sql.query["placeholder"]], (hand_id,))
        row = cursor.fetchone()
    finally:
        cursor.close()
    return decode_replacements(row[0] if row else None)


def load_replacements(db, hand_id):
    """Return validated evidence for callers using an individual read."""
    return load_replacement_record(db, hand_id)[1]


def recorded_replacements(hand, street, player, count):
    cards = getattr(hand, "drawReplacementEvidence", {}).get((street, player))
    if _valid(street, player, cards) and len(cards) == count:
        entry = getattr(hand, "holecards", {}).get(street, {}).get(player)
        held = set(entry[0]) | set(entry[1]) if entry else set()
        previous = getattr(hand, "holecards", {}).get("DEAL", {}).get(player)
        for earlier in ("DRAWONE", "DRAWTWO", "DRAWTHREE"):
            if earlier == street:
                break
            previous = getattr(hand, "holecards", {}).get(earlier, {}).get(player) or previous
        before = set(previous[0]) | set(previous[1]) if previous else set()
        discards = next((str(action[3]).split() for action in hand.actions.get(street, ())
                         if action[0] == player and action[1] == "discards" and len(action) > 3), [])
        retained = before - set(discards) - {"0x"}
        if set(cards) - {"0x"} <= held and not retained.intersection(cards):
            return list(cards)
    return None
