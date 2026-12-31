"""Poker Mavens text signatures and boundaries for offline import review.

The host and the complete printed hand number form the source identity.
This reader deliberately does not assign a legacy numeric site hand number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

_START = re.compile(r"^Hand #(?P<serial>\d+)-(?P<count>\d+) - (?P<date>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s*$", re.M)
_GAME = re.compile(r"^Game: (?P<limit>NL|PL|FL) (?P<game>.+?) \((?P<buyin>\d+(?:\.\d+)?)\+(?P<fee>\d+(?:\.\d+)?)\) - Blinds (?P<sb>\d+(?:\.\d+)?)/(?P<bb>\d+(?:\.\d+)?)(?: Ante (?P<ante>\d+(?:\.\d+)?))?\s*$", re.M)
_SITE = re.compile(r"^Site: (?P<host>[^\r\n]+)\s*$", re.M)
_TABLE = re.compile(r"^Table: (?P<table>[^\r\n]+)\s*$", re.M)
_SEAT = re.compile(r"^Seat (?P<seat>\d+): (?P<name>.+?) \((?P<stack>\d+(?:\.\d+)?)\)\s*$", re.M)
_VERSION = re.compile(r"^Version: (?P<version>PM\d+\.\d+)\s*$", re.M)
_TYPE = re.compile(r"^Type: Tournament \(#(?P<id>\d+)\)\s*$", re.M)


@dataclass(frozen=True)
class MavensHeader:  # pylint: disable=too-many-instance-attributes
    """Source metadata. Buy-in and fee are separate from table chips."""

    hand_number: str = field(repr=False)
    host: str = field(repr=False)
    table: str = field(repr=False)
    timestamp: str
    version: str | None
    tournament: str | None = field(repr=False)
    game: str
    limit: str
    small_blind: Decimal
    big_blind: Decimal
    ante: Decimal
    buyin: Decimal
    fee: Decimal
    seats: tuple[tuple[int, str, Decimal], ...] = field(repr=False)

    @property
    def supported(self) -> bool:
        version_supported = self.version is None or bool(re.fullmatch(r"PM8\.\d{2}", self.version))
        return (self.game == "Hold'em" and self.limit == "NL" and self.buyin > 0
                and self.tournament is not None and version_supported)

    @property
    def identity(self) -> tuple[str, str]:
        return self.host, self.hand_number


def split_mavens_hands(text: str) -> list[str]:
    """Keep each hand independent, including a truncated final or middle hand."""
    text = text.removeprefix("\ufeff")
    starts = list(_START.finditer(text))
    return [text[m.start():starts[i + 1].start() if i + 1 < len(starts) else len(text)]
            for i, m in enumerate(starts)]


def read_mavens_header(text: str) -> MavensHeader:
    """Require the compound signature before interpreting a tournament header."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    matches = [list(pattern.finditer(text)) for pattern in (_START, _GAME, _SITE, _TABLE)]
    if any(len(found) != 1 for found in matches):
        raise ValueError("Incomplete or ambiguous Poker Mavens signature")
    start, game, site, table = (found[0] for found in matches)
    if not start.start() < game.start() < site.start() < table.start():
        raise ValueError("Invalid Poker Mavens header order")
    seats = tuple((int(m["seat"]), m["name"], Decimal(m["stack"])) for m in _SEAT.finditer(text))
    if len(seats) < 2 or len({s[0] for s in seats}) != len(seats) or len({s[1] for s in seats}) != len(seats):
        raise ValueError("Incomplete or ambiguous Poker Mavens seats")
    versions = list(_VERSION.finditer(text))
    tournaments = list(_TYPE.finditer(text))
    if (len(versions) > 1 or len(tournaments) > 1
            or len(versions) != len(re.findall(r"^Version:", text, re.M))
            or len(tournaments) != len(re.findall(r"^Type:", text, re.M))):
        raise ValueError("Ambiguous Poker Mavens version or tournament")
    version = versions[0] if versions else None
    tournament = tournaments[0] if tournaments else None
    return MavensHeader(
        f'{start["serial"]}-{start["count"]}', site["host"], table["table"], start["date"],
        version["version"] if version else None, tournament["id"] if tournament else None,
        game["game"], game["limit"], Decimal(game["sb"]), Decimal(game["bb"]),
        Decimal(game["ante"] or "0"), Decimal(game["buyin"]), Decimal(game["fee"]), seats,
    )


@dataclass(frozen=True)
class MavensSettlement:
    """Observed chip movements, excluding tournament entry fees and prizes."""

    committed: dict[str, Decimal] = field(repr=False)
    returned: dict[str, Decimal] = field(repr=False)
    awards: dict[str, Decimal] = field(repr=False)
    net: dict[str, Decimal] = field(repr=False)
    rake: Decimal


def _movement(action):
    number = r"(\d+(?:\.\d+)?)"
    patterns = (
        ("forced", r"posts (ante|small blind|big blind|small & big blind|straddle|button blind) " + number),
        ("paid", r"(calls|bets|raises to) " + number + r"(?: \(All-in\))?"),
        ("refund", r"refunded " + number),
        ("award", r"(?:wins|splits) (?:Pot|Main Pot|Side Pot(?: \d+)?) \(" + number + r"\)(?: with .+)?"),
    )
    for kind, pattern in patterns:
        match = re.fullmatch(pattern, action)
        if match:
            return kind, match
    if re.match(r"^(?:posts|calls|bets|raises|refunded|wins|splits)\b", action):
        raise ValueError("Unrecognized Poker Mavens chip movement")
    return None, None


def _apply_movement(action, player, balances):
    committed, street, returned, awards = balances
    kind, movement = _movement(action)
    if kind == "forced":
        amount = Decimal(movement[2])
        committed[player] += amount
        if movement[1] != "ante":
            street[player] += amount
    elif kind == "paid":
        amount = Decimal(movement[2])
        if movement[1] == "raises to":
            amount -= street[player]
        if amount < 0:
            raise ValueError("Invalid Poker Mavens wager")
        committed[player] += amount
        street[player] += amount
    elif kind == "refund":
        amount = Decimal(movement[1])
        if amount > street[player] or amount > committed[player]:
            raise ValueError("Invalid Poker Mavens return")
        street[player] -= amount
        committed[player] -= amount
        returned[player] += amount
    elif kind == "award":
        awards[player] += Decimal(movement[1])


def _read_movements(body, header):
    names = {name: stack for _, name, stack in header.seats}
    committed = dict.fromkeys(names, Decimal(0))
    street = dict.fromkeys(names, Decimal(0))
    returned = dict.fromkeys(names, Decimal(0))
    awards = dict.fromkeys(names, Decimal(0))
    for line in body.splitlines():
        if re.match(r"^\*\* (?:Flop|Turn|River) \*\*", line):
            street = dict.fromkeys(names, Decimal(0))
            continue
        # Match complete seat names, including names containing spaces.
        player = next((name for name in sorted(names, key=len, reverse=True) if line.startswith(name + " ")), None)
        if player is None:
            if re.match(r"^.+? (?:posts|calls|bets|raises|refunded|wins|splits)\b", line):
                raise ValueError("Unknown Poker Mavens player in chip movement")
            continue
        action = line[len(player) + 1:]
        _apply_movement(action, player, (committed, street, returned, awards))
        if committed[player] > names[player]:
            raise ValueError("Poker Mavens contribution exceeds stack")
    return committed, returned, awards


def read_mavens_settlement(text: str, header: MavensHeader) -> MavensSettlement:
    """Check explicit chip movements against the summary without evaluating cards."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    if not header.supported:
        raise ValueError("Unsupported Poker Mavens game")
    if text.count("** Summary **") != 1:
        raise ValueError("Missing or repeated Poker Mavens summary")
    body, summary = text.split("** Summary **")
    committed, returned, awards = _read_movements(body, header)
    names = {name: stack for _, name, stack in header.seats}
    totals = re.findall(r"^Board: .*? Total: (\d+(?:\.\d+)?), Rake: (\d+(?:\.\d+)?), End:", summary, re.M)
    if len(totals) != 1:
        raise ValueError("Invalid Poker Mavens summary totals")
    total, rake = map(Decimal, totals[0])
    if sum(committed.values()) != total or sum(awards.values()) + rake != total:
        raise ValueError("Poker Mavens pot does not reconcile")
    net = {name: awards[name] - committed[name] for name in names}
    seen = set()
    seats = {seat: name for seat, name, _stack in header.seats}
    matches = list(re.finditer(r"^Seat (\d+): (.+?) \(([+-]?\d+(?:\.\d+)?)\)", summary, re.M))
    if len(matches) != len(re.findall(r"^Seat ", summary, re.M)):
        raise ValueError("Invalid Poker Mavens seat settlement")
    for match in matches:
        seat, name, delta = match.groups()
        if seats.get(int(seat)) != name or name not in net or name in seen or net[name] != Decimal(delta):
            raise ValueError("Poker Mavens seat settlement does not reconcile")
        seen.add(name)
    if seen != set(names):
        raise ValueError("Incomplete Poker Mavens seat settlement")
    return MavensSettlement(committed, returned, awards, net, rake)
