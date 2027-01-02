"""Check legacy room-scoped hand identities before creating dependent rows."""

import json
from datetime import datetime
from decimal import Decimal

PLAYER_NAME_MAX_LENGTH = 32  # Players.name on all supported backends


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


def _board(cards):
    """Normalize flop order while preserving turn and river positions."""
    cards = tuple(card or 0 for card in cards)
    if len(cards) != 5:
        return (0, 0, 0, 0, 0)
    flop = tuple(sorted(cards[:3]))
    return (*flop, *cards[3:])


def _hand_board(hand):
    from fpdb_3_legacy import Card

    if hand.gametype.get("base") != "hold":
        return _board(())
    board = getattr(hand, "board", {})
    flop = list(board.get("FLOP", []))
    turn = list(board.get("TURN", []))
    river = list(board.get("RIVER", []))
    cards = (flop + ["0x"] * 3)[:3] + (turn + ["0x"])[:1] + (river + ["0x"])[:1]
    return _board([Card.encodeCard(card) for card in cards])


def _compatible(left, right):
    # Different board coverage leaves equivalence unproven. Keep the hand for review.
    left_stacks, right_stacks = dict(left[-3]), dict(right[-3])
    return (left[:-3] == right[:-3] and left[-1] == right[-1]
            and left[-2] == right[-2]
            and all(not a or not right_stacks.get(seat) or a == right_stacks[seat]
                    for seat, a in left_stacks.items()))


def _source_identity(decision):
    """Keep a declaration's namespace distinct from an inferred room.

    Format is deliberately excluded so the same declared source can be read
    through different grammars. Invalid stored records cannot establish a match.
    """
    if decision is None:
        return None
    if isinstance(decision, str):
        try:
            from fpdb_3_legacy.hand_provenance import HandProvenance

            decision = HandProvenance.from_record(json.loads(decision))
        except (ValueError, KeyError, TypeError, AttributeError):
            return ("invalid_provenance",)
    return (decision.room, decision.network, decision.id_namespace, decision.kind, decision.reason,
            decision.source_hand_id)


def _same_source(previous, current, number):
    if previous == current:
        return True
    # Older provenance records may lack the raw ID. The legacy numeric key
    # establishes it only when the new source token is its exact decimal form.
    return (isinstance(previous, tuple) and isinstance(current, tuple)
            and len(previous) == len(current) == 6 and previous[:5] == current[:5]
            and previous[5] is None and current[5] == str(number))


def _action_identity(hand):
    """Normalize actions to the values stored in HandsActions, when available."""
    if not hasattr(hand, "actions") or not hasattr(hand, "actionStreets"):
        return None
    result = []
    for street_index, street in enumerate(hand.actionStreets):
        for action in hand.actions.get(street, ()):
            player, kind = action[:2]
            action_id = 18 if kind == "allin" else hand.ACTION.get(kind)
            if action_id is None:
                return None
            amount = raise_to = called = discarded = 0
            if kind == "discards":
                discarded = int(action[2]) if len(action) > 2 else -1
            else:
                if len(action) > 2:
                    amount = int(Decimal(action[2]) * 100)
                if kind in ("raises", "completes") and len(action) > 4:
                    raise_to = int(Decimal(action[3]) * 100)
                    called = int(Decimal(action[4]) * 100)
            result.append((street_index - 1, str(player), action_id, amount, raise_to, called, discarded))
    return tuple(result) or None


def _stacks(players):
    """Zero and missing stacks do not establish a starting amount."""
    return tuple(sorted((_seat_number(p[0], p[1]), int(Decimal(p[2]) * 100) if len(p) > 2 and p[2] else 0)
                        for p in players))


def _facts(hand):
    # insertPlayer truncates names to the column width. Refuse lossy identities
    # before either duplicate comparison or creation of dependent rows.
    if any(len(player[1] or " ") > PLAYER_NAME_MAX_LENGTH for player in hand.players):
        return None
    if any(len(str(action[0])) > PLAYER_NAME_MAX_LENGTH
           for actions in getattr(hand, "actions", {}).values() for action in actions):
        return None
    game = hand.gametype
    seats = [_seat_number(player[0], player[1]) for player in hand.players]
    if any(seat is None for seat in seats) or len(set(seats)) != len(seats):
        return None
    players = tuple(sorted((seat, player[1] or " ") for seat, player in zip(seats, hand.players, strict=True)))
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
        _stacks(hand.players),
        _hand_board(hand),
        players,
    )


def classify_hands(hands, stored_rows, duplicate_hands=None):
    """Return accepted hands and counts of duplicates and conflicting IDs.

    The room and ID form the legacy namespace. Additional facts can disprove
    equivalence but are never used to merge different room/ID keys.
    """
    known: dict[tuple, set[tuple]] = {}
    for row in stored_rows:
        # Older callers may provide facts without a provenance column.
        source = _source_identity(row[18]) if len(row) >= 19 else None
        actions = row[19] if len(row) >= 20 else None
        row = row[:18]
        number, site, seat, start, game_type, base, category, limit, *game_facts, stacks, board, players = row
        facts = (_time(start), *_game_facts(game_type, base, category, limit, *game_facts),
                 stacks, _board(board) if base == "hold" else _board(()), players)
        known.setdefault((number, site, None), set()).add((facts, source, actions))
        known.setdefault((number, site, seat), set()).add((facts, source, actions))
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
        source = _source_identity(getattr(hand, "source_provenance", None))
        actions = _action_identity(hand)
        if key in known:
            # A network or format without a room cannot establish that two
            # matching numeric IDs came from the same source.
            if source is not None and (source[0] is None or source == ("invalid_provenance",)):
                conflicts += 1
                continue
            if all(_same_source(previous_source, source, number) and _compatible(previous, facts)
                   and previous_actions == actions
                   for previous, previous_source, previous_actions in known[key]):
                duplicates += 1
                known[key].add((facts, source, actions))
                if key[2] is not None:
                    known[(number, hand.siteId, None)].add((facts, source, actions))
                if duplicate_hands is not None:
                    duplicate_hands.append(hand)
            else:
                conflicts += 1
            continue
        # Index a newly admitted hand at both grains, just as stored rows are
        # indexed above. Mixed public and ordinary imports can share a batch.
        entry = (facts, source, actions)
        known.setdefault((number, hand.siteId, None), set()).add(entry)
        known.setdefault((number, hand.siteId, hero_seat(hand)), set()).add(entry)
        accepted.append(hand)
    return accepted, duplicates, conflicts
