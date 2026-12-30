"""Preserve explicit single-winner Betfair cash pot awards."""

import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.native_stars_tournament import PotRestore

_AWARD = re.compile(r"^(.+?) wins \$([0-9]+(?:\.[0-9]+)?) from (main pot|side pot #([1-9][0-9]*))(?: with .*)?$")


def _cents(value):
    units = Decimal(str(value)) * 100
    if not units.is_finite() or units < 0 or units != units.to_integral_value():
        raise ValueError("invalid amount")
    return int(units)


def _source_awards(text):
    sections = re.split(r"(?m)^\*\* Hand Conclusion \*\*\s*$", text)
    if len(sections) != 2 or not text.startswith("***** Betfair Poker Hand History for Game "):
        return None
    awards = {}
    for line in (line for line in sections[1].splitlines() if " wins " in line):
        match = _AWARD.fullmatch(line)
        if not match:
            return None
        name, amount, label, side = match.groups()
        pot = 0 if label == "main pot" else int(side)
        if pot in awards:
            return None
        awards[pot] = (name, _cents(amount))
    return awards


def betfair_pot_rows(hand):
    """Use explicit source awards only when each reconstructed layer has one winner.

    The difference between the layer and its sole award is its rake. No split,
    multi-board, dead-money or incomplete source is allocated by this path.
    """
    game = hand.gametype
    if (hand.sitename != "Betfair" or game.get("type") != "ring" or game.get("category") not in {"holdem", "omahahi"}
            or hand.runItTimes or hand.cashedOut or hand.pot.stp or any(hand.pot.common.values())
            or not hand.handText or len(hand.pot.pots) < 2):
        return []
    try:
        awards = _source_awards(hand.handText)
        if not awards or set(awards) != set(range(len(hand.pot.pots))):
            return []
        totals: Counter[str] = Counter()
        rows: list[list[Any]] = []
        for pot_id, (gross, eligible) in enumerate(hand.pot.pots):
            name, paid = awards[pot_id]
            gross = _cents(gross)
            if name not in hand.playerIds or name not in eligible or name in hand.folded or not 0 < paid <= gross:
                return []
            totals[name] += paid
            rows.append([None, pot_id, 0, "h", hand.playerIds[name], gross, paid, gross - paid])
        if totals != {name: _cents(value) for name, value in hand.collectees.items()}:
            return []
        if sum(row[7] for row in rows) != _cents(hand.rake):
            return []
        return rows
    except (ValueError, InvalidOperation):
        return []


def restore_betfair_pot_rows(hand, rows):
    """Retain stored layers only when their totals agree with the reopened hand."""
    if hand.runItTimes or hand.cashedOut or not rows:
        return PotRestore("unsupported", "unsupported_hand", [])
    observed: Counter[str] = Counter()
    restored: list[list[Any]] = []
    seen = set()
    try:
        expected = {name: _cents(value) for name, value in hand.collectees.items()}
        for pot_id, board, hilo, player_id, gross, paid, rake, name in rows:
            values = (pot_id, board, player_id, gross, paid, rake)
            if any(type(value) is not int for value in values):
                return PotRestore("conflicting", "invalid_row", [])
            if pot_id < 0 or board != 0 or hilo != "h" or player_id <= 0 or (pot_id, player_id) in seen:
                return PotRestore("conflicting", "invalid_row", [])
            if (name not in expected or (hand.playerIds and hand.playerIds.get(name) != player_id)
                    or paid <= 0 or rake < 0 or gross != paid + rake):
                return PotRestore("conflicting", "invalid_amount", [])
            seen.add((pot_id, player_id))
            observed[name] += paid
            restored.append([None, pot_id, board, hilo, player_id, gross, paid, rake])
        if (len({row[1] for row in restored}) < 2 or observed != expected
                or sum(row[7] for row in restored) != _cents(hand.rake)
                or sum(row[5] for row in restored) != _cents(hand.totalpot)):
            return PotRestore("conflicting", "total_mismatch", [])
    except (ValueError, InvalidOperation):
        return PotRestore("conflicting", "invalid_amount", [])
    return PotRestore("balanced", "stored_awards_match", restored)
