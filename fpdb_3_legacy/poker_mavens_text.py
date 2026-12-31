"""Poker Mavens text signatures and boundaries for offline import review.

The host and the complete printed hand number form the source identity.
This reader deliberately does not assign a legacy numeric site hand number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

_START = re.compile(r"^Hand #(?P<serial>\d+)-(?P<count>\d+) - (?P<date>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s*$", re.M)
_GAME = re.compile(r"^Game: (?P<limit>NL|PL|CL|FL|Limit) (?P<game>.+?) \((?:[$€£])?(?P<buyin>\d+(?:\.\d+)?)(?: chips)?\+(?:[$€£])?(?P<fee>\d+(?:\.\d+)?)(?: chips)?\) - (?P<structure>Blinds|Stakes) (?P<sb>\d+(?:\.\d+)?)/(?P<bb>\d+(?:\.\d+)?)(?: Ante (?P<ante>\d+(?:\.\d+)?))?\s*$", re.M)
_SITE = re.compile(r"^Site: (?P<host>[^\r\n]+)\s*$", re.M)
_TABLE = re.compile(r"^Table: (?P<table>[^\r\n]+)\s*$", re.M)
_SEAT = re.compile(r"^Seat (?P<seat>\d+): (?P<name>.+?) \((?P<stack>\d+(?:\.\d+)?)\)(?: - (?P<status>sitting out|waiting for big blind))?[ \t]*$", re.M)
_VERSION = re.compile(r"^Version: (?P<version>PM\d+\.\d+)\s*$", re.M)
_TYPE = re.compile(r"^Type: Tournament \(#(?P<id>\d+)\)\s*$", re.M)
_STARTING_TOURNAMENT = re.compile(r'(?:Starting tournament (?P<legacy>[0-9]+)|System: "Starting tournament (?P<modern>[0-9]+)")')


class UnsupportedMavensGame(ValueError):
    """A complete Poker Mavens hand outside the supported game or version."""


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
    inactive_seats: frozenset[int] = field(default_factory=frozenset, repr=False)
    structure: str = "Blinds"

    @property
    def unsupported_reason(self) -> str | None:
        """Name why a complete hand is outside tournament NL Hold'em.

        Fixed-limit Stud, Razz and Draw games print ``Stakes`` instead of
        ``Blinds`` and are reported here rather than as broken signatures.
        """
        if self.version is not None and not re.fullmatch(r"PM8\.\d{2}", self.version):
            return "Unsupported Poker Mavens version"
        if self.game != "Hold'em" or self.limit != "NL" or self.structure != "Blinds":
            return "Unsupported Poker Mavens game"
        if self.buyin <= 0:
            return "Unsupported Poker Mavens freeroll"
        return None

    @property
    def supported(self) -> bool:
        return (self.unsupported_reason is None
                and (self.version is None or self.tournament is not None)
                and len(self.seats) - len(self.inactive_seats) >= 2)

    @property
    def identity(self) -> tuple[str, str, str | None]:
        return self.host, self.hand_number, self.tournament


def split_mavens_hands(text: str) -> list[str]:
    """Keep each hand independent, including a truncated final or middle hand."""
    text = text.removeprefix("\ufeff")
    starts = list(_START.finditer(text))
    return [text[m.start():starts[i + 1].start() if i + 1 < len(starts) else len(text)]
            for i, m in enumerate(starts)]


@dataclass(frozen=True)
class MavensTextRecord:
    """A hand block and its optional file-level tournament run number."""

    text: str = field(repr=False)
    tournament: str | None = field(repr=False)


def read_mavens_file(text: str) -> list[MavensTextRecord]:
    """Carry the server's tournament run number into each independent hand.

    PM7 prints the run number between hands. A truncated hand remains a
    separate record for the caller to reject without losing its neighbours.
    """
    records = []
    current: list[str] = []
    tournament = None
    for line in text.removeprefix("\ufeff").replace("\r\n", "\n").splitlines(keepends=True):
        value = line.rstrip("\n")
        starting = _STARTING_TOURNAMENT.fullmatch(value)
        if starting or _START.fullmatch(value):
            if current:
                records.append(MavensTextRecord("".join(current), tournament))
                current = []
            if starting:
                tournament = starting["legacy"] or starting["modern"]
            else:
                current.append(line)
        elif value.startswith(("Starting tournament", 'System: "Starting tournament')):
            raise ValueError("Invalid Poker Mavens tournament run number")
        elif current:
            current.append(line)
    if current:
        records.append(MavensTextRecord("".join(current), tournament))
    return records


def split_mavens_summary(text: str) -> tuple[str, str]:
    """Split at the standalone summary line, allowing the marker in names."""
    markers = list(re.finditer(r"^\*\* Summary \*\*[ \t]*$", text, re.M))
    if len(markers) != 1:
        raise ValueError("Missing or repeated Poker Mavens summary")
    return text[:markers[0].start()], text[markers[0].end():]


def read_mavens_header(text: str, *, tournament: str | None = None) -> MavensHeader:
    """Require the compound signature before interpreting a tournament header."""
    if tournament is not None and (not isinstance(tournament, str) or not re.fullmatch(r"[0-9]+", tournament)):
        raise ValueError("Invalid Poker Mavens tournament run number")
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    matches = [list(pattern.finditer(text)) for pattern in (_START, _GAME, _SITE, _TABLE)]
    if any(len(found) != 1 for found in matches):
        raise ValueError("Incomplete or ambiguous Poker Mavens signature")
    start, game, site, table = (found[0] for found in matches)
    if not start.start() < game.start() < site.start() < table.start():
        raise ValueError("Invalid Poker Mavens header order")
    header_text = re.split(r"^\*\* Summary \*\*[ \t]*$", text, maxsplit=1, flags=re.M)[0]
    seat_matches = list(_SEAT.finditer(header_text))
    seats = tuple((int(m["seat"]), m["name"], Decimal(m["stack"])) for m in seat_matches)
    if len(seats) < 2 or len({s[0] for s in seats}) != len(seats) or len({s[1] for s in seats}) != len(seats):
        raise ValueError("Incomplete or ambiguous Poker Mavens seats")
    versions = list(_VERSION.finditer(text))
    tournaments = list(_TYPE.finditer(text))
    if (len(versions) > 1 or len(tournaments) > 1
            or len(versions) != len(re.findall(r"^Version:", text, re.M))
            or len(tournaments) != len(re.findall(r"^Type:", text, re.M))):
        raise ValueError("Ambiguous Poker Mavens version or tournament")
    version = versions[0] if versions else None
    declared = tournaments[0]["id"] if tournaments else None
    if declared is not None and not re.fullmatch(r"[0-9]+", declared):
        raise ValueError("Invalid Poker Mavens tournament run number")
    if declared is not None and tournament is not None and declared != tournament:
        raise ValueError("Conflicting Poker Mavens tournament")
    return MavensHeader(
        f'{start["serial"]}-{start["count"]}', site["host"], table["table"], start["date"],
        version["version"] if version else None, declared if version else declared or tournament,
        game["game"], game["limit"], Decimal(game["sb"]), Decimal(game["bb"]),
        Decimal(game["ante"] or "0"), Decimal(game["buyin"]), Decimal(game["fee"]), seats,
        frozenset(int(m["seat"]) for m in seat_matches if m["status"]), game["structure"],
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
        ("forced", r"posts (ante|small blind|big blind|small & big blind|straddle|button blind) " + number + r"(?: \(All-in\))?"),
        ("paid", r"(calls|bets|raises to) " + number + r"(?: \(All-in\))?"),
        ("refund", r"refunded " + number),
        ("award", r"(?:wins|splits) (?:Pot|Main Pot|Side Pot(?: \d+)?) \(" + number + r"\)(?: with .+)?"),
    )
    for kind, pattern in patterns:
        match = re.fullmatch(pattern, action)
        if match:
            return kind, match
    if (re.fullmatch(r"wins \d+(?:\.\d+)?(?: chips)? for .+ bounty", action)
            or action == "wins shootout table and advances to next round when remaining tables finish"):
        return None, None
    # A bring-in belongs to Stud and Razz; it must not be skipped in Hold'em.
    if re.match(r"^(?:posts|calls|bets|raises|refunded|wins|splits|brings)\b", action):
        raise ValueError("Unrecognized Poker Mavens chip movement")
    return None, None


def _apply_movement(action, player, balances, small_blind):
    committed, street, returned, awards = balances
    kind, movement = _movement(action)
    if kind == "forced":
        amount = Decimal(movement[2])
        committed[player] += amount
        if movement[1] != "ante":
            street[player] += amount - min(amount, small_blind) if movement[1] == "small & big blind" else amount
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
            if re.match(r"^.+? (?:posts|calls|bets|raises|refunded|wins|splits|brings)\b", line):
                raise ValueError("Unknown Poker Mavens player in chip movement")
            continue
        action = line[len(player) + 1:]
        _apply_movement(action, player, (committed, street, returned, awards), header.small_blind)
        if committed[player] > names[player]:
            raise ValueError("Poker Mavens contribution exceeds stack")
    return committed, returned, awards


def read_mavens_settlement(text: str, header: MavensHeader) -> MavensSettlement:
    """Check explicit chip movements against the summary without evaluating cards."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    if header.unsupported_reason:
        raise UnsupportedMavensGame(header.unsupported_reason)
    if not header.supported:
        raise ValueError("Unsupported Poker Mavens game")
    if read_mavens_header(text, tournament=header.tournament) != header:
        raise ValueError("Poker Mavens header does not match hand")
    body, summary = split_mavens_summary(text)
    committed, returned, awards = _read_movements(body, header)
    names = {name: stack for _, name, stack in header.seats}
    totals = re.findall(r"^Board: .*? Total: (\d+(?:\.\d+)?), Rake: (\d+(?:\.\d+)?), End:", summary, re.M)
    if len(totals) != 1:
        raise ValueError("Invalid Poker Mavens summary totals")
    total, rake = map(Decimal, totals[0])
    if rake != 0 or sum(committed.values()) != total or sum(awards.values()) != total:
        raise ValueError("Poker Mavens pot does not reconcile")
    net = {name: awards[name] - committed[name] for name in names}
    seen = set()
    seats = {seat: name for seat, name, _stack in header.seats}
    matches = list(re.finditer(r"^Seat (\d+): (.+?) \(([+-]?\d+(?:\.\d+)?)\)(?: \[[^\]\n]+\])? (?:Folded(?: on \w+)?|Won(?: without Showdown)?|Lost|Showdown with [^\n]+)[ \t]*$", summary, re.M))
    if len(matches) != len(re.findall(r"^Seat ", summary, re.M)):
        raise ValueError("Invalid Poker Mavens seat settlement")
    for match in matches:
        seat, name, delta = match.groups()
        if seats.get(int(seat)) != name or name not in net or name in seen or net[name] != Decimal(delta):
            raise ValueError("Poker Mavens seat settlement does not reconcile")
        seen.add(name)
    if seen != {name for seat, name, _ in header.seats if seat not in header.inactive_seats}:
        raise ValueError("Incomplete Poker Mavens seat settlement")
    return MavensSettlement(committed, returned, awards, net, rake)
