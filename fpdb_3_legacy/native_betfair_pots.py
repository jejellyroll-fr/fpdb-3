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


def _eligible_hand(hand):
    game = hand.gametype
    return (
        hand.sitename == "Betfair" and game.get("type") == "ring"
        and game.get("category") in {"holdem", "omahahi"}
        and not hand.runItTimes and not hand.cashedOut and not hand.pot.stp
        and not any(hand.pot.common.values()) and bool(hand.handText) and len(hand.pot.pots) >= 2
    )


def betfair_pot_rows(hand):
    """Use explicit source awards only when each reconstructed layer has one winner.

    The difference between the layer and its sole award is its rake. No split,
    multi-board, dead-money or incomplete source is allocated by this path.
    """
    if not _eligible_hand(hand):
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
                raise ValueError("invalid award")
            totals[name] += paid
            rows.append([None, pot_id, 0, "h", hand.playerIds[name], gross, paid, gross - paid])
        if totals != {name: _cents(value) for name, value in hand.collectees.items()}:
            return []
        if sum(row[7] for row in rows) != _cents(hand.rake):
            return []
        return rows
    except (ValueError, InvalidOperation):
        return []


def _valid_stored_amount(hand, expected, name, player_id, gross, paid, rake):
    return (name in expected and (not hand.playerIds or hand.playerIds.get(name) == player_id)
            and paid > 0 and rake >= 0 and gross == paid + rake)


def _valid_stored_keys(pot_id, board, hilo, player_id, seen):
    return (pot_id >= 0 and board == 0 and hilo == "h" and player_id > 0
            and pot_id not in seen)


def _matches_reconstructed_layer(hand, pot_id, name, gross):
    if pot_id >= len(hand.pot.pots):
        return False
    layer_gross, eligible = hand.pot.pots[pot_id]
    return gross == _cents(layer_gross) and name in eligible and name not in hand.folded


def _stored_row_problem(hand, expected, seen, row):
    pot_id, board, hilo, player_id, gross, paid, rake, name = row
    values = (pot_id, board, player_id, gross, paid, rake)
    if (any(not isinstance(value, int) or isinstance(value, bool) for value in values)
            or not _valid_stored_keys(pot_id, board, hilo, player_id, seen)):
        return "invalid_row"
    if not _valid_stored_amount(hand, expected, name, player_id, gross, paid, rake):
        return "invalid_amount"
    if not _matches_reconstructed_layer(hand, pot_id, name, gross):
        return "layer_mismatch"
    return None


def _matching_totals(restored, observed, expected, hand):
    return (len(restored) == len(hand.pot.pots) >= 2 and observed == expected
            and sum(row[7] for row in restored) == _cents(hand.rake)
            and sum(row[5] for row in restored) == _cents(hand.totalpot))


def restore_betfair_pot_rows(hand, rows):
    """Retain stored layers only when their totals agree with the reopened hand."""
    if hand.runItTimes or hand.cashedOut or not rows:
        return PotRestore("unsupported", "unsupported_hand", [])
    observed: Counter[str] = Counter()
    restored: list[list[Any]] = []
    seen: set[int] = set()
    try:
        expected = {name: _cents(value) for name, value in hand.collectees.items()}
        for row in rows:
            pot_id, board, hilo, player_id, gross, paid, rake, name = row
            problem = _stored_row_problem(hand, expected, seen, row)
            if problem:
                return PotRestore("conflicting", problem, [])
            seen.add(pot_id)
            observed[name] += paid
            restored.append([None, pot_id, board, hilo, player_id, gross, paid, rake])
        if not _matching_totals(restored, observed, expected, hand):
            return PotRestore("conflicting", "total_mismatch", [])
    except (ValueError, InvalidOperation):
        return PotRestore("conflicting", "invalid_amount", [])
    return PotRestore("balanced", "stored_awards_match", restored)
