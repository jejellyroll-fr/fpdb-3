"""Check legacy room-scoped hand identities before creating dependent rows."""

from datetime import datetime
from decimal import Decimal


def legacy_hand_number(value):
    """Reject IDs the numeric schema cannot represent without losing information."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 0 <= value <= 2**63 - 1 else None
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        if len(value) > 19 or (len(value) > 1 and value.startswith("0")):
            return None
        number = int(value)
        return number if number <= 2**63 - 1 else None
    return None


def hero_seat(hand):
    return next((_seat_number(player[0], player[1]) for player in hand.players if player[1] == hand.hero), 0)


def _seat_number(value, name):
    # BetOnline uses -1 for an explicitly unknown player or dead money.
    if name in ("Unknown player", "Dead") and (value == "-1" or isinstance(value, int) and value == -1):
        return -1
    return legacy_hand_number(value)


def _time(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        from fpdb_3_legacy.Hand import canonical_datetime_utc

        return canonical_datetime_utc(value)
    return str(value or "")


def _game_facts(game_type, base, category, limit, currency, *stakes):
    return (game_type, base, category, limit, currency, *stakes)


def stored_blind_cents(value):
    """Convert a blind exactly as the legacy game-type insert does."""
    return None if value is None else int(Decimal(value) * 100)


def _facts(hand):
    game = hand.gametype
    seats = [_seat_number(player[0], player[1]) for player in hand.players]
    if any(seat is None for seat in seats) or len(set(seats)) != len(seats):
        return None
    players = tuple(sorted((seat, player[1][:32] if player[1] else " ") for seat, player in zip(seats, hand.players, strict=True)))
    sb = stored_blind_cents(game.get("sb"))
    bb = stored_blind_cents(game.get("bb"))
    return (
        _time(hand.startTime),
        *_game_facts(
            game.get("type"),
            game.get("base"),
            game.get("category"),
            game.get("limitType"),
            game.get("currency"),
            sb,
            bb,
            bb or 0,
            (bb or 0) * 2,
            int((game.get("ante") or 0) * 100),
            game.get("mix"),
        ),
        players,
    )


def classify_hands(hands, stored_rows, duplicate_hands=None):
    """Return accepted hands and counts of duplicates and conflicting IDs.

    The room and ID form the legacy namespace. Additional facts can disprove
    equivalence but are never used to merge different room/ID keys.
    """
    known: dict[tuple, set[tuple]] = {}
    for row in stored_rows:
        number, site, seat, start, game_type, base, category, limit, *game_facts, players = row
        facts = (_time(start), *_game_facts(game_type, base, category, limit, *game_facts), players)
        known.setdefault((number, site, None), set()).add(facts)
        known.setdefault((number, site, seat), set()).add(facts)
    accepted = []
    duplicates = conflicts = 0
    for hand in hands:
        number = legacy_hand_number(hand.handid)
        if number is None:
            conflicts += 1
            continue
        facts = _facts(hand)
        if facts is None:
            conflicts += 1
            continue
        key = (number, hand.siteId, hero_seat(hand) if hand.publicDB else None)
        if key in known:
            if known[key] == {facts}:
                duplicates += 1
                if duplicate_hands is not None:
                    duplicate_hands.append(hand)
            else:
                conflicts += 1
            continue
        known[key] = {facts}
        accepted.append(hand)
    return accepted, duplicates, conflicts
