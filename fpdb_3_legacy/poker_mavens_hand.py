"""Translate validated Poker Mavens tournament Hold’em into a hand model.

The caller supplies the initialized hand, its site identity and server timezone.
Database identity binding is handled by the import layer.
"""

import datetime
import re
from zoneinfo import ZoneInfo

from fpdb_3_legacy.poker_mavens_text import (
    UnsupportedMavensGame,
    _movement,
    read_mavens_header,
    read_mavens_settlement,
    split_mavens_summary,
)

_BOARD = re.compile(r"^\*\* (Flop|Turn|River) \*\* \[([2-9TJQKA][cdhs](?: [2-9TJQKA][cdhs])*)\]$")
# The client copy names only its viewer, optionally with ``sorted`` display order.
_DEALT = re.compile(r"^Dealt to (.+?) \[([2-9TJQKA][cdhs] [2-9TJQKA][cdhs])\](?: sorted)?$")
_CARD = r"(?:[2-9TJQKA][cdhs]|\?\?)"
_SHOW = re.compile(rf"^(shows|folds and shows) \[({_CARD}(?: {_CARD})?)\](?: .*)?$")
_SUMMARY_CARDS = re.compile(rf"^Seat (\d+): (.+?) \([+-]?\d+(?:\.\d+)?\) \[({_CARD}(?: {_CARD})?)\] (Showdown with .+)$", re.M)
_BUTTON = re.compile(r"^(.+?) has the dealer button$")
_STREETS = {"Flop": "FLOP", "Turn": "TURN", "River": "RIVER"}
_FOREIGN_STREETS = r"^\*\* (?:(?:3rd|[4-6]th) Street|(?:First |Second |Third )?Draw|Discards) \*\*"


def _utc_time(timestamp, server_timezone):
    local = datetime.datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S")
    zone = ZoneInfo(server_timezone)
    candidates = set()
    for fold in (0, 1):
        utc = local.replace(tzinfo=zone, fold=fold).astimezone(datetime.UTC)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(utc)
    if len(candidates) != 1:
        raise ValueError("Ambiguous or nonexistent Poker Mavens server time")
    return candidates.pop().replace(tzinfo=None)


def _checked_source(text, tournament):
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    header = read_mavens_header(text, tournament=tournament)
    if header.unsupported_reason:
        raise UnsupportedMavensGame(header.unsupported_reason)
    if header.tournament is None:
        raise ValueError("Poker Mavens tournament run identity is required")
    if re.search(r"^\*\* (?:Run It Twice|Board 2|Bomb Pot|(?:Flop|Turn|River) 2) \*\*", text, re.M):
        raise ValueError("Unsupported Poker Mavens board structure")
    if re.search(_FOREIGN_STREETS, text, re.M):
        raise ValueError("Poker Mavens Stud or Draw street in a Hold'em hand")
    if len(re.findall(r"^Dealt to ", text, re.M)) > 1:
        raise ValueError("Poker Mavens client copy names more than one viewer")
    _board_sequence(split_mavens_summary(text)[0])
    settlement = read_mavens_settlement(text, header)
    return text, header, settlement


def _board_sequence(body):
    streets = []
    cards: set[str] = set()
    for line in body.splitlines():
        if not re.match(r"^\*\* (?:Flop|Turn|River)\b", line):
            continue
        match = _BOARD.fullmatch(line)
        if not match or len(match[2].split()) != (3 if match[1] == "Flop" else 1):
            raise ValueError("Invalid Poker Mavens board structure")
        street_cards = match[2].split()
        if len(set(street_cards)) != len(street_cards) or cards.intersection(street_cards):
            raise ValueError("Duplicate Poker Mavens board card")
        cards.update(street_cards)
        streets.append(match[1])
    if streets != ["Flop", "Turn", "River"][:len(streets)]:
        raise ValueError("Invalid Poker Mavens board sequence")


def _observed_cards(cards):
    known = [card if card != "??" else "0x" for card in cards.split()]
    return (known + ["0x", "0x"])[:2]


def populate_mavens_holdem(hand, text, *, server_timezone, tournament=None):
    """Populate an initialized hand after validating the complete chip ledger.

    Unknown cards stay unknown. The source identifiers remain strings for the
    caller to bind to its database identities.
    """
    text, header, settlement = _checked_source(text, tournament)
    start_time = _utc_time(header.timestamp, server_timezone)
    hand.handid = header.hand_number
    hand.tourNo = header.tournament
    hand.tablename = header.table
    hand.startTime = start_time
    for seat, name, stack in header.seats:
        if seat not in header.inactive_seats:
            hand.addPlayer(seat, name, str(stack))
    names = {name for seat, name, _ in header.seats if seat not in header.inactive_seats}
    body, summary = split_mavens_summary(text)
    _populate_actions(hand, body, names, header)
    for player, amount in settlement.awards.items():
        if amount:
            hand.addCollectPot(player, str(amount))
    _summary_cards(hand, summary, header)
    return header, settlement


def _populate_actions(hand, body, names, header):
    street = "PREFLOP"
    for line in body.splitlines():
        board = _BOARD.fullmatch(line)
        if board:
            street = _STREETS[board[1]]
            hand.setCommunityCards(street, board[2].split())
            continue
        button = _BUTTON.fullmatch(line)
        if button and button[1] in names:
            hand.buttonpos = next(seat for seat, name, _ in header.seats if name == button[1])
            continue
        dealt = _DEALT.fullmatch(line)
        if dealt and dealt[1] in names:
            hand.hero = dealt[1]
            hand.addHoleCards("PREFLOP", dealt[1], closed=dealt[2].split(), dealt=True)
            continue
        player = next((name for name in sorted(names, key=len, reverse=True) if line.startswith(name + " ")), None)
        if player:
            action = line[len(player) + 1:]
            shown = _SHOW.fullmatch(action)
            if shown:
                if shown[1] == "folds and shows":
                    hand.addFold(street, player)
                hand.addShownCards(_observed_cards(shown[2]), player)
            else:
                _hand_action(hand, street, player, action)


def _summary_cards(hand, summary, header):
    seats = {seat: name for seat, name, _ in header.seats}
    known = hand.holecards.get("PREFLOP", {})
    for match in _SUMMARY_CARDS.finditer(summary):
        if seats.get(int(match[1])) != match[2]:
            raise ValueError("Conflicting Poker Mavens seat cards")
        if match[2] not in known:
            hand.addShownCards(_observed_cards(match[3]), match[2])


def _hand_action(hand, street, player, action):
    if action == "folds":
        hand.addFold(street, player)
    elif action == "checks":
        hand.addCheck(street, player)
    else:
        kind, match = _movement(action)
        if kind == "forced":
            if match[1] == "ante":
                hand.addAnte(player, match[2])
            else:
                blind = "both" if match[1] == "small & big blind" else match[1]
                hand.addBlind(player, blind, match[2], actual_post=True)
        elif kind == "paid":
            if match[1] == "calls":
                hand.addCall(street, player, match[2])
            elif match[1] == "bets":
                hand.addBet(street, player, match[2])
            else:
                hand.addRaiseTo(street, player, match[2])
        elif kind == "refund":
            hand.addUncalled(street, player, match[1])
