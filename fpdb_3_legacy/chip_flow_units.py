"""Sample predicates and verified per-hand big-blind conversion."""

from fractions import Fraction
from typing import Any


def sample_predicates(filters, placeholder):
    if placeholder not in {"?", "%s"}:
        raise ValueError("Unsupported SQL parameter placeholder")
    clauses, params = [], []
    for column, value in (("g.category", filters.variant), ("g.limitType", filters.limit_type),
                          ("g.bigBlind", filters.big_blind)):
        if value is not None:
            clauses.append(f"{column} = {placeholder}")  # nosec B608  # nosemgrep - fixed columns and validated placeholder
            params.append(value)
    if filters.player_id is not None:
        position = f" AND hp.position = {placeholder}" if filters.position is not None else ""
        clauses.append("EXISTS (SELECT 1 FROM HandsPlayers hp WHERE hp.handId=h.id "
                       f"AND hp.playerId = {placeholder}{position})")  # nosec B608  # nosemgrep - validated placeholder
        params.append(filters.player_id)
        if filters.position is not None:
            params.append(filters.position)
    return clauses, tuple(params)


def normalized_amount(sources, blinds):
    """Return exact BB, or None when any contributing hand lacks a verified blind."""
    total = Fraction()
    for hand, amount in sources:
        blind = blinds.get(hand)
        if not isinstance(blind, int) or isinstance(blind, bool) or blind <= 0:
            return None
        total += Fraction(amount, blind)
    return total


def load_blinds(db, hand_ids):
    """Require one recorded full big blind matching the game definition."""
    placeholder = db.sql.query["placeholder"]
    if placeholder not in {"?", "%s"}:
        raise ValueError("Unsupported SQL parameter placeholder")
    cursor = db.get_cursor()
    ids = list(dict.fromkeys(hand_ids))
    result = {}
    try:
        for offset in range(0, len(ids), 200):
            batch = ids[offset:offset + 200]
            slots = ",".join([placeholder] * len(batch))
            cursor.execute(
                "SELECT a.handId,a.amount,g.bigBlind,g.base FROM HandsActions a "
                "JOIN Hands h ON h.id=a.handId JOIN Gametypes g ON g.id=h.gametypeId "
                f"WHERE a.actionId=4 AND a.handId IN ({slots})", tuple(batch))  # nosec B608  # nosemgrep
            candidates: dict[int, list[tuple[Any, Any, Any]]] = {}
            for hand, amount, nominal, base in cursor.fetchall():
                candidates.setdefault(hand, []).append((amount, nominal, base))
            for hand, rows in candidates.items():
                if len(rows) == 1:
                    amount, nominal, base = rows[0]
                    if isinstance(amount, int) and not isinstance(amount, bool) and amount > 0 and amount == nominal and base in {"hold", "draw"}:
                        result[hand] = amount
    finally:
        cursor.close()
    return result
