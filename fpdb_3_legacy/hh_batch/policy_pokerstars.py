"""Field-aware, default-deny rules for English PokerStars tournament text (#1628).

Every line of a file must match a template whose fields are typed. Only the
fields that identify someone are rewritten, at the exact place the template
found them: a player called "folds", "Kh" or "100" is renamed in the name field
and nowhere else. A line no template accepts blocks the whole file.

:meth:`PokerStarsPolicy.scan`, :meth:`PokerStarsPolicy.transform` and the check
of the rewritten text all go through the same parser, so they cannot disagree.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from fpdb_3_legacy.hh_batch.contracts import (
    Finding,
    IdRegistry,
    Severity,
    SourceFacts,
    TransformContext,
    TransformOutput,
    blocks,
)

# ------------------------------------------------------------------ fields

NAME = "name"
HAND = "hand"
TOURNAMENT = "tournament"
TABLE = "table"
CLUB = "club"
TICKET = "ticket"
TIME = "time"
CUT = "cut"  # text removed from a line that is otherwise kept

# First replacement identifiers: far above what the room has dealt so far, and
# skipped one by one if a source file happens to use the value.
FIRST_HAND_ID = 900000000001
FIRST_TOURNAMENT_ID = 9000000001

_MAX_FINDINGS_PER_FILE = 20
_WEEK = timedelta(weeks=1)

# ------------------------------------------------------------------ grammar

_AMT = r"(?:₹[0-9]+ \.[0-9]+|(?:[$€£¥₹]|Rs\. )?[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)"
_CARD = r"(?:[2-9TJQKA]|10)[cdhs]"
_CARDS = rf"\[(?:{_CARD}(?: {_CARD})*)?\]"
_ALL_IN = r"(?: and is all-in)?"
_ORDINAL = r"[0-9]+(?:st|nd|rd|th)"

_BASE_GAME = (
    r"(?:Hold'em|Omaha Hi/Lo|Omaha|7 Card Stud Hi/Lo|7 Card Stud|Razz|"
    r"Triple Draw 2-7 Lowball|Single Draw 2-7 Lowball)"
)
_LIMIT = r"(?:No Limit|Pot Limit|Fixed Limit|Limit)"
_MIX = r"(?:HORSE|8-Game|HOSE|Mixed Omaha H/L|Mixed Hold'em|Mixed PLH/PLO|Mixed NLH/PLO|Mixed Omaha|Triple Stud)"
_GAME = rf"(?:{_MIX} \({_BASE_GAME} {_LIMIT}\)|{_BASE_GAME} {_LIMIT})"
_BUY_IN = rf"(?:Freeroll ?|[0-9]+FPP|{_AMT}(?:\+{_AMT}){{1,2}}(?: (?:USD|EUR|GBP|CAD|CNY|INR|SC))?)"
_STAMP = r"[0-9]{4}/[0-9]{2}/[0-9]{2}(?: - | )[0-9]{1,2}:[0-9]{2}:[0-9]{2}"
_ZONE = (
    r"(?:ET|CET|CEST|WET|WEST|EET|EEST|UTC|GMT|BST|MSK|CUST|AKT|HST|PT|MT|CT|AT|NT|ART|BRT|"
    r"IST|ICT|CCT|JST|AWST|ACST|AEST|NZT|VET)"
)

_HEADER = re.compile(
    r"PokerStars (?:Zoom |Home Game )?(?:Hand|Game) #(?P<hand>[0-9]+): "
    r"(?:\{(?P<club>[^{}]*)\} )?(?:Zoom )?(?:Tournament|TOURNAMENT) #(?P<tid>[0-9]+), "
    rf"{_BUY_IN} {_GAME} - (?:Match Round [IVXLC]+, )?Level (?:[IVXLC]+|[0-9]+) "
    rf"\((?:ante {_AMT}, )?{_AMT}/{_AMT}\) - "
    rf"(?P<stamp1>{_STAMP}) (?:\(ET\)|{_ZONE}(?: \[(?P<stamp2>{_STAMP}) ET\])?)"
)
# Anything that opens a hand, whether or not the rest of the header is accepted.
_HAND_START = re.compile(r"\ufeff? ?PokerStars (?:Zoom |Home Game )?(?:Hand|Game) #[0-9]+")

_TABLE_LINE = re.compile(
    r"Table '(?P<table>#?(?P<tid>[0-9]+) [0-9]+)'"
    r"(?: [0-9]{1,2}-max)?(?: Seat #[0-9]{1,2} is the button)?"
)
_SEAT = re.compile(
    rf"Seat (?P<seat>[0-9]{{1,2}}): (?P<name>.+) \({_AMT} in chips(?:, {_AMT} bounty)?\)"
    r"(?: is sitting out| out of hand \(moved from another table into small blind\))?"
)
_TITLE = re.compile(r"transcript for tournament #(?P<tid>[0-9]+)(?P<tail>.*)", re.IGNORECASE)
_SEPARATOR = re.compile(r"\*{3,} # [0-9]{1,6} \*{3,}")
_REQUESTER = re.compile(r"(?:(?:transcript )?requested by|requester:).*", re.IGNORECASE)
_CHAT = re.compile(r'.+? said, ".*"')
# The converter looks for the private deal anywhere in a line: free text that
# quotes one can make another player the hero.
_QUOTED_DEAL = re.compile(r".Dealt\s+to\s")

_MARKERS = re.compile(
    r"\*\*\* (?:HOLE CARDS|DEALING HANDS|FIRST DRAW|SECOND DRAW|THIRD DRAW|3rd STREET|4th STREET|"
    r"5th STREET|6th STREET|SHOW ?DOWN) \*\*\*"
    rf"|\*\*\* (?:FLOP|TURN|RIVER) \*\*\*(?: {_CARDS}){{0,2}}"
    r"|No low hand qualified|Betting is capped|Pair on board - a double bet is allowed"
    r"|The deck is reshuffled|Hand cancelled"
)
_SUMMARY_MARKER = "*** SUMMARY ***"
_TOTAL_POT = re.compile(rf"Total pot {_AMT}(?: Main pot {_AMT}\.(?: Side pot(?:-[0-9]+)? {_AMT}\.)+)? \| Rake {_AMT}")
_BOARD = re.compile(rf"Board {_CARDS}")

# What may follow the name of a player dealt into the hand.
_ACTIONS = tuple(
    re.compile(pattern)
    for pattern in (
        rf": folds(?: {_CARDS})?",
        r": checks",
        rf": (?:calls|bets) {_AMT}{_ALL_IN}",
        rf": raises {_AMT} to {_AMT}{_ALL_IN}",
        rf": posts (?:the ante|small blind|big blind|small & big blinds) {_AMT}{_ALL_IN}",
        rf": brings[- ]in(?: low)? for {_AMT}{_ALL_IN}",
        rf": discards [0-9] cards?(?: {_CARDS})?",
        rf": stands pat(?: on {_CARDS})?",
        r": doesn't show hand",
        r": mucks hand",
        rf": shows {_CARDS}(?: \((?P<desc>[^()]+)\))?",
        r": is sitting out",
        rf" collected {_AMT} from (?:pot|main pot|side pot(?:-[0-9]+)?)",
    )
)
_DEALT_TAIL = re.compile(rf" {_CARDS}(?: {_CARDS})?")

# Table events: the line may name someone who holds no seat in the hand.
_EVENT = re.compile(
    r"(?P<name>.+?)(?: is sitting out| sits out| has returned| is connected| is disconnected|"
    r" has timed out(?: while (?:being )?disconnected)?| leaves the table|"
    r" joins the table at seat #[0-9]{1,2}| was removed from the table for failing to post|"
    r" will be allowed to play after the button)"
)

# Results: the name, and any eliminated player, must be known in the file.
_RESULTS = tuple(
    re.compile(pattern)
    for pattern in (
        rf" re-buys and receives [0-9]+ chips for (?:{_AMT}|[0-9]+ (?:FPPs|StarsCoin))",
        rf" finished the tournament in {_ORDINAL} place(?: and received {_AMT}\.)?",
        rf" wins the tournament(?: and receives {_AMT})? - congratulations!",
        rf" wins the {_AMT} bounty for eliminating (?P<other>.+)",
        rf" wins {_AMT} for (?:eliminating|splitting the elimination of) (?P<other>.+)"
        rf" and their own bounty increases by {_AMT} to {_AMT}",
        r" wins an? '(?P<ticket>.*)' ticket",
    )
)
_SPLIT_BOUNTY = re.compile(rf"(?P<winners>.+) split the {_AMT} bounty for eliminating (?P<other>.+)")

# After "Seat N: <name>" in the SUMMARY section.
_POSITION = r"(?: \((?:button|small blind|big blind|button blind|small blind/button)\)){0,2}"
_WON = rf"won \({_AMT}\)"
_OUTCOMES = tuple(
    re.compile(_POSITION + pattern)
    for pattern in (
        r" folded before (?:Flop|Turn|River|the Draw)(?: \(didn't bet\))?(?: \(timeout\))?",
        r" folded (?:on|after) the (?:Flop|Turn|River|Draw|1st Draw|2nd Draw|3rd Draw|"
        r"3rd Street|4th Street|5th Street|6th Street|7th Street)(?: \(didn't bet\))?",
        rf" collected \({_AMT}\)",
        rf" showed {_CARDS} and (?:{_WON}|collected \({_AMT}\)|lost)"
        rf"(?: with (?P<desc>.+?)(?:,? and (?:{_WON}|lost) with (?P<desc2>.+))?)?",
        rf" mucked {_CARDS}(?: and lost)?",
        rf" {_WON}(?: with (?P<desc>.+))?",
    )
)

# The closed vocabulary of the hand descriptions the client writes itself.
_HAND_WORDS = frozenset(
    "a an and card cards flush Flush for four full high higher house HI Hi kicker kickers kind LO Lo low lower "
    "Number of One pair Royal straight Straight the three to two Wheel Badugi "
    "Ace King Queen Jack Ten Nine Eight Seven Six Five Four Three Deuce Trey "
    "Aces Kings Queens Jacks Tens Nines Eights Sevens Sixes Fives Fours Threes Deuces Treys "
    "A K Q J T".split()
)
_DESC_TOKEN = re.compile(r"[A-Za-z]+|[0-9]+|[^A-Za-z0-9 ]")


def _is_hand_description(text: str) -> bool:
    for token in _DESC_TOKEN.findall(text):
        if token in _HAND_WORDS or token in (",", ";", ":", "-", "+"):
            continue
        if token.isascii() and token.isdigit() and int(token) <= 14:
            continue
        return False
    return True


# Words the templates themselves write. A player called like one of them cannot
# be told apart by a text search, only by the field it stands in.
_GRAMMAR_WORDS = _HAND_WORDS | frozenset(
    "all allowed ante antes are bet bets big blind blinds board bounty bring brings button by buys calls cap "
    "capped chips collected community congratulations connected DEALING Dealt deck didn discards disconnect "
    "disconnected DRAW eliminating elimination failing FIRST FLOP folded folds from FROM Game Hand hand HANDS "
    "has Hold HOLE CARDS Home in increases into is joins leaves Level Limit lost main Match max Mixed moved "
    "mucked mucks No no of on Omaha out own pat PokerStars post posts Pot pot Rake Razz re receives received "
    "removed reshuffled returned RIVER Round seat Seat show showed SHOW DOWN shows sits sitting small split "
    "splitting stands STREET Stud SUMMARY table Table THIRD SECOND ticket Ticket timed timeout Total tournament "
    "Tournament Transcript transcript TURN Uncalled was while will wins won Zoom Freeroll Draw Lowball Triple "
    "Single Card HORSE HOSE USD EUR GBP CAD CNY INR SC FPP StarsCoin ET CET WET EET UTC MSK t s em "
    "Board check checks Flop Prize raises River Turn with".split()
)


def is_grammar_like(name: str) -> bool:
    """Whether a text search cannot tell this name from what the templates write."""
    tokens = re.findall(r"[^\W_]+", name)
    return all(
        token in _GRAMMAR_WORDS
        or token.isdigit()
        or re.fullmatch(_CARD, token)
        or re.fullmatch(_ORDINAL, token)
        or len(token) < 2
        for token in tokens
    )


_PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.\w+|https?://|www\.|[A-Za-z]:\\|/Users/|/home/")


# ------------------------------------------------------------------ parser


@dataclass
class _Field:
    start: int
    end: int
    kind: str
    value: str
    category: str = ""


@dataclass
class _Line:  # pylint: disable=too-many-instance-attributes
    number: int  # 1-based, in the source
    lead: str
    core: str
    tail: str  # trailing blanks and the carriage return
    fields: list[_Field] = field(default_factory=list)
    drop: str = ""  # masked category of a removed line
    heading: bool = False  # title, requester or separator, outside any hand
    hand: int | None = None


@dataclass
class _Hand:  # pylint: disable=too-many-instance-attributes
    start_line: int
    hand_id: str = ""
    tournament_id: str = ""
    table: str = ""
    stamp: str = ""
    seats: dict[int, str] = field(default_factory=dict)
    has_pot: bool = False
    lines: list[int] = field(default_factory=list)


@dataclass
class _Document:
    bom: str = ""
    lines: list[_Line] = field(default_factory=list)
    hands: list[_Hand] = field(default_factory=list)
    names: dict[str, None] = field(default_factory=dict)  # ordered set
    title_ids: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def _stamp_time(stamp: str) -> datetime:
    return datetime.strptime(stamp.replace(" - ", " "), "%Y/%m/%d %H:%M:%S")  # noqa: DTZ007


class _Parser:
    def __init__(self, text: str, file_ordinal: int) -> None:
        self.file_ordinal = file_ordinal
        self.doc = _Document()
        if text.startswith("\ufeff"):
            self.doc.bom, text = "\ufeff", text[1:]
        raw = text.split("\n")
        # Archived transcripts indent every line by one space.
        archive = any(_SEPARATOR.fullmatch(part.strip()) for part in raw)
        for number, part in enumerate(raw, start=1):
            core = part.rstrip(" \t\r")
            lead = ""
            if archive and core.startswith(" "):
                lead, core = " ", core[1:]
            self.doc.lines.append(_Line(number, lead, core, part[len(lead) + len(core) :]))
        # Everyone the file seats or announces, before any line is judged.
        self.known: set[str] = set()
        for line in self.doc.lines:
            if match := _SEAT.fullmatch(line.core):
                self.known.add(match["name"])
        for line in self.doc.lines:
            if (match := _EVENT.fullmatch(line.core)) and ": " not in (name := self.event_name(match["name"])):
                self.known.add(name)
        self.state = "out"
        self.hand: _Hand | None = None
        self.title_id = ""

    # -------------------------------------------------------- findings

    def block(self, code: str, line: _Line | None = None, **params: int | str) -> None:
        if len(self.doc.findings) >= _MAX_FINDINGS_PER_FILE:
            return
        if line is not None:
            params["line"] = line.number
        ordinal = None if self.hand is None else len(self.doc.hands) - 1
        self.doc.findings.append(Finding(code, Severity.BLOCKER, self.file_ordinal, ordinal, params))

    def name(self, line: _Line, start: int, value: str) -> None:
        line.fields.append(_Field(start, start + len(value), NAME, value, "player_names"))
        self.doc.names.setdefault(value)
        if not value or value != value.strip() or not value.isprintable():
            self.block("privacy.unknown_line", line)

    # -------------------------------------------------------- structure

    def run(self) -> _Document:
        if any("\ufffd" in line.core or "\x00" in line.core for line in self.doc.lines):
            self.block("privacy.unsupported_encoding")
        for line in self.doc.lines:
            self.line(line)
            if self.hand is not None:
                line.hand = len(self.doc.hands) - 1
                self.hand.lines.append(line.number - 1)
        self.close(None)
        return self.doc

    def close(self, line: _Line | None) -> None:
        """End the current hand: it must have reached its summary's pot line."""
        if self.hand is not None and self.state != "broken" and not (self.state == "summary" and self.hand.has_pot):
            self.block("privacy.truncated_hand", line)
        self.hand = None
        self.state = "out"

    def line(self, line: _Line) -> None:
        core = line.core
        if _QUOTED_DEAL.search(core):
            self.block("privacy.chat_confuses_parser", line)
        if not core:
            if self.hand is not None:
                self.close(line)
        elif _HAND_START.match(core):
            self.header(line)
        elif self.state == "seats":
            self.seat_block(line)
        elif handler := {"out": self.outside, "table": self.table, "body": self.body, "summary": self.summary}.get(
            self.state
        ):
            handler(line)
        # "broken": the header was refused, so is the file.

    def seat_block(self, line: _Line) -> None:
        if _CHAT.fullmatch(line.core):
            line.drop = "chat_lines"
        elif match := _SEAT.fullmatch(line.core):
            self.seat(line, match)
        else:
            if self.hand is not None and len(self.hand.seats) < 2:
                self.block("privacy.truncated_hand", line)
            self.state = "body"
            self.body(line)

    def header(self, line: _Line) -> None:
        self.close(line)
        self.hand = _Hand(line.number)
        self.doc.hands.append(self.hand)
        match = _HEADER.fullmatch(line.core)
        if match is None:
            self.block("privacy.malformed_header", line)
            self.state = "broken"
            return
        self.state = "table"
        self.hand.hand_id = match["hand"]
        self.hand.tournament_id = match["tid"]
        self.hand.stamp = match["stamp1"]
        line.fields.append(_Field(*match.span("hand"), HAND, match["hand"], "hand_ids"))
        if match["club"] is not None:
            line.fields.append(_Field(*match.span("club"), CLUB, match["club"], "club_names"))
        line.fields.append(_Field(*match.span("tid"), TOURNAMENT, match["tid"], "tournament_ids"))
        for group in ("stamp1", "stamp2"):
            if match[group] is None:
                continue
            try:
                _stamp_time(match[group])
            except ValueError:
                self.block("privacy.invalid_timestamp", line)
            line.fields.append(_Field(*match.span(group), TIME, match[group], "timestamps"))
        if self.title_id and match["tid"] != self.title_id:
            self.block("privacy.id_conflict", line, field="title")

    def outside(self, line: _Line) -> None:
        core = line.core
        line.heading = bool(_TITLE.fullmatch(core) or _REQUESTER.fullmatch(core) or _SEPARATOR.fullmatch(core))
        if match := _TITLE.fullmatch(core):
            self.title_id = match["tid"]
            self.doc.title_ids.append(match["tid"])
            line.fields.append(_Field(*match.span("tid"), TOURNAMENT, match["tid"], "tournament_ids"))
            tail = match["tail"]
            if tail:
                # Whatever follows the number (requester, address) is removed.
                line.fields.append(_Field(*match.span("tail"), CUT, tail, "requester_details"))
                if any(number != match["tid"] for number in re.findall(r"#([0-9]+)", tail)):
                    self.block("privacy.id_conflict", line, field="title")
        elif _REQUESTER.fullmatch(core):
            line.drop = "requester_details"
        elif _CHAT.fullmatch(core):
            line.drop = "chat_lines"
        elif not _SEPARATOR.fullmatch(core):
            self.block("privacy.unknown_line", line)

    def table(self, line: _Line) -> None:
        self.state = "seats"
        match = _TABLE_LINE.fullmatch(line.core)
        if match is None or self.hand is None:
            self.block("privacy.unrecognised_table", line)
            return
        self.hand.table = match["table"]
        line.fields.append(_Field(*match.span("table"), TABLE, match["table"], "table_ids"))
        if match["tid"] != self.hand.tournament_id:
            self.block("privacy.id_conflict", line, field="table")

    def seat(self, line: _Line, match: re.Match[str]) -> None:
        if self.hand is None:
            return
        number, name = int(match["seat"]), match["name"]
        if number in self.hand.seats or name in self.hand.seats.values():
            self.block("privacy.duplicate_seat", line)
        self.hand.seats[number] = name
        self.name(line, match.start("name"), name)

    # -------------------------------------------------------- hand body

    def prefixes(self, text: str, scope: set[str]) -> list[str]:
        return [text[:end] for end in range(1, len(text)) if text[:end] in scope]

    def body(self, line: _Line) -> None:
        core = line.core
        if core == _SUMMARY_MARKER:
            self.state = "summary"
            return
        if _MARKERS.fullmatch(core) or self.hand is None:
            return
        seated = set(self.hand.seats.values())
        if self.named(line, core, seated, _ACTIONS):
            return
        if _CHAT.fullmatch(core):
            line.drop = "chat_lines"
        elif not (self.dealt_or_uncalled(line, seated) or self.table_event(line)):
            self.block("privacy.unknown_line", line)

    def dealt_or_uncalled(self, line: _Line, seated: set[str]) -> bool:
        core = line.core
        if core.startswith("Dealt to "):
            rest = core[len("Dealt to ") :]
            found = [name for name in self.prefixes(rest, seated) if _DEALT_TAIL.fullmatch(rest, len(name))]
            self.unique(line, len("Dealt to "), found)
            return True
        match = re.fullmatch(rf"Uncalled bet \({_AMT}\) returned to (?P<name>.+)", core)
        if match is None or match["name"] not in seated:
            return False
        self.name(line, match.start("name"), match["name"])
        return True

    def table_event(self, line: _Line) -> bool:
        """Events and results, whose names may hold no seat in this hand."""
        core = line.core
        if event := _EVENT.fullmatch(core):
            name = self.event_name(event["name"])
            if ": " not in name or name in self.known:
                self.name(line, 0, name)
                return True
        if (split := _SPLIT_BOUNTY.fullmatch(core)) and self.split_bounty(line, split):
            return True
        return self.named(line, core, self.known, _RESULTS)

    def event_name(self, written: str) -> str:
        """``Name: sits out`` is about ``Name``, unless someone is called ``Name:``."""
        return written if written in self.known else written.removesuffix(":")

    def unique(self, line: _Line, start: int, names: list[str]) -> None:
        if len(names) == 1:
            self.name(line, start, names[0])
        else:
            self.block("privacy.ambiguous_line" if names else "privacy.unknown_line", line)

    def named(self, line: _Line, core: str, scope: set[str], templates: tuple[re.Pattern[str], ...]) -> bool:
        """Read ``core`` as "<name of scope><template>"; False when it is not one."""
        parses: list[tuple[str, re.Match[str]]] = []
        for name in self.prefixes(core, scope):
            for template in templates:
                if match := template.fullmatch(core, len(name)):
                    groups = match.groupdict()
                    if groups.get("desc") is not None and not _is_hand_description(groups["desc"]):
                        continue
                    if groups.get("other") is not None and groups["other"] not in self.known:
                        continue
                    parses.append((name, match))
                    break
        if not parses:
            return False
        if len(parses) > 1:
            self.block("privacy.ambiguous_line", line)
            return True
        name, match = parses[0]
        self.name(line, 0, name)
        groups = match.groupdict()
        if groups.get("other") is not None:
            self.name(line, match.start("other"), groups["other"])
        if groups.get("ticket") is not None:
            line.fields.append(_Field(*match.span("ticket"), TICKET, groups["ticket"], "ticket_names"))
        return True

    def split_bounty(self, line: _Line, match: re.Match[str]) -> bool:
        """ "A, B split the bounty for eliminating C", every one of them known."""

        def parts(text: str) -> list[list[str]]:
            found = [[text]] if text in self.known else []
            for cut in (hit.start() for hit in re.finditer(", ", text)):
                if text[:cut] in self.known:
                    found += [[text[:cut], *rest] for rest in parts(text[cut + 2 :])]
            return found

        winners = parts(match["winners"])
        if len(winners) != 1 or match["other"] not in self.known:
            return False
        start = 0
        for winner in winners[0]:
            self.name(line, start, winner)
            start += len(winner) + 2
        self.name(line, match.start("other"), match["other"])
        return True

    # -------------------------------------------------------- summary

    def summary(self, line: _Line) -> None:
        core = line.core
        if self.hand is None:
            return
        if _TOTAL_POT.fullmatch(core):
            self.hand.has_pot = True
        elif _BOARD.fullmatch(core) or self.summary_seat(line):
            return
        elif _CHAT.fullmatch(core):
            line.drop = "chat_lines"
        elif _SEPARATOR.fullmatch(core) or _TITLE.fullmatch(core):
            self.close(line)
            self.outside(line)
        else:
            self.block("privacy.unknown_line", line)

    def summary_seat(self, line: _Line) -> bool:
        core = line.core
        match = re.match(r"Seat ([0-9]{1,2}): ", core)
        if match is None or self.hand is None:
            return False
        # The seat number says which name it must be: no guessing.
        name = self.hand.seats.get(int(match[1]))
        if name is None or not core.startswith(name, match.end()):
            return False
        for template in _OUTCOMES:
            outcome = template.fullmatch(core, match.end() + len(name))
            if outcome is None:
                continue
            descriptions = [value for key, value in outcome.groupdict().items() if key.startswith("desc")]
            if all(value is None or _is_hand_description(value) for value in descriptions):
                self.name(line, match.end(), name)
                return True
        return False


def _parse(text: str, file_ordinal: int) -> _Document:
    return _Parser(text, file_ordinal).run()


# ------------------------------------------------------------------ helpers


def is_summary(text: str) -> bool:
    """Whether ``text`` is a tournament summary, which has no contributor policy."""
    lines = text.lstrip("\ufeff").lstrip().split("\n", 40)
    return bool(re.match(r"PokerStars (?:Home Game )?Tournament #[0-9]+", lines[0])) and not any(
        _HAND_START.match(line) for line in lines
    )


def _shift_stamp(stamp: str, shift: timedelta) -> str:
    """Move the written clock, keeping the layout the source used."""
    moved = _stamp_time(stamp) + shift
    match = re.fullmatch(r"[0-9/]{10}( - | )([0-9]{1,2}):[0-9:]{5}", stamp)
    assert match is not None  # the header template accepted it  # nosec B101
    separator, width = match[1], len(match[2])
    return f"{moved.year:04d}/{moved:%m/%d}{separator}{moved.hour:0{width}d}:{moved:%M:%S}"


def _detected_skin(text: str) -> str:
    """The PokerStars client the converter would file ``text`` under, path aside."""
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    # Detection needs no configuration, so none is built or read.
    detector = object.__new__(PokerStars)
    return detector.detectPokerStarsSkin(text)[0]


class _Allocator:
    """Replacement identifiers, taken from the batch registry or added to it."""

    def __init__(self, registry: IdRegistry, reserved: set[str]) -> None:
        self.tables = {kind: registry.tables.setdefault(kind, {}) for kind in ("hand", "tournament", "table")}
        self.used = {kind: set(table.values()) for kind, table in self.tables.items()}
        self.reserved = reserved  # source identifiers of the batch

    def _take(self, kind: str, source: str, value: str) -> str:
        self.tables[kind][source] = value
        self.used[kind].add(value)
        return value

    def number(self, kind: str, source: str, first: int) -> str:
        if source in self.tables[kind]:
            return self.tables[kind][source]
        value = first + len(self.tables[kind])
        while str(value) in self.used[kind] or str(value) in self.reserved:
            value += 1
        return self._take(kind, source, str(value))

    def table(self, source: str) -> str:
        if source in self.tables["table"]:
            return self.tables["table"][source]
        head = source.partition(" ")[0]
        mark = "#" if head.startswith("#") else ""
        replacement = mark + self.number("tournament", head.removeprefix("#"), FIRST_TOURNAMENT_ID)
        number = 1
        while f"{replacement} {number}" in self.used["table"]:
            number += 1
        return self._take("table", source, f"{replacement} {number}")


# ------------------------------------------------------------------ rewriting


_RETAINED = (
    "cards",
    "chip_amounts",
    "stakes",
    "buy_ins_and_prizes",
    "game_formats",
    "action_sequence",
    "connection_events",
    "finishing_positions",
    "weekday_and_time_of_day",
    "time_zone_labels",
)


class _Refused(Exception):
    def __init__(self, code: str, **params: int | str) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


def _file_aliases(names: Sequence[str], aliases: Mapping[str, str], sources: set[str]) -> set[str]:
    """The aliases of one file: everyone has one, distinct and nobody's real name."""
    missing = [name for name in names if not aliases.get(name)]
    if missing:
        raise _Refused("privacy.alias_missing", count=len(missing))
    used = [aliases[name] for name in names]
    folded = {name.casefold() for name in sources}
    if len({alias.casefold() for alias in used}) != len(used) or any(
        alias != alias.strip() or not alias.isprintable() or alias.casefold() in folded for alias in used
    ):
        raise _Refused("privacy.alias_invalid")
    return set(used)


class _Writer:
    """Rewrite the typed fields of parsed lines, and nothing else."""

    def __init__(self, aliases: Mapping[str, str], allocator: _Allocator, shift: timedelta) -> None:
        self.aliases = aliases
        self.allocator = allocator
        self.shift = shift
        self.masked: Counter[str] = Counter()
        self.output: list[str] = []
        self.residue: list[str] = []  # the output with every replaced field blanked
        self.by_hand: dict[int, list[str]] = {}

    def replacement(self, item: _Field) -> str:  # pylint: disable=too-many-return-statements
        if item.kind == NAME:
            return self.aliases[item.value]
        if item.kind == HAND:
            return self.allocator.number("hand", item.value, FIRST_HAND_ID)
        if item.kind == TOURNAMENT:
            return self.allocator.number("tournament", item.value, FIRST_TOURNAMENT_ID)
        if item.kind == TABLE:
            return self.allocator.table(item.value)
        if item.kind == TIME:
            if not self.shift:
                return item.value
            try:
                return _shift_stamp(item.value, self.shift)
            except OverflowError:
                raise _Refused("privacy.invalid_time_shift") from None
        return {CLUB: "Home Game", TICKET: "Prize", CUT: ""}[item.kind]

    def write(self, line: _Line) -> None:
        if line.drop:
            self.masked[line.drop] += 1
            return
        written, blank, end = [], [], 0
        for item in sorted(line.fields, key=lambda f: f.start):
            value = self.replacement(item)
            if item.kind == TIME and not self.shift:
                continue  # kept as written, and still searched as fixed text
            self.masked[item.category] += 1
            kept = line.core[end : item.start]
            written += [kept, value]
            blank += [kept, "\x00"]
            end = item.end
        written.append(line.core[end:])
        blank.append(line.core[end:])
        result = line.lead + "".join(written) + line.tail
        self.output.append(result)
        self.residue.append("".join(blank))
        if line.hand is not None:
            self.by_hand.setdefault(line.hand, []).append(result)


def _site_changed(text: str, rewritten: str, doc: _Document, by_hand: Mapping[int, list[str]]) -> bool:
    """A name may steer the converter to another client of the room.

    "max_de" reads as PokerStars.DE: renaming must not change that silently.
    """
    pairs = [(text, rewritten)] + [
        ("\n".join(doc.lines[i].lead + doc.lines[i].core for i in hand.lines), "\n".join(by_hand.get(index, ())))
        for index, hand in enumerate(doc.hands)
    ]
    return any(_detected_skin(before) != _detected_skin(after) for before, after in pairs)


# ------------------------------------------------------------------ policy


class PokerStarsPolicy:
    """Contributor rules for English PokerStars tournament transcripts."""

    room = "PokerStars"

    def __init__(self) -> None:
        # Every identifier of the files scanned for this batch.
        self._source_ids: set[str] = set()

    def supports(self, text: str) -> bool:
        """A tournament transcript; a damaged one is still ours, so that it blocks."""
        return any(
            _HAND_START.match(line) and re.search(r"(?:Tournament|TOURNAMENT) #", line) for line in text.split("\n")
        )

    def converter_view(self, text: str) -> str:
        """The hands alone: the converter reads a heading or a separator as a broken hand."""
        lines = text.split("\n")
        # Only the parser knows where a hand ends: "Requester: folds" is an action.
        headings = {line.number - 1 for line in _Parser(text, 0).run().lines if line.heading}
        # Archived transcripts indent every line by one space.
        archive = any(_SEPARATOR.fullmatch(line.strip()) for line in lines)
        kept = [line.removeprefix(" ") if archive else line for i, line in enumerate(lines) if i not in headings]
        return "\n".join(kept).lstrip("\ufeff\r\n ")

    def scan(self, text: str, file_ordinal: int) -> SourceFacts:
        if is_summary(text):
            finding = Finding("privacy.summary_unsupported", Severity.BLOCKER, file_ordinal)
            return SourceFacts(findings=(finding,), kind="summary")
        doc = _parse(text, file_ordinal)
        findings = list(doc.findings)
        if not doc.hands:
            findings.append(Finding("privacy.unsupported_input", Severity.BLOCKER, file_ordinal))
        ids = {
            "hand": tuple(hand.hand_id for hand in doc.hands),
            "tournament": tuple(hand.tournament_id for hand in doc.hands),
            "table": tuple(hand.table for hand in doc.hands),
            "stamp": tuple(hand.stamp for hand in doc.hands),
            "title": tuple(doc.title_ids),
            "file": (str(file_ordinal),),
        }
        for kind in ("hand", "tournament", "title"):
            self._source_ids.update(value for value in ids[kind] if value)
        return SourceFacts(
            seats=tuple(tuple(sorted(hand.seats.items())) for hand in doc.hands),
            names=tuple(doc.names),
            ids=ids,
            hands=len(doc.hands),
            findings=tuple(findings),
        )

    def check_identifiers(self, facts: Sequence[SourceFacts]) -> list[Finding]:
        """One hand number must mean one hand in the whole batch."""
        seen: dict[str, tuple[object, ...]] = {}
        findings: list[Finding] = []
        for position, item in enumerate(facts):
            ordinal = int(item.ids.get("file", (str(position),))[0])
            columns = zip(
                item.ids.get("hand", ()),
                item.ids.get("tournament", ()),
                item.ids.get("table", ()),
                item.ids.get("stamp", ()),
                item.seats,
                strict=False,
            )
            for hand_ordinal, (hand_id, tournament_id, table, stamp, seats) in enumerate(columns):
                if not hand_id:
                    continue
                record = (tournament_id, table, stamp, seats)
                if seen.setdefault(hand_id, record) != record:
                    findings.append(
                        Finding("privacy.id_conflict", Severity.BLOCKER, ordinal, hand_ordinal, {"field": "hand"})
                    )
        return findings

    def transform(self, text: str, context: TransformContext, file_ordinal: int) -> TransformOutput:
        facts = self.scan(text, file_ordinal)
        if blocks(facts.findings):
            return TransformOutput(None, findings=facts.findings)
        try:
            return self._transform(text, context, facts, file_ordinal)
        except _Refused as refused:
            finding = Finding(refused.code, Severity.BLOCKER, file_ordinal, params=refused.params)
            return TransformOutput(None, findings=(finding,))

    def _transform(
        self, text: str, context: TransformContext, facts: SourceFacts, file_ordinal: int
    ) -> TransformOutput:
        doc = _parse(text, file_ordinal)
        aliases = context.identities.aliases
        sources = set(facts.names) | set(aliases)
        used = _file_aliases(facts.names, aliases, sources)
        shift = context.time_shift
        if shift % _WEEK:
            raise _Refused("privacy.invalid_time_shift")
        registry = context.ids
        replacements = {v for kind in ("hand", "tournament") for v in registry.tables.get(kind, {}).values()}
        if replacements & {*facts.ids["hand"], *facts.ids["tournament"], *facts.ids["title"]}:
            raise _Refused("privacy.id_conflict", field="replacement")

        writer = _Writer(aliases, _Allocator(registry, self._source_ids), shift)
        for line in doc.lines:
            writer.write(line)
        rewritten = doc.bom + "\n".join(writer.output)
        if _site_changed(text, rewritten, doc, writer.by_hand):
            raise _Refused("privacy.site_detection_changed")
        leftover = self._leftovers(rewritten, "\n".join(writer.residue), facts, sources, used, registry, file_ordinal)
        if leftover:
            raise _Refused("privacy.residual_identifier", field=leftover)

        return TransformOutput(
            rewritten,
            f"transcript-{file_ordinal:04d}.txt",
            (Finding("privacy.reidentification_risk", Severity.INFO, file_ordinal),),
            dict(writer.masked),
            _RETAINED if shift else (*_RETAINED, "source_timestamps"),
        )

    def _leftovers(  # pylint: disable=too-many-return-statements
        self,
        rewritten: str,
        residue: str,
        facts: SourceFacts,
        sources: set[str],
        aliases: set[str],
        registry: IdRegistry,
        file_ordinal: int,
    ) -> str:
        """Second line of defence; names the kind of what survived, or ""."""
        again = _parse(rewritten, file_ordinal)
        if again.findings or len(again.hands) != facts.hands:
            return "structure"
        if not set(again.names) <= aliases:
            return "name"
        for kind, values in (
            ("hand", [hand.hand_id for hand in again.hands]),
            ("tournament", [hand.tournament_id for hand in again.hands] + again.title_ids),
            ("table", [hand.table for hand in again.hands]),
        ):
            if not set(values) <= set(registry.tables.get(kind, {}).values()):
                return kind
        segments = "\n".join(set(re.split(r"[\x00\n]", residue)))
        for name in sources:
            if name in segments and not is_grammar_like(name):
                if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", segments):
                    return "name"
        identifiers = {*facts.ids["hand"], *facts.ids["tournament"], *facts.ids["title"]}
        if identifiers & set(re.findall(r"[0-9]+", segments)):
            return "identifier"
        if _PERSONAL.search(residue):
            return "address_or_path"
        return ""
