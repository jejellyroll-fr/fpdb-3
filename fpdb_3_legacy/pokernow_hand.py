"""Build an FPDB hand from a validated PokerNow block.

Source IDs are scoped to the explicitly supplied session key. Only hashes
are used as stored identifiers. Source chips are always play money.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC
from decimal import Decimal

from fpdb_3_legacy.Hand import HoldemOmahaHand
from fpdb_3_legacy.pokernow_csv import PokerNowBlock
from fpdb_3_legacy.pokernow_identity import PlayerIdentities
from fpdb_3_legacy.pokernow_ledger import LedgerError, validate_pokernow_ledger

_SUITS = str.maketrans({"♥": "h", "♦": "d", "♣": "c", "♠": "s"})


def _digest(*parts: str) -> str:
    payload = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _precision(value: Decimal) -> None:
    if value * 100 != (value * 100).to_integral_value():
        raise LedgerError("unsupported_chip_precision")


def _apply_action(hand, action, name):
    street, amount = action.street.upper(), str(action.amount)
    if action.kind in ("small blind", "big blind"):
        hand.addBlind(name, action.kind, amount, actual_post=True)
    elif action.kind == "ante":
        hand.addAnte(name, amount, pooled=False)
    elif action.kind == "fold":
        hand.addFold(street, name)
    elif action.kind == "check":
        hand.addCheck(street, name)
    elif action.kind == "call":
        hand.addCall(street, name, amount)
    elif action.kind == "bet":
        hand.addBet(street, name, amount)
    elif action.kind == "raise":
        hand.addRaiseTo(street, name, str(action.target))
    elif action.kind == "return":
        hand.addUncalled(street, name, amount)
    elif action.kind == "collect":
        hand.addCollectPot(name, amount)
    else:
        raise LedgerError("unsupported_action")


def _game(ledger):
    blinds = {}
    for action in ledger.actions:
        _precision(action.amount)
        if action.target is not None:
            _precision(action.target)
        if action.kind in ("small blind", "big blind"):
            if action.kind in blinds:
                raise LedgerError("multiple_blinds")
            blinds[action.kind] = action.amount
    if len(blinds) != 2 or any(a.kind == "straddle" for a in ledger.actions):
        raise LedgerError("unsupported_blinds")
    if any(seat.seat < 1 or seat.seat > 10 for seat in ledger.seats):
        raise LedgerError("unsupported_seat")
    for seat in ledger.seats:
        _precision(seat.stack)
    stacks = {seat.player: seat.stack for seat in ledger.seats}
    if any(a.amount == stacks[a.player] for a in ledger.actions if a.kind in blinds):
        raise LedgerError("short_or_all_in_blind")
    game = {
        "type": "ring", "base": "hold", "category": "holdem", "limitType": "nl",
        "currency": "play", "sb": str(blinds["small blind"]), "bb": str(blinds["big blind"]),
        # The source supplies occupied seats only. FPDB requires a table size.
        "maxSeats": 10, "homeGame": True,
    }
    return game


def _populate_actions(hand, ledger, names):
    # Record every dealt street, including actionless all-in runouts.
    streets = ["BLINDSANTES", "PREFLOP"]
    streets.extend(street for street, size in (("FLOP", 3), ("TURN", 4), ("RIVER", 5)) if len(ledger.board) >= size)
    for street in streets:
        for action in ledger.actions:
            action_street = "BLINDSANTES" if action.kind in ("small blind", "big blind", "ante") else action.street.upper()
            if action_street == street:
                _apply_action(hand, action, names[action.player])
        hand.pot.markTotal(street)


def build_pokernow_hand(config, block: PokerNowBlock, identities: PlayerIdentities, session_key: str):
    """Build a hand only with an explicit session and an evidenced UTC time."""
    if not session_key or block.started_at is None:
        raise LedgerError("missing_session_or_utc_time")
    ledger = validate_pokernow_ledger(block, identities)
    game = _game(ledger)
    hand = HoldemOmahaHand(config, None, "PokerNow", game, "", builtFrom="DB")
    # Hands.siteHandNo is a signed BIGINT on PostgreSQL and MySQL.
    number = int(_digest("hand", session_key, block.source_id)[:16], 16) & ((1 << 63) - 1)
    hand.handid = number or 1
    hand.tablename = "PokerNow " + _digest("session", session_key)[:16]
    hand.startTime = block.started_at.astimezone(UTC).replace(tzinfo=None)
    names = {seat.player: "PN-" + _digest("player", session_key, seat.source_id)[:24] for seat in ledger.seats}
    for seat in ledger.seats:
        hand.addPlayer(seat.seat, names[seat.player], str(seat.stack))
    if block.dealer:
        candidates = [s.seat for s in ledger.seats if s.player.rsplit(" @ ", 1)[0] == block.dealer]
        if len(candidates) == 1:
            hand.buttonpos = candidates[0]
    for street, cards in (("FLOP", ledger.board[:3]), ("TURN", ledger.board[3:4]), ("RIVER", ledger.board[4:5])):
        if cards:
            hand.setCommunityCards(street, [card.translate(_SUITS) for card in cards])
    hand.layeredAntes = any(action.kind == "ante" for action in ledger.actions)
    _populate_actions(hand, ledger, names)
    for player, shown_cards in ledger.shown.items():
        if shown_cards:
            hand.addShownCards(list(shown_cards), names[player])
        else:
            hand.shown.add(names[player])
    hand.totalPot()
    hand.calculate_net_collected()
    if any(hand.net_collected.get(names[p], Decimal(0)) != amount for p, amount in ledger.net.items()):
        raise LedgerError("fpdb_accounting_mismatch")
    return hand
