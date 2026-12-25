"""Fidelity of an anonymised copy (#1629).

The source and the staged output are compared after applying to the source
only what the transformation declares: player aliases, the identifier registry
and the time shift. Anything else that differs blocks the batch. A parser
accepting both files proves nothing.

Two independent layers, both required:

* the converter's ``Hand`` objects, field by field;
* the raw lines, hand by hand. The converter derives or drops too much (main and
  side pots, per-pot and high/low shares, the all-in marker, repeated uncalled
  returns) for the objects alone to prove anything.

The raw grammar is PokerStars'. Any other format is refused, not half-checked.
This certifies the copy, not the source's poker: pot settlement stays with the
converter's own calculation (#1612 and #1614 have no shared module yet).

Findings carry field names and ordinals only, never anything read from a file.
``hand_ordinal`` is the 0-based position of the hand in its file.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from functools import partial
from typing import Any

from fpdb_3_legacy.hh_batch.contracts import Finding, Severity, TransformContext

log = logging.getLogger(__name__)

# (before_hands, after_hands, before_text, after_text, file_ordinal)
FileCheck = tuple[Sequence[Any], Sequence[Any], str, str, int]

_HAND_HEADER = re.compile(r"^PokerStars\b.*?\b(?:Hand|Game) #(\d+):")
_SUMMARY_TITLE = re.compile(r"^PokerStars Tournament #(\d+)")
_HAND_ID = re.compile(r"(?<=(?:Hand|Game) #)\d+")
_TOURNAMENT_ID = re.compile(r"(?:(?<=Tournament #)|(?<=TOURNAMENT #))\d+")
_TABLE_LINE = re.compile(r"^(Table ')(.*)('.*)$")
_DATETIME = re.compile(r"(\d{4})/(\d{1,2})/(\d{1,2})[ -]+(\d{1,2}):(\d{2}):(\d{2})")
_SEAT_LINE = re.compile(r"^Seat (\d+): (.+) \([^()\d]{0,3}[\d,.]+ in chips[^()]*\)")
_RANKING_LINE = re.compile(r"^\s*\d+: (.+?)(?: \[\d+\])? \([^()]*\),")
_RANKING_COUNTRY = re.compile(r"^(\s*\d+: \x00\d+\x00(?: \[\d+\])?) \([^()]*\),")
_SECTION = re.compile(r"^\*\*\* (.+?) \*\*\*")
# Findings name a section from this list only: the text between the asterisks is
# the file's.
_SECTIONS = frozenset(
    {
        "HOLE CARDS",
        "FLOP",
        "TURN",
        "RIVER",
        "SHOW DOWN",
        "SUMMARY",
        "3rd STREET",
        "4th STREET",
        "5th STREET",
        "6th STREET",
        "DEALING HANDS",
        "DRAW",
        "FIRST DRAW",
        "SECOND DRAW",
        "THIRD DRAW",
    }
)
# The only lines a copy may drop or keep as it likes: none of them says anything
# about the poker. Every other line must match.
# Transcript headings: the copy keeps the title with its new number and nothing
# after it, and drops the requester line. Archives indent every line by one space.
_TITLE_LINE = re.compile(r"^(transcript for tournament #)(\d+).*$", re.IGNORECASE)
_REQUEST_LINE = re.compile(r"^(?:(?:transcript )?requested by|requester:).*$", re.IGNORECASE)
_ARCHIVE_SEPARATOR = re.compile(r"^\s*\*{3,} # \d{1,6} \*{3,}\s*$", re.MULTILINE)
# What may follow "*** SUMMARY ***": any other line is outside the hand.
_SUMMARY_LINE = re.compile(r"^(?:Total pot |(?:[A-Z]+ )?Board |Seat \d+: |Hand was run )")

_IGNORABLE = (
    re.compile(r'^.+? said, ".*$'),
    re.compile(
        r"^.+ (?:joins the table at seat #\d+|leaves the table|has timed out(?: while (?:being )?disconnected)?"
        r"|is disconnected|is connected|has returned|will be allowed to play after the button"
        r"|was removed from the table for failing to post)$"
    ),
    re.compile(r"^\*{3,} # \d{1,6} \*{3,}$"),
)
# Lines that never start with a player name, whatever a player calls themselves.
_NAMELESS = ("*** ", "Table '", "Board [", "Total pot ", "PokerStars ", "Uncalled bet ")
_DRAW_EXCHANGES = ("discards", "stands pat")
_GAME_KEYS = (
    "base",
    "category",
    "type",
    "limitType",
    "sb",
    "bb",
    "ante",
    "currency",
    "mix",
    "split",
    "homeGame",
    "buyinType",
    "newToGame",
)
# ``fast``/``isFast`` are left out on purpose: the converter reads them from the
# file's path too, which the neutral output name changes. The header line says
# it, and the raw layer compares that.
_GAME_ATTRS = (
    "level",
    "buyin",
    "fee",
    "buyinCurrency",
    "buyInChips",
    "mixed",
    "speed",
    "stack",
    "isSng",
    "isRebuy",
    "rebuyCost",
    "isAddOn",
    "addOnCost",
    "isKO",
    "koBounty",
    "isProgressive",
    "isMatrix",
    "isShootout",
    "isStep",
    "stepNo",
    "isChance",
    "chanceCount",
    "isMultiEntry",
    "isReEntry",
    "isNewToGame",
    "isHomeGame",
    "isSplit",
    "isFifty50",
    "isTime",
    "timeAmt",
    "isSatellite",
    "isDoubleOrNothing",
    "isOnDemand",
    "isFlighted",
    "isGuarantee",
    "guaranteeAmt",
    "added",
    "addedCurrency",
    "isLottery",
    "tourneyMultiplier",
    "entryId",
)
_MISSING = object()


class _Collector:
    """Findings of one file, one per distinct reason and hand."""

    def __init__(self, file_ordinal: int) -> None:
        self.file_ordinal = file_ordinal
        self._found: dict[tuple, Finding] = {}

    def add(self, code: str, hand: int | None = None, *, warning: bool = False, **params: int | str) -> None:
        severity = Severity.WARNING if warning else Severity.BLOCKER
        key = (code, hand, tuple(sorted(params.items())))
        self._found.setdefault(key, Finding(f"integrity.{code}", severity, self.file_ordinal, hand, params))

    def findings(self) -> list[Finding]:
        return list(self._found.values())


@dataclass
class _Declared:
    """The declared transformations, applied to the source side only."""

    context: TransformContext
    out: _Collector

    def name(self, real: str, hand: int | None = None) -> str:
        alias = self.context.identities.aliases.get(real)
        if alias is None:
            self.out.add("unmapped_player", hand)
            return real
        return alias

    def identifier(self, kind: str, value: str, hand: int | None = None) -> str:
        replacement = self.context.ids.tables.get(kind, {}).get(value)
        if replacement is None:
            self.out.add("unmapped_id", hand, field=kind)
            return value
        return replacement

    def table(self, value: str, hand: int | None = None) -> str:
        """A table name: its registry entry, else its tournament id remapped and the rest unchanged."""
        direct = self.context.ids.tables.get("table", {}).get(value)
        if direct is not None:
            return direct
        head, space, rest = value.partition(" ")
        tournament = self.context.ids.tables.get("tournament", {}).get(head)
        if space and tournament is not None:
            return f"{tournament} {self.table(rest, hand)}"
        return value


def _check_maps(context: TransformContext, out: _Collector) -> None:
    """A link survives only a one-to-one replacement."""
    aliases = context.identities.aliases
    folded = [alias.casefold() for alias in aliases.values()]
    sources = {real.casefold() for real in aliases}
    # An alias that is another player's name would let a swap pass for a mask.
    chained = any(
        alias.casefold() in sources and alias.casefold() != real.casefold() for real, alias in aliases.items()
    )
    if len(set(folded)) != len(folded) or chained:
        out.add("alias_collision")
    for kind, table in context.ids.tables.items():
        if len(set(table.values())) != len(table):
            out.add("id_collision", field=kind)


# Raw layer


def _lines(text: str) -> list[str]:
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = text.split("\n")
    if _ARCHIVE_SEPARATOR.search(text):
        lines = [line.removeprefix(" ") for line in lines]
    return [
        line
        for line in (raw.rstrip() for raw in lines)
        if line and not any(pattern.match(line) for pattern in _IGNORABLE)
    ]


def _declared_headings(lines: list[str], declared: _Declared) -> list[str]:
    """The source lines with each transcript heading as the copy must write it.

    Only outside a hand: a player may be called "Requester", and their actions
    must stay in the comparison.
    """
    expected = []
    in_hand = summary = False
    for line in lines:
        if _HAND_HEADER.match(line):
            in_hand, summary = True, False
        elif line.startswith("*** SUMMARY ***"):
            summary = True
        elif summary and not _SUMMARY_LINE.match(line):
            in_hand = summary = False
        if not in_hand:
            if _REQUEST_LINE.match(line):
                continue
            if match := _TITLE_LINE.match(line):
                line = match[1] + declared.identifier("tournament", match[2], None)
        expected.append(line)
    return expected


def _blocks(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    """Split into the preamble and one block per hand header."""
    preamble: list[str] = []
    blocks: list[list[str]] = []
    for line in lines:
        if _HAND_HEADER.match(line):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
        else:
            preamble.append(line)
    return preamble, blocks


def _hand_id(block: list[str]) -> str:
    match = _HAND_HEADER.match(block[0])
    return match.group(1) if match else ""


def _name_slots(line: str, names: Mapping[str, int]) -> str:
    """Replace the names found where PokerStars writes a player, by their index."""
    if not names:
        return line
    alternation = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))

    def token(match: re.Match[str]) -> str:
        return f"{match['pre']}\x00{names[match['name']]}\x00"

    patterns = [
        rf"(?P<pre>returned to )(?P<name>{alternation})$",
        rf"(?P<pre>(?:for eliminating|elimination of) )(?P<name>{alternation})(?= and |$)",
    ]
    if not line.startswith(_NAMELESS):
        patterns.append(rf"^(?P<pre>(?:Seat \d+: |Dealt to |\s*\d+: )?)(?P<name>{alternation})(?=[:, ]|$)")
        if " split the " in line:
            patterns.append(rf"(?P<pre>, )(?P<name>{alternation})(?=,| split )")
    for pattern in patterns:
        line = re.sub(pattern, token, line)
    return line


def _moment(line: str, shift: timedelta) -> str:
    """Canonical wall-clock times, shifted. The declared shift is on the written time."""

    def rewrite(match: re.Match[str]) -> str:
        year, month, day, hour, minute, second = (int(part) for part in match.groups())
        try:
            value = datetime(year, month, day, hour, minute, second) + shift  # noqa: DTZ001 - naive by design
        except (ValueError, OverflowError):
            return match.group(0)
        return f"\x01{value.isoformat()}\x01"

    return _DATETIME.sub(rewrite, line)


def _canonical(line: str, index: int, names: Mapping[str, int], declared: _Declared | None, hand: int | None) -> str:
    """One line in comparable form. ``declared`` is given for the source side only."""
    if declared is not None:
        if index == 0:
            line = _HAND_ID.sub(lambda m: declared.identifier("hand", m.group(0), hand), line)
            line = _TOURNAMENT_ID.sub(lambda m: declared.identifier("tournament", m.group(0), hand), line)
        line = _TABLE_LINE.sub(lambda m: m[1] + declared.table(m[2], hand) + m[3], line)
    if index == 0:
        line = _moment(line, declared.context.time_shift if declared else timedelta(0))
    return _name_slots(line, names)


def _line_kind(line: str, index: int) -> str:
    """A field name for a differing line, from a closed vocabulary."""
    kinds = (
        ("table", r"^Table '"),
        ("uncalled", r"^Uncalled bet "),
        ("pot_total", r"^Total pot "),
        ("board", r"^(?:Board \[|\*\*\* )"),
        ("dealt", r"^Dealt to "),
        ("summary_seat", r"^Seat \d+: (?!.* in chips)"),
        ("seat", r"^Seat \d+: "),
        ("collection", r" collected .* from | cashed out "),
        ("draw", r": (?:discards|stands pat)"),
        ("post", r": (?:posts|brings)"),
        ("action", r": (?:folds|checks|calls|bets|raises)"),
        ("showdown", r": (?:shows|mucks|doesn't show)"),
    )
    if index == 0:
        return "header"
    return next((kind for kind, pattern in kinds if re.search(pattern, line)), "other")


def _diff_lines(expected: list[str], found: list[str], source: list[str], out: _Collector, hand: int | None) -> None:
    for tag, start, _end, other_start, _other_end in SequenceMatcher(
        None, expected, found, autojunk=False
    ).get_opcodes():
        if tag == "equal":
            continue
        line = source[start] if tag != "insert" else found[other_start]
        sections = [match.group(1) for match in map(_SECTION.match, source[: start + 1]) if match]
        section = "start"
        if sections:
            section = sections[-1].lower().replace(" ", "_") if sections[-1] in _SECTIONS else "other"
        out.add("structure", hand, field=_line_kind(line, start), section=section, line=start)


# The two free-text values the contributor policy replaces with fixed words.
_CLUB_NAME = re.compile(r"\{[^{}]*\}(?= (?:Zoom )?(?:Tournament|TOURNAMENT) #)")
_TICKET_NAME = re.compile(r"( wins an? ').*(' ticket\s*)$")


def _declared_words(before: list[str], after: list[str]) -> list[str]:
    """The source lines with a fixed word wherever the copy carries that word.

    Only then: a copy that keeps the source text (developer fixture) compares
    unchanged, and one that replaces it with anything else still differs.
    """
    if after and "{Home Game}" in after[0]:
        before = [_CLUB_NAME.sub("{Home Game}", before[0]), *before[1:]]
    if any("'Prize' ticket" in line for line in after):
        before = [_TICKET_NAME.sub(r"\g<1>Prize\2", line) for line in before]
    return before


def _check_block(before: list[str], after: list[str], declared: _Declared, hand: int) -> None:
    before = _declared_words(before, after)
    seats = [(int(m[1]), m[2]) for m in map(_SEAT_LINE.match, before) if m]
    names: dict[str, int] = {}
    masked: dict[str, int] = {}
    for index, (_seat, name) in enumerate(seats):
        names[name] = index
        masked[declared.name(name, hand)] = index
    expected = [_canonical(line, i, names, declared, hand) for i, line in enumerate(before)]
    found = [_canonical(line, i, masked, None, hand) for i, line in enumerate(after)]
    _diff_lines(expected, found, before, declared.out, hand)


def _check_summary(before: list[str], after: list[str], declared: _Declared) -> None:
    """A tournament summary: ranking names, tournament id and dates; countries may go."""
    names: dict[str, int] = {}
    masked: dict[str, int] = {}
    for line in before:
        if match := _RANKING_LINE.match(line):
            index = names.setdefault(match[1], len(names))
            masked[declared.name(match[1])] = index
    shift = declared.context.time_shift

    def source(line: str) -> str:
        line = _TOURNAMENT_ID.sub(lambda m: declared.identifier("tournament", m.group(0)), line)
        return _RANKING_COUNTRY.sub(r"\1,", _name_slots(_moment(line, shift), names))

    def output(line: str) -> str:
        return _RANKING_COUNTRY.sub(r"\1,", _name_slots(_moment(line, timedelta(0)), masked))

    _diff_lines([source(line) for line in before], [output(line) for line in after], before, declared.out, None)


# Converter layer


def _amount(value: object) -> object:
    if isinstance(value, str):
        try:
            return Decimal(value.replace(",", ""))
        except ArithmeticError:
            return value
    return value


def _named(mapping: Mapping[str, Any], name: Callable[[str], str], convert: Callable = lambda v: v) -> list:
    """A per-player dict as sorted pairs: two names merged into one stay visible."""
    return sorted(((name(player), convert(value)) for player, value in mapping.items()), key=repr)


def _cards(value: Any) -> object:
    """Hole cards as stored: (open, closed), order kept."""
    return tuple(tuple(part) for part in value)


def _take(
    out: dict, hand: Any, code: str, field: str, attr: str, convert: Callable[[Any], object] = lambda v: v
) -> None:
    value = getattr(hand, attr, _MISSING)
    out[code, field] = value if value is _MISSING or value is None else convert(value)


def _projection(
    hand: Any, name: Callable[[str], str], ids: Callable[[str, str], str], table: Callable[[str], str]
) -> dict[tuple[str, str], object]:
    """Everything the converter read, keyed by (finding code, field)."""
    out: dict[tuple[str, str], object] = {}
    take = partial(_take, out, hand)

    def names(value: Any) -> list[str]:
        return sorted(name(player) for player in value)

    out["game", "class"] = type(hand).__name__
    # The skin suffix depends on the hero's name and the file's folder.
    take("game", "room", "sitename", lambda v: v.split(".")[0])
    for key in _GAME_KEYS:
        out["game", key] = hand.gametype.get(key, _MISSING)
    for attr in _GAME_ATTRS:
        take("game", attr, attr)
    take("identifier", "hand", "handid", lambda v: ids("hand", v))
    take("identifier", "tournament", "tourNo", lambda v: ids("tournament", v))
    take("identifier", "table", "tablename", table)
    take("seating", "seats", "players", lambda v: [(p[0], name(p[1]), _amount(p[2]), p[3], p[4]) for p in v])
    take("seating", "max_seats", "maxseats")
    take("seating", "button", "buttonpos", lambda v: int(v))
    take("seating", "sitting_out", "sitout", names)
    take("seating", "stacks_after", "stacks", lambda v: _named(v, name, _amount))
    take("hero", "hero", "hero", lambda v: name(v) if v else "")
    take("cards", "dealt", "dealt", names)
    take("cards", "shown", "shown", names)
    take("cards", "mucked", "mucked", names)
    take("cards", "showdown_strings", "showdownStrings", lambda v: _named(v, name))
    take("cards", "winning_hand", "winningHand", lambda v: _named(v, name, tuple))
    for street, cards in getattr(hand, "holecards", {}).items():
        out["cards", f"holecards.{street}"] = _named(cards, name, _cards)
    for street, cards in getattr(hand, "board", {}).items():
        out["board", f"board.{street}"] = list(cards)
    take("board", "shared_seventh", "sharedCard7")
    take("board", "shared_seventh_players", "sharedCard7Players", names)
    take("board", "run_it_times", "runItTimes")
    for street, discards in getattr(hand, "discards", {}).items():
        out["draw", f"discards.{street}"] = _named(discards, name, sorted)
    for street, actions in getattr(hand, "actions", {}).items():
        mapped = [(name(act[0]), *act[1:]) for act in actions]
        code = "blinds" if street == "BLINDSANTES" else "actions"
        out[code, f"actions.{street}"] = [act for act in mapped if act[1] not in _DRAW_EXCHANGES]
        out["draw", f"exchanges.{street}"] = [act for act in mapped if act[1] in _DRAW_EXCHANGES]
    take("actions", "folded", "folded", names)
    _project_money(out, hand, name, names)
    return out


def _project_money(
    out: dict[tuple[str, str], object], hand: Any, name: Callable[[str], str], names: Callable[[Any], list[str]]
) -> None:
    """Blinds, returns, pots, payouts and tournament results."""
    take = partial(_take, out, hand)

    def per_player(value: Any) -> list:
        return _named(value, name, _amount)

    take("blinds", "posted", "posted", lambda v: [(name(player), kind) for player, kind in v])
    take("blinds", "bomb_pot", "bombPot")
    take("blinds", "splash_pot", "splashPot")
    pot = getattr(hand, "pot", None)
    for code, field in (("blinds", "antes"), ("blinds", "common"), ("actions", "committed"), ("returns", "returned")):
        value: Any = getattr(pot, field, _MISSING)
        out[code, field] = value if value is _MISSING else per_player(value)
    out["blinds", "stp"] = getattr(pot, "stp", _MISSING)
    pots: Any = getattr(pot, "pots", _MISSING)
    out["payouts", "pots"] = pots if pots is _MISSING else [(value, names(players)) for value, players in pots]
    take("payouts", "collected", "collected", lambda v: [(name(p), _amount(a)) for p, a in v])
    take("payouts", "collectees", "collectees", per_player)
    for attr in ("totalcollected", "totalpot", "rake"):
        take("payouts", attr, attr)
    take("payouts", "cashed_out", "cashedOut")
    for field, attr in (("cash_out", "cashOutAmounts"), ("cash_out_fees", "cashOutFees"), ("splash", "splashWinnings")):
        take("payouts", field, attr, per_player)
    for field, attr in (
        ("ranks", "tourneyRanks"),
        ("winnings", "tourneyWinnings"),
        ("winnings_currency", "tourneyWinningsCurrency"),
        ("ko_counts", "koCounts"),
        ("ko_winnings", "koWinnings"),
        ("end_bounty", "endBounty"),
    ):
        take("results", field, attr, lambda v: _named(v, name))


def _missing_fields(hand: Any, hero_declared: bool) -> list[str]:
    """Fields without which a hand cannot be called verified."""
    gametype = getattr(hand, "gametype", None) or {}
    missing = [
        key for key in ("base", "category", "type", "limitType", "sb", "bb", "currency") if not gametype.get(key)
    ]
    required = ["handid", "tablename", "players", "actions", "collectees"]
    if gametype.get("type") == "tour":
        required += ["tourNo", "level"]
        if getattr(hand, "buyin", None) is None:
            missing.append("buyin")
    if gametype.get("base") != "stud":
        required.append("buttonpos")
    if not hero_declared:
        required.append("hero")
    missing += [attr for attr in required if not getattr(hand, attr, None)]
    if not isinstance(getattr(hand, "startTime", None), datetime):
        missing.append("startTime")
    missing += [attr for attr in ("totalpot", "rake") if getattr(hand, attr, None) is None]
    if len(getattr(hand, "players", None) or []) < 2:
        missing.append("players")
    if not any((getattr(hand, "actions", None) or {}).values()):
        missing.append("actions")
    return missing


def _missing_exchanges(hand: Any) -> list[tuple[str, int]]:
    """(street, seat) of each live player with no single discard or stand pat.

    A lost exchange must never read as a stand pat, even when the source itself
    lost it.
    """
    if hand.gametype.get("base") != "draw":
        return []
    actions = hand.actions
    live = {act[0] for street in ("BLINDSANTES", "DEAL") for act in actions.get(street, [])}
    seats = {player[1]: player[0] for player in hand.players}
    missing: list[tuple[str, int]] = []
    previous = "DEAL"
    for street in hand.holeStreets:
        if street == "DEAL":
            continue
        live -= {act[0] for act in actions.get(previous, []) if act[1] == "folds"}
        previous = street
        if hand.streets.get(street) is None or len(live) < 2:
            continue
        counts = Counter(act[0] for act in actions.get(street, []) if act[1] in _DRAW_EXCHANGES)
        missing += [(street, seats.get(player, 0)) for player in sorted(live, key=repr) if counts[player] != 1]
    return missing


def _wrong_hero(before: Any, after: Any, context: TransformContext) -> bool:
    """The declared hero plays this hand, and one side does not see them as hero.

    Comparing the sides alone would pass a hero lost, or misread, in both.
    """
    hero = context.identities.hero
    if hero is None or hero in before.sitout or hero not in {player[1] for player in before.players}:
        return False
    return before.hero != hero or after.hero != context.identities.aliases.get(hero)


def _check_hand(before: Any, after: Any, declared: _Declared, hand: int) -> None:
    out = declared.out
    hero_declared = declared.context.identities.hero is not None
    for side, value in (("source", before), ("output", after)):
        for field in _missing_fields(value, hero_declared):
            out.add("missing_field", hand, field=field, side=side)
        for street, seat in _missing_exchanges(value):
            out.add("exchange_missing", hand, street=street, seat=seat, side=side)

    if _wrong_hero(before, after, declared.context):
        out.add("hero", hand, field="declared_hero")

    expected = _projection(
        before,
        lambda real: declared.name(real, hand),
        lambda kind, value: declared.identifier(kind, value, hand),
        lambda value: declared.table(value, hand),
    )
    found = _projection(after, str, lambda _kind, value: value, str)
    for key in expected.keys() | found.keys():
        code, field = key
        left, right = expected.get(key, _MISSING), found.get(key, _MISSING)
        if left is _MISSING or right is _MISSING:
            # A street only one side knows still differs; an attribute neither has is a gap.
            out.add("missing_field" if left is right else code, hand, field=field)
        elif left != right:
            out.add(code, hand, field=field)

    # Exact times are compared on the written header. Here only gross drift: the
    # converter converts to UTC, so a shift across a clock change moves by an hour.
    if isinstance(before.startTime, datetime) and isinstance(after.startTime, datetime):
        drift = after.startTime - before.startTime - declared.context.time_shift
        if abs(drift) not in (timedelta(0), timedelta(hours=1)):
            out.add("time", hand, field="startTime")


def _pair(source_ids: list[str], output_ids: list[str], out: _Collector) -> list[tuple[int, int]]:
    """Match hands by identifier, and say which were lost, added or moved."""
    positions: dict[str, list[int]] = {}
    for index, value in enumerate(output_ids):
        positions.setdefault(value, []).append(index)
    pairs: list[tuple[int, int]] = []
    for index, value in enumerate(source_ids):
        if positions.get(value):
            pairs.append((index, positions[value].pop(0)))
        else:
            out.add("hand_missing", index)
    for index in sorted(i for left in positions.values() for i in left):
        out.add("hand_duplicated" if output_ids[index] in source_ids else "hand_added", index)
    if len(source_ids) != len(output_ids):
        out.add("hand_count", expected=len(source_ids), found=len(output_ids))
    elif source_ids != output_ids and Counter(source_ids) == Counter(output_ids):
        out.add("hand_order")
    return pairs


def _objects(hands: Sequence[Any], raw_ids: list[str], side: str, out: _Collector) -> dict[str, list[Any]]:
    """The converter's hands by identifier, after proving it read every one, in order."""
    read = [str(getattr(hand, "handid", "")) for hand in hands]
    if len(read) != len(raw_ids):
        out.add("partial_parse", side=side, expected=len(raw_ids), found=len(read))
    elif read != raw_ids:
        out.add("parse_order", side=side)
    by_id: dict[str, list[Any]] = {}
    for hand_id, hand in zip(read, hands, strict=True):
        by_id.setdefault(hand_id, []).append(hand)
    return by_id


def _verify(
    before_hands: Sequence[Any], after_hands: Sequence[Any], before_text: str, after_text: str, declared: _Declared
) -> None:
    out = declared.out
    _check_maps(declared.context, out)
    before, after = _declared_headings(_lines(before_text), declared), _lines(after_text)
    before_preamble, before_blocks = _blocks(before)
    after_preamble, after_blocks = _blocks(after)

    if not before_blocks:
        # Only a tournament summary may hold no hand: never a transcript nobody read.
        played = any(line.startswith("*** ") or _SEAT_LINE.match(line) for line in before + after)
        if played or before_hands or after_hands or after_blocks or not any(map(_SUMMARY_TITLE.match, before)):
            out.add("unsupported_format" if before or before_hands else "no_hands")
            return
        _check_summary(before, after, declared)
        return

    _diff_lines(
        [_canonical(line, 1, {}, declared, None) for line in before_preamble],
        after_preamble,
        before_preamble,
        out,
        None,
    )
    source_ids = [_hand_id(block) for block in before_blocks]
    output_ids = [_hand_id(block) for block in after_blocks]
    if len(set(source_ids)) != len(source_ids):
        out.add("duplicate_hand", warning=True)
    before_objects = _objects(before_hands, source_ids, "source", out)
    after_objects = _objects(after_hands, output_ids, "output", out)

    expected_ids = [declared.identifier("hand", value, index) for index, value in enumerate(source_ids)]
    for source_index, output_index in _pair(expected_ids, output_ids, out):
        _check_block(before_blocks[source_index], after_blocks[output_index], declared, source_index)
        left = before_objects.get(source_ids[source_index])
        right = after_objects.get(output_ids[output_index])
        if left and right:
            _check_hand(left.pop(0), right.pop(0), declared, source_index)


def verify_file(
    before_hands: Sequence[Any],
    after_hands: Sequence[Any],
    context: TransformContext,
    *,
    before_text: str,
    after_text: str,
    file_ordinal: int,
) -> list[Finding]:
    """Every way the copy of one file differs from its source beyond ``context``.

    ``before_hands``/``after_hands`` are the converter's ``Hand`` objects for
    exactly the hands written in ``before_text``/``after_text``. Every player and
    every hand and tournament identifier of the source must be in ``context``,
    mapped to itself if it is meant to stay. An empty list means verified.
    """
    out = _Collector(file_ordinal)
    try:
        _verify(before_hands, after_hands, before_text, after_text, _Declared(context, out))
    except Exception as error:  # noqa: BLE001 - a check that cannot finish must block, without quoting the file
        log.error("integrity check of file %d failed: %s", file_ordinal, type(error).__name__)  # noqa: TRY400
        out.add("check_failed")
    return out.findings()


def verify_batch(
    files: Sequence[FileCheck], context: TransformContext, *, require_summary_match: bool = True
) -> list[Finding]:
    """Cross-file checks only; call ``verify_file`` for each file as well.

    A tournament summary must belong to hands of the same batch, before and
    after (a blocker for a contributor, a warning otherwise). A hand written in
    two files is reported.
    """
    parsed = []
    for _before_hands, _after_hands, before_text, after_text, ordinal in files:
        before, after = _lines(before_text), _lines(after_text)
        parsed.append((ordinal, before, after, _blocks(before)[1], _blocks(after)[1]))

    def tournaments(lines: list[str]) -> set[str]:
        return {value for line in lines for value in _TOURNAMENT_ID.findall(line)}

    source_played = {t for p in parsed for block in p[3] for t in tournaments(block[:1])}
    output_played = {t for p in parsed for block in p[4] for t in tournaments(block[:1])}
    findings: list[Finding] = []
    seen: set[str] = set()
    registry = context.ids.tables.get("tournament", {})
    for ordinal, before, after, before_blocks, _after_blocks in parsed:
        out = _Collector(ordinal)
        ids = {_hand_id(block) for block in before_blocks}
        if ids & seen:
            out.add("duplicate_hand", warning=True)
        seen |= ids
        if not before_blocks and any(map(_SUMMARY_TITLE.match, before)):
            source = tournaments(before)
            linked = (
                source
                and source <= source_played
                and tournaments(after) == {registry.get(value) for value in source} <= output_played
            )
            if not linked:
                out.add("summary_unmatched", warning=not require_summary_match)
        findings += out.findings()
    return findings
