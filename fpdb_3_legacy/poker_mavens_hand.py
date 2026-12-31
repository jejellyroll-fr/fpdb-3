"""Translate validated Poker Mavens tournament Hold’em into a hand model.

The caller supplies the initialized hand, its site identity and server timezone.
Database identity binding is handled by the import layer.
"""

import datetime
import re
from zoneinfo import ZoneInfo

from fpdb_3_legacy.poker_mavens_text import _movement, read_mavens_header, read_mavens_settlement

_BOARD = re.compile(r"^\*\* (Flop|Turn|River) \*\* \[([2-9TJQKA][cdhs](?: [2-9TJQKA][cdhs])*)\]$")
_DEALT = re.compile(r"^Dealt to (.+?) \[([2-9TJQKA][cdhs] [2-9TJQKA][cdhs])\]$")
_SHOW = re.compile(r"^(?:shows|folds and shows) \[([2-9TJQKA][cdhs] [2-9TJQKA][cdhs])\](?: .*)?$")
_SUMMARY_CARDS = re.compile(r"^Seat (\d+): (.+?) \([+-]?\d+(?:\.\d+)?\) \[([2-9TJQKA][cdhs] [2-9TJQKA][cdhs])\]", re.M)
_BUTTON = re.compile(r"^(.+?) has the dealer button$")
_STREETS = {"Flop": "FLOP", "Turn": "TURN", "River": "RIVER"}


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


def _checked_source(text):
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    header = read_mavens_header(text)
    settlement = read_mavens_settlement(text, header)
    if re.search(r"^\*\* (?:Run It Twice|Board 2|Bomb Pot|(?:Flop|Turn|River) 2) \*\*", text, re.M):
        raise ValueError("Unsupported Poker Mavens board structure")
    return text, header, settlement


def populate_mavens_holdem(hand, text, *, server_timezone):
    """Populate an initialized hand after validating the complete chip ledger.

    Unknown cards stay unknown. The source identifiers remain strings for the
    caller to bind to its database identities.
    """
    text, header, settlement = _checked_source(text)
    start_time = _utc_time(header.timestamp, server_timezone)
    hand.handid = header.hand_number
    hand.tourNo = header.tournament
    hand.tablename = header.table
    hand.startTime = start_time
    for seat, name, stack in header.seats:
        hand.addPlayer(seat, name, str(stack))
    street = "PREFLOP"
    names = {name for _, name, _ in header.seats}
    for line in text.split("** Summary **", 1)[0].splitlines():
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
                hand.addShownCards(shown[1].split(), player)
            else:
                _hand_action(hand, street, player, action)
    for player, amount in settlement.awards.items():
        if amount:
            hand.addCollectPot(player, str(amount))
    _summary_cards(hand, text.split("** Summary **", 1)[1], header)
    return header, settlement


def _summary_cards(hand, summary, header):
    seats = {seat: name for seat, name, _ in header.seats}
    known = hand.holecards.get("PREFLOP", {})
    for match in _SUMMARY_CARDS.finditer(summary):
        if seats.get(int(match[1])) != match[2]:
            raise ValueError("Conflicting Poker Mavens seat cards")
        if match[2] not in known:
            hand.addHoleCards("PREFLOP", match[2], closed=match[3].split())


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
                hand.addBlind(player, match[1], match[2])
        elif kind == "paid":
            if match[1] == "calls":
                hand.addCall(street, player, match[2])
            elif match[1] == "bets":
                hand.addBet(street, player, match[2])
            else:
                hand.addRaiseTo(street, player, match[2])
        elif kind == "refund":
            hand.addUncalled(street, player, match[1])
