"""Validate the chip accounting of a PokerNow No Limit Hold'em block.

Values are in source chips. No currency or missing action is inferred.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from fpdb_3_legacy.pokernow_csv import PokerNowBlock
from fpdb_3_legacy.pokernow_identity import PlayerIdentities

_NUMBER = r"\d+(?:\.\d+)?"
_SEAT = re.compile(rf'#(\d+)\s+"([^"]+)"\s*\(({_NUMBER})\)')
_ACTION = re.compile(
    rf'"([^"]+)" (folds|checks|calls ({_NUMBER})|bets ({_NUMBER})|raises to ({_NUMBER})|'
    rf'posts a (small blind|big blind|straddle) of ({_NUMBER})|posts an ante of ({_NUMBER}))'
    r'( and go all in)?'
)
_AWARD = re.compile(rf'"([^"]+)" collected ({_NUMBER}) from pot(?: with .+| on the second run)?')
_RETURN = re.compile(rf'Uncalled bet of ({_NUMBER}) returned to "([^"]+)"')
_SHOW = re.compile(r'"([^"]+)" shows a (.+)')
_CARD = re.compile(r"(10|[2-9TJQKA])([♥♦♣♠])")
_SHOWN_CARD = r"(?:10|[2-9TJQKA])(?:[♥♦♣♠]|[hdcs])"
_SHOWN_PAIR = re.compile(rf"({_SHOWN_CARD})[, ]+({_SHOWN_CARD})")
_SUITS = str.maketrans({"♥": "h", "♦": "d", "♣": "c", "♠": "s"})


class LedgerError(ValueError):
    """A safe diagnostic without player names or original log text."""


@dataclass(frozen=True)
class LedgerSeat:
    seat: int
    player: str = field(repr=False)
    stack: Decimal
    source_id: str = field(repr=False)


@dataclass(frozen=True)
class LedgerAction:
    player: str = field(repr=False)
    street: str
    kind: str
    amount: Decimal
    target: Decimal | None = None


@dataclass(frozen=True)
class HandLedger:
    seats: tuple[LedgerSeat, ...]
    actions: tuple[LedgerAction, ...]
    board: tuple[str, ...]
    net: dict[str, Decimal] = field(repr=False)
    shown: dict[str, tuple[str, ...] | None] = field(repr=False)


def _seats(entry: str, identities: PlayerIdentities) -> tuple[LedgerSeat, ...]:
    text = entry.removeprefix("Player stacks:").strip()
    seats = []
    for part in text.split(" | "):
        match = _SEAT.fullmatch(part.strip())
        if not match or " @ " not in match[2] or not match[2].rsplit(" @ ", 1)[1]:
            raise LedgerError("invalid_seat_identity")
        try:
            identifier = identities.resolve(match[2])
        except ValueError as exc:
            raise LedgerError("invalid_seat_identity") from exc
        seats.append(LedgerSeat(int(match[1]), match[2], Decimal(match[3]), identifier))
    if len(seats) < 2 or len({s.seat for s in seats}) != len(seats) or len({s.source_id for s in seats}) != len(seats):
        raise LedgerError("duplicate_or_missing_seat")
    return tuple(seats)


def _board(entry: str, previous: tuple[str, ...]) -> tuple[str, ...]:
    street, _, cards = entry.partition(":")
    expected = {"Flop": 3, "Turn": 4, "River": 5}.get(street)
    found = tuple(("T" if rank == "10" else rank) + suit for rank, suit in _CARD.findall(cards))
    if _CARD.sub("", cards).strip(" ,[]") or expected != len(found) or len(set(found)) != len(found) or found[:len(previous)] != previous:
        raise LedgerError("invalid_board")
    if len(previous) != (0 if expected == 3 else expected - 1):
        raise LedgerError("invalid_street_order")
    return found


def _shown_cards(text):
    text = text.removesuffix(".").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    match = _SHOWN_PAIR.fullmatch(text)
    if not match:
        # A description or five-card combination cannot establish hole cards.
        return None
    return tuple(("T" + card[2:] if card.startswith("10") else card).translate(_SUITS) for card in match.groups())


class _Accounting:
    def __init__(self, seats, identities):
        self.identities = identities
        self.players = {seat.source_id: seat.player for seat in seats}
        self.stacks = {seat.player: seat.stack for seat in seats}
        self.paid = dict.fromkeys(self.stacks, Decimal(0))
        self.live = dict.fromkeys(self.stacks, Decimal(0))
        self.won = dict.fromkeys(self.stacks, Decimal(0))
        self.folded: set[str] = set()
        self.all_in: set[str] = set()
        self.actions: list[LedgerAction] = []
        self.street = "preflop"
        self.board: tuple[str, ...] = ()
        self.shown: dict[str, tuple[str, ...] | None] = {}
        self.blinds: set[str] = set()
        self.betting_started = False
        self.awarding = False

    def player(self, token):
        try:
            return self.players[self.identities.resolve(token)]
        except (KeyError, ValueError) as exc:
            raise LedgerError("unknown_or_changed_identity") from exc

    def pay(self, player, amount):
        if amount < 0 or self.paid[player] + amount > self.stacks[player]:
            raise LedgerError("invalid_commitment")
        self.paid[player] += amount
        if self.paid[player] == self.stacks[player]:
            self.all_in.add(player)

    def act(self, match):
        player, action = self.player(match[1]), match[2]
        if self.awarding or player in self.folded or player in self.all_in:
            raise LedgerError("inactive_player_action")
        if not action.startswith("posts"):
            self.betting_started = True
        if action == "folds":
            self.folded.add(player)
            kind, amount = "fold", Decimal(0)
        elif action == "checks":
            if self.live[player] < max(self.live.values()):
                raise LedgerError("invalid_check")
            kind, amount = "check", Decimal(0)
        elif action.startswith("posts"):
            kind, amount = self.post(match, player)
        else:
            kind, amount = self.wager(match, player)
        if match[9] and player not in self.all_in:
            raise LedgerError("invalid_all_in")
        target = self.live[player] if kind in ("call", "bet", "raise") else None
        self.actions.append(LedgerAction(player, self.street, kind, amount, target))

    def post(self, match, player):
        kind = match[6] or "ante"
        amount = Decimal(match[7] or match[8])
        if self.street != "preflop" or self.betting_started or amount <= 0:
            raise LedgerError("invalid_forced_post")
        self.pay(player, amount)
        if kind != "ante":
            self.live[player] += amount
        self.blinds.add(kind)
        return kind, amount

    def wager(self, match, player):
        kind = "call" if match[3] else "bet" if match[4] else "raise"
        target = Decimal(match[3] or match[4] or match[5])
        amount = target - self.live[player]
        if amount <= 0:
            raise LedgerError("invalid_bet_target")
        highest = max(self.live.values())
        if kind == "call" and target > highest or kind == "raise" and target <= highest:
            raise LedgerError("invalid_bet_target")
        if kind == "bet" and highest != 0:
            raise LedgerError("invalid_bet_target")
        self.pay(player, amount)
        if kind == "call" and target < highest and player not in self.all_in:
            raise LedgerError("incomplete_call")
        self.live[player] = target
        return kind, amount

    def check_street_commitments(self):
        highest = max(self.live.values())
        active = set(self.stacks) - self.folded
        if len(active) > 1 and any(self.live[p] < highest for p in active - self.all_in):
            raise LedgerError("unresolved_street")
        if highest and sum(value == highest for value in self.live.values()) < 2:
            raise LedgerError("unreturned_excess")

    def advance(self, entry):
        if self.awarding:
            raise LedgerError("late_board")
        board = _board(entry, self.board)
        self.check_street_commitments()
        self.board = board
        self.street = {3: "flop", 4: "turn", 5: "river"}[len(self.board)]
        self.live = dict.fromkeys(self.stacks, Decimal(0))
        self.betting_started = True

    def returned(self, match):
        amount, player = Decimal(match[1]), match[2]
        player = self.player(player)
        if self.awarding or amount <= 0 or amount > self.live[player]:
            raise LedgerError("invalid_return")
        matched = max((value for other, value in self.live.items() if other != player), default=Decimal(0))
        if amount > self.live[player] - matched:
            raise LedgerError("invalid_return")
        self.live[player] -= amount
        self.paid[player] -= amount
        self.all_in.discard(player)
        self.actions.append(LedgerAction(player, self.street, "return", amount))

    def award(self, match):
        player, amount = match[1], Decimal(match[2])
        player = self.player(player)
        if player in self.folded:
            raise LedgerError("folded_player_award")
        self.awarding = True
        self.won[player] += amount
        self.actions.append(LedgerAction(player, self.street, "collect", amount))

    def show(self, match):
        player = self.player(match[1])
        if player in self.folded or player in self.shown:
            raise LedgerError("invalid_show")
        self.shown[player] = _shown_cards(match[2])

    def check_shown_cards(self):
        cards = [card.translate(_SUITS) for card in self.board]
        cards.extend(card for pair in self.shown.values() if pair for card in pair)
        if len(set(cards)) != len(cards):
            raise LedgerError("duplicate_cards")

    def check_award_eligibility(self):
        # Each contribution level forms a pot available only to players who
        # reached that level. Allocate restricted pots before the main pot.
        remaining = self.won.copy()
        levels = sorted({value for value in self.paid.values() if value > 0}, reverse=True)
        for index, level in enumerate(levels):
            lower = levels[index + 1] if index + 1 < len(levels) else Decimal(0)
            contributors = [p for p, paid in self.paid.items() if paid >= level]
            if len(contributors) < 2:
                raise LedgerError("unreturned_excess")
            pot = (level - lower) * len(contributors)
            eligible = sorted((p for p in contributors if p not in self.folded), key=lambda player: self.paid[player])
            for player in eligible:
                share = min(pot, remaining[player])
                remaining[player] -= share
                pot -= share
            if pot:
                raise LedgerError("ineligible_award")
        if any(remaining.values()):
            raise LedgerError("ineligible_award")

    def finish(self, seats):
        if not {"small blind", "big blind"} <= self.blinds or sum(self.paid.values()) != sum(self.won.values()):
            raise LedgerError("unbalanced_or_missing_blinds")
        if len(self.stacks) - len(self.folded) > 1 and len(self.board) != 5:
            raise LedgerError("incomplete_showdown")
        self.check_award_eligibility()
        self.check_shown_cards()
        self.check_street_commitments()
        net = {player: self.won[player] - self.paid[player] for player in self.stacks}
        return HandLedger(seats, tuple(self.actions), self.board, net, self.shown)


def validate_pokernow_ledger(block: PokerNowBlock, identities: PlayerIdentities | None = None) -> HandLedger:
    """Reject ambiguous identities, unsupported events and unbalanced pots."""
    if block.uncertain_actions:
        raise LedgerError("unrecognized_action")
    snapshots = [event.entry for event in block.events if event.entry.startswith("Player stacks:")]
    if len(snapshots) != 1:
        raise LedgerError("invalid_stack_snapshot")
    identities = identities or PlayerIdentities()
    seats = _seats(snapshots[0], identities)
    accounting = _Accounting(seats, identities)
    for event in block.events:
        entry = event.entry
        if entry.startswith(("Player stacks:", "Your hand is ")):
            continue
        if match := _ACTION.fullmatch(entry):
            accounting.act(match)
        elif match := _AWARD.fullmatch(entry):
            accounting.award(match)
        elif match := _RETURN.fullmatch(entry):
            accounting.returned(match)
        elif entry.startswith(("Flop:", "Turn:", "River:")):
            accounting.advance(entry)
        elif match := _SHOW.fullmatch(entry):
            accounting.show(match)
        else:
            raise LedgerError("unrecognized_action")
    return accounting.finish(seats)
