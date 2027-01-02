"""Import Poker Hand History (PHH) files as an external hand-history format (#381).

PHH (https://phh.readthedocs.io) is a TOML interchange format for poker hands, the one
public datasets and PokerKit use. Here it is an *input* format: a PHH hand is turned into
fpdb's own model -- ``HoldemOmahaHand``, ``StudHand`` or ``DrawHand`` -- by the same
``Hand.add*`` calls a room parser makes, then stored by the pipeline every other hand goes
through. PHH does not replace that model and no room parser is involved.

What this module will not do is guess. A variant with no lossless fpdb counterpart, an
action that breaks the betting order, a showdown that names no winner: each is refused with
a :class:`PHHImportError` naming the file, the hand and the reason, and the hand is counted
rather than stored with invented values.

Hands are stored under a ``PHH`` data-source site: the database needs a site for every hand
and player, and a dataset is not a poker room, so it gets none of a room's configuration --
no hand-history parser, no ``supported_sites`` entry, no HUD.

The PHH <-> fpdb matrix and the conventions are documented in ``docs/phh-import.md``.
"""

from __future__ import annotations

import datetime
import enum
import hashlib
import logging
import math
import os
import re
import time
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final

from fpdb_3_legacy.Exceptions import FpdbHandDuplicate, FpdbHandPartial, FpdbParseError

log = logging.getLogger("phh_import")

#: The extensions of one hand (``.phh``) and of several (``.phhs``, numbered TOML tables).
PHH_EXTENSIONS: Final = (".phh", ".phhs")
#: The data-source site PHH hands are stored under.
PHH_SITE_NAME: Final = "PHH"
PHH_SITE_CODE: Final = "PH"
PHH_SITE_ID: Final = 150


@dataclass(frozen=True)
class PHHGameMapping:
    """One PHH variant and the fpdb game it is stored as."""

    variant: str
    name: str
    base: str
    category: str
    limit_type: str
    lossless: bool


@dataclass(frozen=True)
class PHHTournamentContext:
    """Explicit event identity; buy-in and fee are in currency units, converted to fpdb cents."""

    number: str
    buyin: Decimal
    fee: Decimal
    currency: str
    name: str | None = None


#: Every PHH variant, mapped explicitly. All eleven have an fpdb game that holds them
#: without loss; anything else is refused by :func:`mapping_for`.
GAMES: Final = {
    "FT": PHHGameMapping("FT", "Fixed-limit Texas hold 'em", "hold", "holdem", "fl", True),
    "NT": PHHGameMapping("NT", "No-limit Texas hold 'em", "hold", "holdem", "nl", True),
    "NS": PHHGameMapping("NS", "No-limit short-deck hold 'em", "hold", "6_holdem", "nl", True),
    "PO": PHHGameMapping("PO", "Pot-limit Omaha hold 'em", "hold", "omahahi", "pl", True),
    "FO/8": PHHGameMapping("FO/8", "Fixed-limit Omaha hold 'em hi/lo", "hold", "omahahilo", "fl", True),
    "F7S": PHHGameMapping("F7S", "Fixed-limit seven card stud", "stud", "studhi", "fl", True),
    "F7S/8": PHHGameMapping("F7S/8", "Fixed-limit seven card stud hi/lo", "stud", "studhilo", "fl", True),
    "FR": PHHGameMapping("FR", "Fixed-limit razz", "stud", "razz", "fl", True),
    "N2L1D": PHHGameMapping("N2L1D", "No-limit 2-7 lowball single draw", "draw", "27_1draw", "nl", True),
    "F2L3D": PHHGameMapping("F2L3D", "Fixed-limit 2-7 lowball triple draw", "draw", "27_3draw", "fl", True),
    "FB": PHHGameMapping("FB", "Fixed-limit badugi", "draw", "badugi", "fl", True),
}

#: The fields every PHH hand needs, per family, then per limit (PHH's required-field table):
#: no and pot limit size their bets from ``min_bet``, fixed limit from the two bet sizes.
_REQUIRED: Final = {
    "hold": ("antes", "blinds_or_straddles", "starting_stacks", "actions"),
    "draw": ("antes", "blinds_or_straddles", "starting_stacks", "actions"),
    "stud": ("antes", "bring_in", "starting_stacks", "actions"),
}
_REQUIRED_BY_LIMIT: Final = {"nl": ("min_bet",), "pl": ("min_bet",), "fl": ("small_bet", "big_bet")}

#: What a family or a limit must *not* carry. PHH's rules are as explicit about the fields a
#: variant cannot have as about the ones it needs: "the usage of bring-ins is mutually
#: exclusive with blinds or straddles ... both must never be defined together", ``min_bet``
#: "must never be specified in fixed-limit games", and ``small_bet`` and ``big_bet`` are "not
#: a feature of pot-limit or no-limit games". Nothing reads the wrong one -- stud ignores
#: blinds, the other families ignore ``min_bet`` and the bet sizes -- so a hand carrying both
#: used to be imported with the forbidden field dropped in silence, and is refused instead.
_FORBIDDEN_BY_FAMILY: Final = {
    "hold": ("bring_in",),
    "draw": ("bring_in",),
    "stud": ("blinds_or_straddles",),
}
_FORBIDDEN_BY_LIMIT: Final = {
    "nl": ("small_bet", "big_bet"),
    "pl": ("small_bet", "big_bet"),
    "fl": ("min_bet",),
}

_STREETS: Final = {
    "hold": ("PREFLOP", "FLOP", "TURN", "RIVER"),
    "stud": ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"),
}
_DRAW_STREETS: Final = {
    "27_1draw": ("DEAL", "DRAWONE"),
    "27_3draw": ("DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE"),
    "badugi": ("DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE"),
}
#: How many cards a hand starts with, for the games whose hand is dealt at once.
_HAND_SIZES: Final = {
    "holdem": 2,
    "6_holdem": 2,
    "omahahi": 4,
    "omahahilo": 4,
    "27_1draw": 5,
    "27_3draw": 5,
    "badugi": 4,
}
#: How many board cards each hold'em street deals.
_BOARD_SIZES: Final = {"FLOP": 3, "TURN": 1, "RIVER": 1}
#: How many cards the deck holds. Only the draw games discard, and PHH's one short deck (36
#: cards, ``6_holdem``) is a hold'em variant, which never does: the discards a reshuffle
#: brings back are always from the 52-card deck.
_DECK_SIZE: Final = 52

#: A known card, or ``??`` for one that is not: PHH has no half-known card ("A?", "?s").
_CARD_RE: Final = re.compile(r"[2-9TJQKA][cdhs]|\?\?")
_CENT: Final = Decimal("0.01")
#: How much of a player's name fpdb stores (``Players.name``).
_NAME_LIMIT: Final = 32
#: PHH's currency: an ISO 4217 code -- one in use, or withdrawn since 1999 (the euro's
#: predecessors and other recent replacements), for older datasets.
_ISO_4217: Final = frozenset(
    """
        AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD
        BTN BWP BYN BZD CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUC CUP CVE CZK DJF DKK DOP
        DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR
        IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD
        MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB
        PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD
        SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS
        VED VES VND VUV WST XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XTS XUA
        XXX YER ZAR ZMW ZWG ZWL
        ATS BEF BYR CYP DEM EEK ESP FIM FRF GRD HRK IEP ITL LTL LUF LVL MRO MTL NLG PTE SIT SKK
        STD VEF ZMK
    """.split()
)
_ACTION_RE: Final = re.compile(
    r"^(?:(?P<dealer>d)\s+(?P<deal>dh|db)(?:\s+(?P<target>p\d+))?\s+(?P<cards>\S+)|"
    r"(?P<player>p\d+)\s+(?P<move>pb|cbr|cc|f|sd|sm)(?:\s+(?P<arg>\S+))?)$"
)
#: A top-level table, one hand of a ``.phhs``: a quoted key (its dots are literal) or a
#: bare one. A dotted key (``[1.notes]``) is a sub-table of the hand it follows.
_TABLE_HEADER_RE: Final = re.compile(
    r"^\[\s*(?:\"(?P<basic>(?:[^\"\\]|\\.)*)\"|'(?P<literal>[^']*)'|(?P<bare>[A-Za-z0-9_-]+))\s*\]\s*(?:#.*)?$"
)
#: The escapes a basic key may carry, as TOML defines them: the seven short ones and the two
#: ``\u``/``\U`` code-point forms. Nothing else is an escape.
_BASIC_ESCAPES: Final = {
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "f": "\f",
    "r": "\r",
    '"': '"',
    "\\": "\\",
}


def _basic_key(text: str) -> str:
    r"""The name a basic quoted header declares, as TOML reads it: ``["\u0031"]`` is ``[1]``.

    TOML decodes a basic string's escapes before it compares keys, so ``[1]`` and ``["\u0031"]``
    are one declaration to it and it refuses the second. Read raw they are two names, and both
    sections would be stored -- the hand number is a hash of the section's content, so two
    sections that differ are two hands to fpdb, and the file would count as a clean import.
    An escape TOML does not define is left as it stands: the document is not valid TOML either
    way, and no name is invented from it.
    """
    out: list[str] = []
    index = 0
    while index < len(text):
        if text[index] != "\\":
            out.append(text[index])
            index += 1
            continue
        escape = text[index + 1 : index + 2]
        if escape in _BASIC_ESCAPES:
            out.append(_BASIC_ESCAPES[escape])
            index += 2
            continue
        width = 8 if escape == "U" else 4
        code = text[index + 2 : index + 2 + width]
        if escape in ("u", "U") and len(code) == width:
            try:
                out.append(chr(int(code, 16)))
            except ValueError:
                pass
            else:
                index += 2 + width
                continue
        out.append("\\")  # not an escape TOML knows: the backslash stands as itself
        index += 1
    return "".join(out)


# -- errors and results -----------------------------------------------------------------


class PHHImportError(ValueError):
    """A PHH hand that cannot be imported reliably.

    ``kind`` is ``"unsupported"`` for a variant or structure fpdb cannot hold without loss,
    ``"malformed"`` for a hand that breaks the format or the betting rules, ``"partial"``
    for a history that stops before the hand is over. An import also records under
    ``"internal"`` the hands it lost to a failure of its own; nothing raises that one.
    """

    def __init__(self, kind: str, message: str, *, source: str = "", hand: str = "") -> None:
        where = ", ".join(part for part in (source, f"hand {hand}" if hand else "") if part)
        super().__init__(f"{where}: {message}" if where else message)
        self.kind = kind
        self.reason = message
        self.source = source
        self.hand = hand


UNSUPPORTED: Final = "unsupported"
MALFORMED: Final = "malformed"
#: A history that stops before the hand ends, as PHH allows: counted, never stored, since
#: a hand with no result would bend every statistic it reached.
PARTIAL: Final = "partial"
#: A hand fpdb or its database failed on: nothing says its source is at fault (#1536).
INTERNAL: Final = "internal"


class ValidationOutcome(enum.StrEnum):
    """Whether an action is established, contradicted, or cannot be checked from PHH."""

    VALID = "VALID"
    INVALID = "INVALID"
    UNVERIFIABLE = "UNVERIFIABLE"


@dataclass
class PHHImportResult:
    """What an import found and did."""

    discovered: int = 0
    imported: int = 0
    duplicates: int = 0
    unsupported: int = 0
    malformed: int = 0
    partial: int = 0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    accepted_with_warnings: int = 0
    internal: int = 0

    def add_failure(self, error: PHHImportError) -> None:
        if error.kind == UNSUPPORTED:
            self.unsupported += 1
        elif error.kind == PARTIAL:
            self.partial += 1
        elif error.kind == INTERNAL:
            self.internal += 1
        else:
            self.malformed += 1
        self.errors.append(str(error))

    def summary(self) -> str:
        internal = f"{self.internal} failed in fpdb or its database, " if self.internal else ""
        return (
            f"PHH: {self.discovered} hands found, {self.imported} imported, {self.duplicates} duplicates, "
            f"{self.partial} partial, {self.unsupported} unsupported, {self.malformed} malformed, "
            f"{internal}in {self.seconds:.1f}s"
        )


#: MySQL's unique index on Files.file covers its first 255 characters only.
_FILE_NAME_LIMIT: Final = 255


def phh_file_name(path: str | Path) -> str:
    """A PHH file's name in the Files table: ``PHH/`` and its whole path.

    Files rows are found by name, and a room file's is its extensionless basename: a path
    (``/`` in it) can be neither that, nor another directory's ``1.phh``. Past what MySQL
    indexes, a hash of the path comes first, so that the indexed part still tells it apart.
    """
    full = os.path.abspath(path)
    name = f"{PHH_SITE_NAME}/{full}"
    if len(name) <= _FILE_NAME_LIMIT:
        return name
    digest = hashlib.blake2b(full.encode("utf-8"), digest_size=16).hexdigest()
    return f"{PHH_SITE_NAME}/{digest}/{os.path.basename(full)}"[:_FILE_NAME_LIMIT]


def is_phh_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in PHH_EXTENSIONS


def mapping_for(variant: Any, *, source: str = "", hand: str = "") -> PHHGameMapping:
    """The fpdb game of a PHH variant; anything not in :data:`GAMES` is refused.

    A variant of another type is a broken hand, not a game fpdb cannot hold: PHH gives
    ``variant`` as a string, so ``variant = true`` is malformed rather than unsupported.
    """
    if not isinstance(variant, str):
        msg = f"variant {variant!r} is not a string"
        raise PHHImportError(MALFORMED, msg, source=source, hand=hand)
    mapping = GAMES.get(variant)
    if mapping is None:
        known = ", ".join(GAMES)
        msg = f"variant {variant!r} has no fpdb mapping (supported: {known})"
        raise PHHImportError(UNSUPPORTED, msg, source=source, hand=hand)
    if not mapping.lossless:  # pragma: no cover - every mapped variant is lossless today
        raise PHHImportError(UNSUPPORTED, f"variant {variant!r} would be stored with loss", source=source, hand=hand)
    return mapping


# -- reading ----------------------------------------------------------------------------


@dataclass(frozen=True)
class PHHDocument:
    """One hand as read from a file, before it is interpreted."""

    source: str
    label: str  # the table name in a .phhs, the file name for a .phh
    line: int
    data: Mapping[str, Any]

    @property
    def where(self) -> str:
        return f"{self.source}:{self.line}"


def _parse_toml(text: str, source: str, line: int, label: str) -> dict[str, Any]:
    try:
        document: dict[str, Any] = tomllib.loads(text)
        return document
    except tomllib.TOMLDecodeError as error:
        raise PHHImportError(MALFORMED, f"not valid TOML ({error})", source=f"{source}:{line}", hand=label) from None


def iter_documents(path: str | Path) -> Iterator[PHHDocument | PHHImportError]:
    """Every hand of a PHH file, one at a time.

    A ``.phhs`` file is read line by line and cut at its top-level ``[name]`` tables, so a
    large dataset is never held in memory whole. A hand whose TOML does not parse is yielded
    as the :class:`PHHImportError` it raised, in its place, so the hands after it still come.
    """
    path = Path(path)
    if path.suffix.lower() == ".phhs":
        yield from _iter_tables(path)
        return
    source = str(path)
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        yield PHHImportError(MALFORMED, f"not UTF-8 (byte {error.start})", source=source, hand=path.name)
        return
    try:
        yield PHHDocument(source, path.name, 1, _parse_toml(text, source, 1, path.name))
    except PHHImportError as error:
        yield error


def _document(source: str, label: str, start: int, lines: list[str]) -> PHHDocument | PHHImportError:
    """One hand of a ``.phhs``: its table, parsed with its header so its sub-tables stay in it."""
    try:
        parsed = _parse_toml("".join(lines), source, start, label)
    except PHHImportError as error:
        return error
    if len(parsed) != 1:
        # A table that belongs to none of the hands, such as ``[2.notes]`` under ``[1]``.
        others = ", ".join(repr(key) for key in list(parsed)[1:])
        return PHHImportError(MALFORMED, f"tables of another hand: {others}", source=f"{source}:{start}", hand=label)
    ((key, data),) = parsed.items()
    return PHHDocument(source, key, start, data)


def _toml_state(line: str, open_string: str | None, depth: int) -> tuple[str | None, int]:
    """What is still open at the end of *line*: a multiline string (``\"\"\"`` or ``'''``),
    and how many arrays and inline tables.

    Single-line strings and comments are skipped so that their quotes and brackets open
    nothing; a table header opens and closes its brackets on its own line.
    """
    index = 0
    while index < len(line):
        if open_string is not None:
            index, open_string = _multiline_end(line, index, open_string)
            continue
        char = line[index]
        if char == "#":
            break
        if line.startswith(('"""', "'''"), index):
            open_string = line[index : index + 3]
            index += 3
            continue
        if char in "\"'":
            index += 1
            while index < len(line) and line[index] != char:
                index += 2 if char == '"' and line[index] == "\\" else 1
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth = max(depth - 1, 0)
        index += 1
    return open_string, depth


def _multiline_end(line: str, index: int, open_string: str) -> tuple[int, str | None]:
    """Where the multiline string open at *index* ends on *line* -- or the line's end."""
    while index < len(line):
        if open_string == '"""' and line[index] == "\\":
            index += 2  # an escaped character, a quote included
        elif line.startswith(open_string, index):
            index += 3
            # Up to two quotes more belong to the string: '""""' ends it with one quote.
            while index < len(line) and line[index] == open_string[0]:
                index += 1
            return index, None
        else:
            index += 1
    return index, open_string


def _iter_tables(path: Path) -> Iterator[PHHDocument | PHHImportError]:
    """The hands of a ``.phhs`` file: one top-level TOML table each, read as they come."""
    undecodable: set[int] = set()
    with path.open("rb") as handle:
        yield from _split_tables(str(path), _decoded(handle, undecodable), undecodable)


def _decoded(handle: Iterable[bytes], undecodable: set[int]) -> Iterator[tuple[int, str]]:
    """The numbered lines of a UTF-8 file, decoded one by one: a line that is not UTF-8 is
    noted in *undecodable* (its hand is then malformed) and read past, not fatal to the file."""
    for number, raw in enumerate(handle, start=1):
        try:
            yield number, raw.decode("utf-8")
        except UnicodeDecodeError:
            undecodable.add(number)
            yield number, raw.decode("utf-8", "replace")


def _split_tables(
    source: str, numbered: Iterable[tuple[int, str]], undecodable: set[int]
) -> Iterator[PHHDocument | PHHImportError]:
    r"""Cut numbered lines at their top-level ``[name]`` headers: one hand each.

    A name the file declares twice is not a second hand. TOML refuses a repeated table --
    "Cannot declare ('1',) twice" -- and read as two hands both would be stored: the hand
    number is a hash of the section's content, so two sections that differ are two hands to
    fpdb, and the file would count as a clean import. The hand the name first declared stands
    as it is; the repetition is what the document cannot say. The names declared so far are
    kept to see this, a few bytes per hand against hands that are read one at a time. A name
    is the one TOML reads, its escapes decoded, so ``[1]`` and ``["\u0031"]`` are one name.
    """
    label: str | None = None
    seen: set[str] = set()
    duplicate = False
    start = 1
    lines: list[str] = []
    suspects: list[int] = []
    preamble_reported = False
    open_string: str | None = None
    depth = 0
    for number, raw in numbered:
        stripped = raw.strip()
        # A line of a multiline string ("[second]" in a note) or of an array ("_x = [" then
        # "[1]") is a value, never a header: only the document's top level has headers.
        inside = open_string is not None or depth > 0
        open_string, depth = _toml_state(raw, open_string, depth)
        header = _TABLE_HEADER_RE.match(stripped) if stripped[:1] == "[" else None
        if header is not None and not inside:
            if label is not None:
                yield from _hand(source, label, start, lines, suspects, undecodable, duplicate)
            key = next(key for key in header.group("basic", "literal", "bare") if key is not None)
            # The key as TOML reads it, so that [1], ["1"], ["\u0031"] and [ 1 ] are one name.
            # Only a basic key has escapes: a literal key's backslash is itself.
            label = _basic_key(key) if header.group("basic") is not None else key
            start, lines, suspects = number, [raw], []
            duplicate = label in seen
            seen.add(label)
        elif label is not None:
            if header is not None:
                suspects.append(len(lines))  # a hand of its own if the value around it never closes
            lines.append(raw)
        elif stripped and not stripped.startswith("#") and not preamble_reported:
            # A .phhs holds hands only in [name] tables; what comes before belongs to none.
            preamble_reported = True
            yield PHHImportError(MALFORMED, "content before the first [hand] table", source=f"{source}:{number}")
        if open_string is None and depth == 0:
            # Nothing is open any more, so a header-looking line seen inside a value has been
            # read for what it is -- text -- and is no hand of its own. Only a value still open
            # at the end of the hand swallowed the tables after it; keeping a resolved suspect
            # would cut a hand at a line that closed, inventing hands out of its text.
            suspects.clear()
    if label is not None:
        yield from _hand(source, label, start, lines, suspects, undecodable, duplicate)


def _hand(
    source: str,
    label: str,
    start: int,
    lines: list[str],
    suspects: list[int],
    undecodable: set[int],
    duplicate: bool,
) -> Iterator[PHHDocument | PHHImportError]:
    """One hand's table -- or, for a name the file has already declared, the error that stands
    in its place. TOML refuses the repetition, so the section is not read as a hand at all."""
    if duplicate:
        yield PHHImportError(
            MALFORMED, f"the table [{label}] is declared twice", source=f"{source}:{start}", hand=label
        )
        return
    yield from _documents(source, label, start, lines, suspects, undecodable)


def _documents(
    source: str, label: str, start: int, lines: list[str], suspects: list[int], undecodable: set[int]
) -> Iterator[PHHDocument | PHHImportError]:
    """One hand's table -- or, when a value it leaves open swallowed the hands after it, the
    malformed hand and then those hands, cut again from the first header inside that value.
    A line of it that is not UTF-8 makes the hand malformed.

    That re-split starts its own reckoning of declared names: a line a value swallowed is text
    rather than a declaration, and the hand that swallowed it is already reported malformed.
    """
    document: PHHDocument | PHHImportError
    if bad := sorted(number for number in undecodable if start <= number < start + len(lines)):
        document = PHHImportError(MALFORMED, f"line {bad[0]} is not UTF-8", source=f"{source}:{start}", hand=label)
    else:
        document = _document(source, label, start, lines)
    if not isinstance(document, PHHImportError) or document.kind != MALFORMED or not suspects:
        yield document
        return
    # Undecodable or not, a value left open may have swallowed the hands after it.
    cut = suspects[0]
    yield from _documents(source, label, start, lines[:cut], [], undecodable)
    yield from _split_tables(source, enumerate(lines[cut:], start=start + cut), undecodable)


# -- interpreting -----------------------------------------------------------------------


def _amount(value: Any, what: str, fail: Any, *, text: bool = False) -> Decimal:
    """*value* as an amount: a TOML integer or float -- or, with *text*, an action's number."""
    if isinstance(value, bool) or value is None or (isinstance(value, str) and not text):
        # PHH's amounts are TOML numbers: "100", a string, is not one.
        raise fail(f"{what} is not a number: {value!r}")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise fail(f"{what} is not a number: {value!r}") from None
    if not amount.is_finite() or amount < 0:
        raise fail(f"{what} must be a finite non-negative number, not {value!r}")
    try:
        cents = amount.quantize(_CENT, rounding=ROUND_DOWN)
    except InvalidOperation:  # more digits than a Decimal computes with
        raise fail(f"{what} is out of range: {value!r}") from None
    if amount != cents:
        # fpdb stores every amount in hundredths: a finer one would be truncated silently.
        raise fail(f"{what} is {value!r}: fpdb stores amounts to two decimal places", UNSUPPORTED)
    return amount


def _cards(text: str, fail: Any) -> list[str]:
    """``AsKh??`` -> ``['As', 'Kh', '0x']``; ``-`` (unknown, at showdown) -> ``[]``."""
    if text == "-":
        return []
    cards = [text[i : i + 2] for i in range(0, len(text), 2)]
    if len(text) % 2 or any(_CARD_RE.fullmatch(card) is None for card in cards):
        raise fail(f"{text!r} is not a list of cards")
    return ["0x" if "?" in card else card for card in cards]


def _any_known(cards: Sequence[str]) -> bool:
    return any(card != "0x" for card in cards)


def _known(cards: Sequence[str]) -> bool:
    return bool(cards) and all(card != "0x" for card in cards)


def _typed(value: Any) -> str:
    """*value* written with its TOML type at every leaf, so no two types are written alike.

    ``json.dumps(..., default=str)`` wrote a date, a time and a datetime as their own text --
    which is also what a *string* of that text writes -- so ``_hero = 1970-01-01`` and
    ``_hero = "1970-01-01"`` came out as one number, and a hand corrected from one to the other
    kept its number and was skipped as a duplicate of itself. The type name is written before
    every leaf here, and a string's leaf is written with ``repr`` -- quoted and escaped -- so a
    value of one type cannot be spelled like a value of another, not even by an inline table.
    """
    if isinstance(value, dict):
        return "{" + ",".join(f"{_typed(key)}={_typed(item)}" for key, item in sorted(value.items())) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_typed(item) for item in value) + "]"
    return f"{type(value).__name__}:{value!r}"


def hand_number(data: Mapping[str, Any], occurrence: str = "") -> int:
    """A stable number for a hand: a hash of its content and *occurrence* (its file name and
    table), so the same hand imported again is a duplicate.

    The hand's own ``hand`` field is not used alone: two datasets that both number their
    hands from 1 would otherwise be taken for each other's duplicates. Content alone is not
    enough either: an anonymised dataset may hold two hands that read alike (unknown cards,
    the same folds) at two tables of one file. The content is written with the TOML type of
    every value (``_typed``), so two hands that differ in the type of one field -- a date and
    the string that spells it -- are two hands, not one.
    """
    canonical = _typed({"hand": dict(data), "place": occurrence})
    digest = hashlib.blake2b(canonical.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") >> 2  # 62 bits: positive in every BIGINT


def _start_time(data: Mapping[str, Any], fail: Any) -> datetime.datetime:
    """The hand's start in UTC (naive, as fpdb stores it); the epoch when PHH gives no year."""
    year, month, day = data.get("year"), data.get("month"), data.get("day")
    moment = data.get("time")
    dated = any(part is not None for part in (year, month, day, moment))
    # PHH's fields are optional one by one (its own example gives only the year): each one
    # given is kept, each one missing is the epoch's (1970, January, the 1st, 00:00).
    year, month, day = (part if part is not None else default for part, default in ((year, 1970), (month, 1), (day, 1)))
    clock = moment if isinstance(moment, datetime.time) else datetime.time(0, 0)
    try:
        local = datetime.datetime.combine(datetime.date(year, month, day), clock.replace(tzinfo=None))
    except (ValueError, OverflowError):
        raise fail(f"{year}-{month}-{day} is not a date") from None
    try:
        start = _in_utc(local, data, fail)
    except OverflowError:  # the first or last day of the calendar, in a zone off UTC
        raise fail(f"{year}-{month}-{day} is out of range in UTC") from None
    # A hand that gives no date and no time starts at the epoch, whatever its zone: the epoch
    # shifted into the hand's zone is a time the hand never gave. Its zone and abbreviation are
    # still the hand's, and _in_utc above is what refuses them when they do not hold together
    # -- a zone that does not exist, an abbreviation that is not the zone's, or one with no zone
    # to read it in -- so leaving out the date is not a way past the checks a dated hand meets.
    return start if dated else datetime.datetime(1970, 1, 1)


#: The TOML type PHH gives each field it defines. Every one of them is checked when present,
#: whether or not fpdb reads it for this game: a value of another type is a specification
#: violation, and one fpdb coerced -- ``str(table)`` as a label, a truthy string as a trimmed
#: ante -- is a plausible but wrong value stored for good. A field PHH does not define is its
#: user-defined space (``_hero``, a note) and is left alone. ``variant`` is absent here: it is
#: resolved into a mapping before a hand is built, and :func:`mapping_for` checks its type there.
_FIELD_TYPES: Final[dict[str, str]] = {
    "author": "string",
    "event": "string",
    "url": "string",
    "venue": "string",
    "address": "string",
    "city": "string",
    "region": "string",
    "postal_code": "string",
    "country": "string",
    "currency": "string",
    "currency_symbol": "string",
    "time_zone": "string",
    "time_zone_abbreviation": "string",
    "level": "integer",
    "seat_count": "integer",
    "year": "integer",
    "month": "integer",
    "day": "integer",
    "hand": "string or integer",
    "table": "string or integer",
    "min_bet": "number",
    "small_bet": "number",
    "big_bet": "number",
    "bring_in": "number",
    "time_limit": "number",
    "ante_trimming_status": "boolean",
    "time": "local time",
    "actions": "actions",
    "players": "names",
    "seats": "seats",
    "antes": "list",
    "blinds_or_straddles": "list",
    "starting_stacks": "stacks",
    "winnings": "list",
    "finishing_stacks": "list",
    "time_banks": "list",
}

#: The PHH fields that carry one value per player, each specified as an array "of length equal
#: to the number of players". The length is checked where the player count becomes known, not
#: where the value is read: an array nothing reads (``time_banks``) or one a branch skips
#: (``finishing_stacks`` beside ``winnings``) would otherwise carry the wrong number of entries
#: past every check, and a malformed hand -- counted as an error, and so kept out of the
#: archive -- would be imported as a good one. ``starting_stacks`` is what the count is read
#: from, and ``players`` and ``seats`` are checked by :meth:`_Builder._seats`, where the message
#: can name the pair that disagree.
_PER_PLAYER_ARRAYS: Final = ("antes", "blinds_or_straddles", "winnings", "finishing_stacks", "time_banks")


def _is_number(value: Any) -> bool:
    """A TOML number: an integer or a float, a boolean excluded (``true`` is not 1)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_numbers(value: Any) -> bool:
    """A list of numbers -- every entry, whether or not anything goes on to read the list."""
    return isinstance(value, list) and all(_is_number(entry) for entry in value)


def _is_stacks(value: Any) -> bool:
    """A list of stacks: numbers, an unknown one being ``null`` or ``inf`` as PHH writes it."""
    return isinstance(value, list) and all(entry is None or _is_number(entry) for entry in value)


def _numbers_problem(key: str, value: Any) -> str:
    """The first entry that is not a number, named as its reader names it (``antes[0]``)."""
    if not isinstance(value, list):
        return f"{key} must be a list, not {value!r}"
    for index, entry in enumerate(value):
        if not _is_number(entry):
            return f"{key}[{index}] is not a number: {entry!r}"
    return f"{key} must be a list of numbers, not {value!r}"


def _stacks_problem(key: str, value: Any) -> str:
    """The same for a list of stacks, where ``null`` and ``inf`` are the unknown ones."""
    if not isinstance(value, list):
        return f"{key} must be a list, not {value!r}"
    for index, entry in enumerate(value):
        if entry is not None and not _is_number(entry):
            return f"{key}[{index}] is not a number: {entry!r}"
    return f"{key} must be a list of stacks, not {value!r}"


#: How a value of each kind is recognized. A numeric array is checked entry by entry, here,
#: rather than only where its entries are read: an array nothing reads (``time_banks``) or one
#: a branch skips (``finishing_stacks`` beside ``winnings``) would otherwise carry an entry of
#: the wrong type past every check. ``names``, ``seats`` and ``actions`` are read whatever the
#: hand does -- by ``_names_and_seats`` and by the play loop -- so their entries are checked
#: there, where the message can say which player or seat it is.
_SHAPES: Final[dict[str, Callable[[Any], bool]]] = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": _is_number,
    "boolean": lambda value: isinstance(value, bool),
    "string or integer": lambda value: (
        isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))
    ),
    "local time": lambda value: isinstance(value, datetime.time) and not isinstance(value, datetime.datetime),
    "list": _is_numbers,
    "stacks": _is_stacks,
    "names": lambda value: isinstance(value, list),
    "seats": lambda value: isinstance(value, list),
    "actions": lambda value: isinstance(value, list),
}

#: Why a value of another type is refused, naming the field and showing what was given.
_PROBLEMS: Final[dict[str, Callable[[str, Any], str]]] = {
    "string": lambda key, value: f"{key} {value!r} is not a string",
    "integer": lambda key, value: f"{key} {value!r} is not an integer",
    "number": lambda key, value: f"{key} is not a number",
    "boolean": lambda key, value: f"{key} {value!r} is not a boolean",
    "string or integer": lambda key, value: f"{key} must be a string or an integer, not {value!r}",
    "local time": lambda key, value: f"time {value!r} is not a local time of day",
    "list": _numbers_problem,
    "stacks": _stacks_problem,
    "names": lambda key, value: f"players must be a list of names, not {value!r}",
    "seats": lambda key, value: f"seats must be a list of seat numbers, not {value!r}",
    "actions": lambda key, value: f"actions must be a list of strings, not {value!r}",
}


def _check_field_types(data: Mapping[str, Any], fail: Any) -> None:
    """Every PHH field present is of the TOML type PHH gives it (``_FIELD_TYPES``)."""
    for key, kind in _FIELD_TYPES.items():
        value = data.get(key)
        if value is not None and not _SHAPES[kind](value):
            raise fail(_PROBLEMS[kind](key, value))


def _in_utc(local: datetime.datetime, data: Mapping[str, Any], fail: Any) -> datetime.datetime:
    """*local* in UTC (naive), by its own offset or the hand's ``time_zone``."""
    abbreviation = data.get("time_zone_abbreviation")
    if local.tzinfo is None and data.get("time_zone") is not None:
        wall = local
        local = local.replace(tzinfo=_zone(data["time_zone"], fail))
        # A wall time skipped when summer time begins never happened: it round-trips to
        # another one, whichever fold.
        folds = [fold for fold in (0, 1) if _round_trip(local.replace(fold=fold)) == wall]
        if not folds:
            raise fail(f"{wall:%Y-%m-%d %H:%M} does not exist in {data['time_zone']} (the clocks skip it)")
        if abbreviation is not None:
            # The abbreviation says which of a repeated hour (the end of summer time) it is.
            folds = [fold for fold in folds if local.replace(fold=fold).tzname() == abbreviation]
            if not folds:
                raise fail(f"{abbreviation!r} is not {data['time_zone']}'s abbreviation at {wall:%Y-%m-%d %H:%M}")
        if len({local.replace(fold=fold).utcoffset() for fold in folds}) > 1:
            # The hour repeated when summer time ends, with no abbreviation to say which.
            raise fail(
                f"{wall:%Y-%m-%d %H:%M} happens twice in {data['time_zone']}: "
                "a time_zone_abbreviation is needed to tell which",
                UNSUPPORTED,
            )
        local = local.replace(fold=folds[0])
    # PHH reads the time as local only to a full location: city, region and country all given.
    location = [str(data[key]) for key in ("city", "region", "country") if data.get(key) is not None]
    if local.tzinfo is None and abbreviation is None and len(location) == 3 and data.get("time") is not None:
        # PHH reads a time with no zone as local to the hand's location, which fpdb does not
        # resolve to a zone: stored as UTC, it would be off by hours.
        raise fail(f"the time is local to {', '.join(location)}, with no time_zone to convert it", UNSUPPORTED)
    if local.tzinfo is None and abbreviation is not None and abbreviation.upper() not in ("UTC", "GMT", "Z"):
        # An abbreviation alone is ambiguous (CST is America's or China's): the hand's time
        # cannot be put in UTC, and stored as UTC it would be off by hours.
        raise fail(f"time_zone_abbreviation {abbreviation!r} without a time_zone cannot be converted", UNSUPPORTED)
    if local.tzinfo is not None:
        local = local.astimezone(datetime.UTC).replace(tzinfo=None)
    return local


def _round_trip(aware: datetime.datetime) -> datetime.datetime:
    """The wall time *aware* reads after a trip through UTC (naive)."""
    return aware.astimezone(datetime.UTC).astimezone(aware.tzinfo).replace(tzinfo=None)


def _zone(name: str, fail: Any) -> datetime.tzinfo:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones  # noqa: PLC0415 - dated hands only

    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        if not available_timezones():
            # No time-zone database here (a build without tzdata): the zone may be valid.
            raise fail(f"no time-zone database to convert {name!r}", UNSUPPORTED) from None
        raise fail(f"{name!r} is not a time zone") from None


def _player_names(given: Sequence[Any]) -> list[str]:
    """The players' names; an unnamed one is pN, or pN#2... when the file already uses that."""
    supplied = {str(name) for name in given if name not in (None, "")}
    # The generated name has to clear the same bar ``_seats`` sets for the file's own names. A
    # name the index would take for a supplied one -- ``p1 `` is still ``p1`` to the one binary
    # collation that pads with a space -- would make two seats one player, and the hand would be
    # refused for a name fpdb invented. Stepped aside here, as the plain ``p1`` collision
    # always was.
    taken = {_storage_key(str(name)) for name in supplied}
    names: list[str] = []
    for index, name in enumerate(given, start=1):
        if name not in (None, ""):
            names.append(str(name))
            continue
        fallback, suffix = f"p{index}", 1
        while _storage_key(fallback) in taken:
            suffix += 1
            fallback = f"p{index}#{suffix}"
        names.append(fallback)
        taken.add(_storage_key(fallback))
    return names


#: The one character MySQL's binary collations read past at the end of a name: ``utf8mb4_bin``
#: is PAD SPACE, so ``Alice`` and ``Alice `` are one row there. Measured on the table with the
#: index this schema writes: U+00A0, U+3000, U+200B and a tab all keep two rows.
_PAD_CHARACTER: Final = " "


def _storage_key(name: str) -> str:
    """A name as the unique ``(name, siteId)`` index compares it, the column now being binary.

    ``Players.name`` carries an explicit binary collation on every backend (#417): case, accents
    and ligatures are compared as written, so ``Alice`` and ``alice`` are two players, and the
    importer no longer refuses a hand for naming them. One thing a binary collation still folds
    is a trailing space -- MySQL's ``utf8mb4_bin`` is PAD SPACE -- and the index would file
    ``Alice`` and ``Alice `` as one row, ``insertPlayer()`` handing the second the first's id.
    Stripping that character keeps the pair apart here, and refusing it on PostgreSQL and SQLite
    too, where the space would be compared, keeps one hand accepted or refused the same way on
    every backend.
    """
    return name.rstrip(_PAD_CHARACTER)


@dataclass
class _Seat:
    name: str
    seat: int
    stack: Decimal
    behind: Decimal
    contributed: Decimal = Decimal(0)
    antes: Decimal = Decimal(0)
    folded: bool = False
    #: Mucked at showdown ("sm" alone): out of every pot, as a fold would be.
    mucked: bool = False


class _Builder:
    """Plays one PHH hand onto an fpdb Hand, keeping the betting state to translate it."""

    def __init__(
        self,
        document: PHHDocument,
        mapping: PHHGameMapping,
        config: Any,
        taken: Mapping[str, str] | None = None,
        tournament: PHHTournamentContext | None = None,
    ) -> None:
        self.document = document
        self.data = document.data
        self.mapping = mapping
        self.config = config
        self.base = mapping.base
        # The PHH players the database already holds, keyed by the name it compares them under
        # (``_storage_key``): a name that meets one of them there is that player's row.
        self.taken: Mapping[str, str] = taken if taken is not None else {}
        self.tournament = tournament
        self.strict_validation = False
        self.diagnostics: list[dict[str, Any]] = []
        # Whether the antes are part of each player's wager the pots are cut at (#419): set
        # when they are posted.
        self.layered_antes = False
        self.action_position = 0
        # PHH's PokerKit runouts complete one board before dealing the next: turn 1, river 1,
        # turn 2, river 2. Betting state advances only while the first board is dealt.
        self.runout_board_count = 1
        self.runout_start_street_index: int | None = None
        self.runout_deals_seen = 0
        self.board_deal_positions: list[int] = []
        self.action_position = 0

    def fail(self, message: str, kind: str = MALFORMED) -> PHHImportError:
        return PHHImportError(kind, message, source=self.document.where, hand=self.document.label)

    def _tournament_values(self) -> tuple[str, str, Decimal, Decimal, str]:
        context = self.tournament
        if context is None:
            raise self.fail("tournament context is required", UNSUPPORTED)
        if not isinstance(context.number, str) or not context.number.strip():
            raise self.fail("tournament number must be a non-empty string", UNSUPPORTED)
        if context.name is not None and not isinstance(context.name, str):
            raise self.fail("tournament name must be a string", MALFORMED)
        if not isinstance(context.currency, str) or context.currency not in _ISO_4217:
            raise self.fail("tournament currency must be an ISO 4217 code", MALFORMED)
        amounts = []
        for label, amount in (("buy-in", context.buyin), ("fee", context.fee)):
            if isinstance(amount, bool) or not isinstance(amount, (int, float, Decimal)):
                raise self.fail(f"tournament {label} must be a non-negative finite amount", MALFORMED)
            try:
                decimal_amount = amount if isinstance(amount, Decimal) else Decimal(str(amount))
            except (InvalidOperation, ValueError):
                raise self.fail(f"tournament {label} must be a non-negative finite amount", MALFORMED) from None
            if not decimal_amount.is_finite() or decimal_amount < 0:
                raise self.fail(f"tournament {label} must be a non-negative finite amount", MALFORMED)
            cents = decimal_amount * 100
            if cents != cents.to_integral_value():
                raise self.fail(f"tournament {label} has more than two decimal places", UNSUPPORTED)
            amounts.append(cents)
        return (
            context.number.strip(),
            context.name or self.data.get("event") or context.number,
            amounts[0],
            amounts[1],
            context.currency,
        )

    def _apply_tournament_context(self, hand: Any) -> None:
        if self.tournament is None:
            return
        number, name, buyin, fee, currency = self._tournament_values()
        hand.tourNo = number
        hand.tourneyName = name
        hand.buyin = buyin
        hand.fee = fee
        hand.buyinCurrency = currency
        hand.level = self.data.get("level")

    def _cards(self, text: str) -> list[str]:
        """Cards, refused when the variant's deck has no such card (short deck: no 2 to 5)."""
        cards = _cards(text, self.fail)
        if self.mapping.category == "6_holdem":
            missing = [card for card in cards if card[0] in "2345"]
            if missing:
                raise self.fail(f"{' '.join(missing)} is not in a short deck")
        return cards

    # -- the table ------------------------------------------------------------------
    def _seats(self) -> list[_Seat]:
        stacks = self.data["starting_stacks"]
        if not isinstance(stacks, list) or len(stacks) < 2:
            raise self.fail("starting_stacks must list at least two players")
        if any(stack is None or (isinstance(stack, float) and math.isinf(stack)) for stack in stacks):
            # PHH writes an unknown starting stack as null or inf.
            raise self.fail("a starting stack is unknown: the hand cannot be accounted for", UNSUPPORTED)
        count = len(stacks)
        names, seats = self._names_and_seats(count)
        if len(names) != count or len(seats) != count:
            raise self.fail("players, seats and starting_stacks do not have the same length")
        for seat in seats:
            if not isinstance(seat, int) or isinstance(seat, bool) or seat < 1:
                raise self.fail(f"seat {seat!r} is not a seat number")
        if len({str(name) for name in names}) != count or len(set(seats)) != count:
            raise self.fail("two players share a name or a seat")
        self._refuse_colliding_names(names)
        result = []
        for index, (name, seat, stack) in enumerate(zip(names, seats, stacks, strict=True), start=1):
            amount = _amount(stack, f"starting stack of p{index}", self.fail)
            if amount <= 0:
                raise self.fail(f"the starting stack of p{index} must be positive")
            result.append(_Seat(str(name), seat, amount, amount))
        return result

    def _refuse_colliding_names(self, names: Sequence[str]) -> None:
        """Refuse the names the unique index would take for one player, here or already stored.

        fpdb stores a player as one row per ``(name, siteId)``, and the column's collation is
        binary (#417): case, accents and ligatures are compared as written, so ``Alice`` and
        ``alice`` are two players and neither this hand nor a later one is refused for naming
        both. :func:`import_file` checks that the migration has run before it gets here.
        The one thing the index still folds is a trailing space, because MySQL's
        ``utf8mb4_bin`` is PAD SPACE; :func:`_storage_key` strips it here, and a hand naming
        both ``Alice`` and ``Alice `` is refused rather than merged. *taken* is the same rule
        across hands, which one hand cannot see.

        A name longer than the ``_NAME_LIMIT`` characters ``Players.name`` holds is refused
        outright. ``insertPlayer()`` would keep its first ``_NAME_LIMIT`` characters, and from
        those alone no later hand -- in this import or the next -- can tell the same player
        named again from a second player whose name only starts the same way: the first would
        have to be accepted and the second refused, and the row holds nothing to choose by.
        """
        if overlong := [str(name) for name in names if len(str(name)) > _NAME_LIMIT]:
            raise self.fail(
                f"{overlong[0]!r} is longer than the {_NAME_LIMIT} characters fpdb stores of a name",
                UNSUPPORTED,
            )
        if len({_storage_key(str(name)) for name in names}) != len(names):
            raise self.fail(
                "two players' names are the same to the database, which ignores a trailing space",
                UNSUPPORTED,
            )
        for name in names:
            existing = self.taken.get(_storage_key(str(name)))
            if existing is not None and existing != str(name):
                raise self.fail(
                    f"{str(name)!r} is the player {existing!r} to the database, which ignores a trailing space",
                    UNSUPPORTED,
                )

    def _names_and_seats(self, count: int) -> tuple[list[str], list[Any]]:
        """``players`` and ``seats``: absent, they are made up (``pN``, 1 to N); given -- even
        empty -- they must have one entry per player, which the caller checks."""
        given = self.data.get("players")
        if given is not None and (not isinstance(given, list) or not all(isinstance(name, str) for name in given)):
            raise self.fail(f"players must be a list of names, not {given!r}")
        # PHH allows an empty name for a player it does not know: that one is called pN.
        names = _player_names(given if given is not None else [""] * count)
        seats = self.data.get("seats")
        if seats is None:
            return names, list(range(1, count + 1))
        if not isinstance(seats, list):
            raise self.fail(f"seats must be a list of seat numbers, not {seats!r}")
        return names, seats

    def _seat_count(self, seats: Sequence[_Seat]) -> int:
        """The table size: ``seat_count``, which must hold every seat, or else the highest seat."""
        highest = max(seat.seat for seat in seats)
        given = self.data.get("seat_count")
        if given is None:
            return highest
        if not isinstance(given, int) or isinstance(given, bool) or given < highest:
            raise self.fail(f"seat_count {given!r} does not hold seat {highest}")
        return given

    def _table_name(self) -> str:
        """The table label: ``table`` (a string or an integer, zero included), else ``event``
        (a string), else the file name. Both types are checked before anything is read from the
        hand, so a label here is never another type's ``str()`` -- ``table = true`` as "True"."""
        table = self.data.get("table")
        if table is not None:
            return str(table)
        event = self.data.get("event")
        if event is not None:
            return str(event)
        return Path(self.document.source).stem

    def _check_lengths(self, count: int) -> None:
        """Every per-player array present holds one entry per player, read or not.

        One place for the whole rule, so no array's length depends on whether something goes
        on to read it. :meth:`_per_player` still guards the count where it reads the amounts:
        it is the reader's own precondition, and a caller may hand it any array.
        """
        for key in _PER_PLAYER_ARRAYS:
            values = self.data.get(key)
            if values is not None and (not isinstance(values, list) or len(values) != count):
                raise self.fail(f"{key} must have one value per player")

    def _per_player(self, key: str, count: int) -> list[Decimal]:
        values = self.data.get(key)
        if values is None:
            return [Decimal(0)] * count
        if not isinstance(values, list) or len(values) != count:
            raise self.fail(f"{key} must have one value per player")
        return [_amount(value, f"{key}[{index}]", self.fail) for index, value in enumerate(values)]

    def _stakes(self, blinds: list[Decimal]) -> tuple[Decimal, Decimal]:
        """The table's small and big blind, by position as ``_post`` reads them: the first two
        entries -- never a straddle after them -- or a short-deck button blind alone."""
        small, big = blinds[0], blinds[1]
        if small == 0 and big == 0 and blinds[-1] > 0:
            small, big = blinds[-1] / 2, blinds[-1]  # a button blind: the only blind
        elif big > 0:
            small = small if small > 0 else big / 2
        elif small > 0:
            # A small blind and no big one. PHH's blinds are "two positive values in the first
            # two indices", and the first is the small blind: a lone first entry says nothing
            # about the big blind, so the game row -- which is filed under its big blind, and
            # whose `_post` labels the first position a small blind -- has no size to take.
            raise self.fail(f"a small blind of {small} and no big blind", UNSUPPORTED)
        else:
            raise self.fail("no blind is posted", UNSUPPORTED)
        if small != small.quantize(_CENT, rounding=ROUND_DOWN):
            # Half a blind of 0.01: fpdb's game row, in hundredths, would store no small blind.
            raise self.fail(f"a big blind of {big} has no small blind fpdb can store", UNSUPPORTED)
        return small, big

    def _gametype(self, blinds: list[Decimal]) -> dict[str, Any]:
        currency = self.data.get("currency")
        if currency is None:
            currency = "play"  # no currency: the amounts are chips
        elif not isinstance(currency, str) or currency not in _ISO_4217:
            raise self.fail(f"currency {currency!r} is not an ISO 4217 code (three capital letters)")
        sb, bb = (Decimal(0), Decimal(0)) if self.base == "stud" else self._stakes(blinds)
        if self.mapping.limit_type == "fl":
            # fpdb's game row has one fixed-limit size: the small bet is the big blind, the big
            # bet twice it. Any other pair would be grouped and normalised as another game.
            small = _amount(self.data["small_bet"], "small_bet", self.fail)
            big = _amount(self.data["big_bet"], "big_bet", self.fail)
            if big != 2 * small:
                raise self.fail(
                    f"bets of {small}/{big}: fpdb stores a fixed-limit big bet as twice the small one", UNSUPPORTED
                )
            if self.base != "stud" and bb != small:
                # The other half of that rule: the hand's own big blind is what ``_post``
                # records, so a table whose big blind is not the small bet would be filed
                # under one game row and post another's blind.
                raise self.fail(f"a big blind of {bb} is not the fixed-limit small bet {small}", UNSUPPORTED)
            sb, bb = (small if self.base == "stud" else sb), small
        return {
            "type": "ring",
            "base": self.base,
            "category": self.mapping.category,
            "limitType": self.mapping.limit_type,
            "sb": sb,
            "bb": bb,
            "currency": currency,
            "mix": "none",
            "maxSeats": None,
            "ante": Decimal(0),
        }

    # -- building -------------------------------------------------------------------
    def build(self) -> Any:
        # The accepted subset, checked before anything is read from the file: a field of
        # another type is a specification violation, not a value to coerce.
        _check_field_types(self.data, self.fail)
        from fpdb_3_legacy.Hand import DrawHand, HoldemOmahaHand, StudHand  # noqa: PLC0415 - Qt-free, but heavy

        for key in (*_REQUIRED[self.base], *_REQUIRED_BY_LIMIT[self.mapping.limit_type]):
            if key not in self.data:
                raise self.fail(f"missing required field {key!r}")
            # The sizes a game is built from are positive; zero would let any amount through.
            if key in ("min_bet", "small_bet", "big_bet", "bring_in") and _amount(self.data[key], key, self.fail) <= 0:
                raise self.fail(f"{key} must be positive")
        # The other half of the same rules: the fields this variant must not carry at all.
        for key in (*_FORBIDDEN_BY_FAMILY[self.base], *_FORBIDDEN_BY_LIMIT[self.mapping.limit_type]):
            if key in self.data:
                raise self.fail(f"{key} is not a field of {self.mapping.name}")
        seats = self._seats()
        count = len(seats)
        self._check_lengths(count)
        antes = self._per_player("antes", count)
        blinds = self._per_player("blinds_or_straddles", count) if self.base != "stud" else [Decimal(0)] * count
        gametype = self._gametype(blinds)
        gametype["type"] = "tour" if self.tournament is not None else "ring"
        hand_class = {"hold": HoldemOmahaHand, "stud": StudHand, "draw": DrawHand}[self.base]
        occurrence = f"{os.path.abspath(self.document.source)}\0{self.document.label}"
        occurrence += f"\0tournament:{self.tournament.number}" if self.tournament is not None else ""
        number = hand_number(self.data, occurrence)
        # The concrete class (stud, draw) is chosen here; typed Any for the methods only it has.
        hand: Any = hand_class(
            self.config, _PHHSource(self.document.source), PHH_SITE_NAME, gametype, "", "PHH", number
        )
        # Keep a detached copy of the parsed interchange document with the in-memory Hand.
        # The exporter can preserve PHH-only metadata that fpdb's canonical model does not
        # represent, while still rebuilding native Hands from their actual fields.
        hand._phh_source_data = dict(self.data)
        hand.handid = number
        hand.tablename = self._table_name()
        hand.maxseats = self._seat_count(seats)
        hand.startTime = _start_time(self.data, self.fail)
        if self.tournament is None and "level" in self.data:
            raise self.fail(
                "PHH marks a tournament level but carries no tournament identity; provide a .tournament.toml sidecar",
                UNSUPPORTED,
            )
        self._apply_tournament_context(hand)
        hero = self.data.get("_hero")
        hand.hero = hero if isinstance(hero, str) and hero in {seat.name for seat in seats} else ""
        # Button games: the last player has the button (the PHH convention). Stud has none.
        hand.buttonpos = seats[-1].seat if self.base != "stud" else 0
        for seat in seats:
            hand.addPlayer(seat.seat, seat.name, str(seat.stack))

        self.hand = hand
        self._start_state(seats)

        self._post(antes, blinds)
        if self.base != "stud":
            # The largest live blind or straddle is the first raise to beat preflop.
            self.raise_size = self.level
            posted = [index for index, blind in enumerate(blinds) if blind > 0]
            self.last_actor = 0 if len(seats) == 2 else (posted[-1] if posted else len(seats) - 1)
        self._play()
        self._collect()
        return hand

    def _play(self) -> None:
        """Every action, in order; then the stud shows, once every card is dealt."""
        actions = self.data["actions"]
        if not isinstance(actions, list) or not all(isinstance(action, str) for action in actions):
            raise self.fail("actions must be a list of strings")
        self.board_deal_positions.clear()
        for position, action in enumerate(actions):
            text = action.split("#", 1)[0].strip()
            match = _ACTION_RE.match(text)
            if match is not None and match.group("dealer") == "d" and match.group("deal") == "db":
                self.board_deal_positions.append(position)
        for index, raw in enumerate(actions, start=1):
            text = raw.split("#", 1)[0].strip()
            if text:
                try:
                    self.action_position = index - 1
                    self._act(text)
                except PHHImportError as error:
                    raise self.fail(f"action {index} {raw.strip()!r}: {error.reason}", error.kind) from None
        for name in self.stud_shown:
            self.hand.addShownCards(self.cards[name], name, shown=True)

    def _start_state(self, seats: list[_Seat]) -> None:
        """The betting state a hand is played on, before the forced bets."""
        self.seats = seats
        self.by_ref = {f"p{index}": seat for index, seat in enumerate(seats, start=1)}
        self.streets = _STREETS.get(self.base) or _DRAW_STREETS[self.mapping.category]
        self.street_index = 0
        self.street_bets = {seat.name: Decimal(0) for seat in seats}
        # The forced posts (blinds, straddles) inside each street bet: a forced post is not a
        # bet nobody called -- when everybody folds to the big blind, the blind difference is
        # pot the big blind wins, not an uncalled bet returned (see ``_street_surplus``).
        self.forced_bets = {seat.name: Decimal(0) for seat in seats}
        self.level = Decimal(0)
        self.dealt_this_street: set[str] = set()
        self.drew_this_street: set[str] = set()
        self.acted_this_street = False
        self.acted_players: set[str] = set()
        # The bet each player left the street at when they last acted. A player may raise again
        # only once it has risen by a full raise since -- one all-in for less does not reopen
        # the betting, several in a row may (no and pot limit, as PokerKit plays it).
        self.acted_at: dict[str, Decimal] = {}
        self.completed = False
        # Fourth street in stud high: once a bet or raise is the big bet, every one after is.
        self.big_bet_made = False
        # The players who showed or mucked: once each.
        self.showed_down: set[str] = set()
        # Stud players who showed (the hero aside), recorded with all their cards at the end.
        self.stud_shown: list[str] = []
        # The smallest a raise may add on this street (no-limit, pot-limit), and the bets a
        # street ended with that nobody matched, kept when the street is left behind.
        self.raise_size = self.level
        self.uncalled = {seat.name: Decimal(0) for seat in seats}
        self.boards = 0
        self.cards: dict[str, list[str]] = {seat.name: [] for seat in seats}
        # Known cards in play, so one card cannot be dealt twice; discards leave it, since a
        # draw game reshuffles them when the stub runs out.
        self.seen: set[str] = set()
        # The known cards discarded and not drawn again. Out of play, but not gone: they are
        # what a reshuffled stub deals, which ``_note_dealt`` asks ``_stub()`` about.
        self.discarded: set[str] = set()
        # Draw games: cards discarded and not yet replaced, per player.
        self.awaiting: dict[str, int] = {seat.name: 0 for seat in seats}
        # Whose turn it is, in button games: the index of the last player to act. Preflop,
        # play starts after the last blind posted (heads-up, after the big blind, p1).
        self.last_actor = len(seats) - 1
        self.last_drawer = len(seats) - 1

    @property
    def street(self) -> str:
        return self.streets[self.street_index]

    def _next_street(self) -> None:
        live = [seat.name for seat in self.seats if not seat.folded]
        if len(live) < 2:
            raise self.fail(f"the hand is over: everyone but {live[0]} folded")
        if self.street_index + 1 >= len(self.streets):
            raise self.fail(f"more streets than {self.mapping.variant} has")
        if not self._street_closed():
            raise self.fail(f"{self.street.lower()} begins its next street before its betting is over")
        if any(self.awaiting.values()):
            raise self.fail("a discard is not replaced before the next street")
        if self.base == "draw" and self.street_index and (undrawn := self._undrawn()):
            raise self.fail(f"the next draw comes before {', '.join(undrawn)} has drawn on this one")
        if self.street_index == 0 and (undealt := self._undealt()):
            # Even an all-in runout, where nobody bets, starts from everyone's hole cards.
            raise self.fail(f"the next street comes before {', '.join(undealt)} is dealt in")
        if self.base == "stud":
            missing = [seat.name for seat in self.seats if not seat.folded and seat.name not in self.dealt_this_street]
            if missing:
                raise self.fail(f"{', '.join(missing)} gets no card on {self.street.lower()} street")
        # A bet nobody could match (everyone else all in or folded) is returned even when the
        # board is dealt on: remembered here, before the street's bets are forgotten.
        for name, amount in self._street_surplus().items():
            self.uncalled[name] += amount
        self.street_index += 1
        self.street_bets = dict.fromkeys(self.street_bets, Decimal(0))
        self.forced_bets = dict.fromkeys(self.forced_bets, Decimal(0))
        self.level = Decimal(0)
        self.raise_size = Decimal(0)
        self.big_bet_made = False
        self.dealt_this_street = set()
        self.drew_this_street = set()
        self.acted_this_street = False
        self.acted_players = set()
        self.acted_at = {}
        # After the deal, the first live player after the button acts and draws first.
        self.last_actor = len(self.seats) - 1
        self.last_drawer = len(self.seats) - 1

    def _post(self, antes: list[Decimal], blinds: list[Decimal]) -> None:
        if self.base != "stud" and len(self.seats) == 2:
            # Heads-up PHH assigns the first two entries of both arrays in reverse: the big
            # blind -- and a big-blind ante -- belong to p1, the small blind to p2, who has
            # the button (PokerKit, which defines PHH, does the same).
            antes = [antes[1], antes[0]]
            blinds = [blinds[1], blinds[0]]
        # Ante trimming (#419), as PokerKit plays it: the antes are collected like a street's
        # bets, so the largest is cut to the second largest (an over-bet nobody matched), and
        # the pots are cut with the antes inside each player's contribution -- a player who
        # could only ante part of it wins back only what the others matched of it. Untrimmed,
        # each ante is posted whole (up to the stack) and the antes are one lump every player
        # still in can win, as fpdb pools them. The two only differ when the posted antes are
        # not all equal, so only such a hand books its antes as contributions; every other
        # hand keeps them as common money.
        posted = [min(ante, seat.behind) for seat, ante in zip(self.seats, antes, strict=True)]
        if self.data.get("ante_trimming_status") and len(posted) > 1:
            cutoff = sorted(posted)[-2]
            posted = [min(ante, cutoff) for ante in posted]
            self.layered_antes = len(set(posted)) > 1
            self.hand.layeredAntes = self.layered_antes
        for seat, ante in zip(self.seats, posted, strict=True):
            if ante > 0:
                self.hand.addAnte(seat.name, str(ante), pooled=not self.layered_antes)
                seat.behind -= ante
                seat.contributed += ante
                seat.antes += ante
        if self.base == "stud":
            return
        count = len(self.seats)
        posts = list(blinds)
        button_blind = count > 2 and posts[0] == 0 and posts[1] == 0 and posts[-1] > 0
        for index, (seat, amount) in enumerate(zip(self.seats, posts, strict=True)):
            if amount <= 0:
                continue
            if button_blind and index == count - 1:
                kind = "button blind"
            elif count == 2:
                kind = "big blind" if index == 0 else "small blind"
            else:
                kind = {0: "small blind", 1: "big blind"}.get(index, "straddle")
            amount = min(amount, seat.behind)
            self.hand.addBlind(seat.name, kind, str(amount))
            seat.behind -= amount
            seat.contributed += amount
            self.street_bets[seat.name] += amount
            self.forced_bets[seat.name] += amount
            self.level = max(self.level, self.street_bets[seat.name])

    def _seat(self, ref: str) -> _Seat:
        seat = self.by_ref.get(ref)
        if seat is None:
            raise self.fail(f"{ref} is not one of the {len(self.seats)} players")
        return seat

    def _act(self, text: str) -> None:
        match = _ACTION_RE.match(text)
        if match is None:
            raise self.fail("not a PHH action")
        if match.group("dealer"):
            self._deal(match.group("deal"), match.group("target"), match.group("cards"))
            return
        seat = self._seat(match.group("player"))
        move, arg = match.group("move"), match.group("arg")
        if seat.folded:
            raise self.fail(f"{seat.name} acts after folding")
        if move == "sm":
            if not self._showdown_begun():
                raise self.fail(f"{seat.name} shows or mucks before the showdown")
            if seat.name in self.showed_down:
                raise self.fail(f"{seat.name} shows or mucks a second time")
            self.showed_down.add(seat.name)
            self._show(seat, arg)
            return
        if move == "sd":
            self._draw(seat, arg)
            return
        self._betting_move(seat, move, arg)

    def _betting_move(self, seat: _Seat, move: str, arg: str | None) -> None:
        """A fold, check, call, bring-in, bet or raise, by a player allowed to make it now."""
        if arg is not None and move != "cbr":
            raise self.fail(f"'{move}' takes no amount")
        if seat.behind <= 0:
            # Nothing left to bet, nothing to fold either: an all-in player stays in every pot
            # they are in (stud checks no turn order, which would otherwise say so).
            raise self.fail(f"{seat.name} is all in and cannot act")
        if self._street_closed():
            raise self.fail(f"{seat.name} acts after the betting on {self.street.lower()} is over")
        if self.acted_at.get(seat.name) == self.level and move != "pb":
            # Nothing happened since this player acted: it is not their turn again (stud,
            # whose order is not checked, would otherwise take a second check or call).
            raise self.fail(f"{seat.name} acts again with nothing changed since their last action")
        if undealt := self._undealt():
            raise self.fail(f"the betting begins before {', '.join(undealt)} is dealt in")
        if self.base == "stud" and self.street_index == 0 and self.level == 0 and move not in ("pb", "cbr"):
            # Third street opens with the bring-in or a completion: its player may not check or fold.
            raise self.fail(f"{seat.name} {'folds' if move == 'f' else 'checks'} before the bring-in is posted")
        if self.base != "stud":
            # Stud's order follows the best hand showing, which takes evaluating the upcards.
            self._take_turn(seat)
        self.acted_this_street = True
        self.acted_players.add(seat.name)
        if move == "f":
            seat.folded = True
            self.hand.addFold(self.street, seat.name)
        else:
            {"cc": self._check_or_call, "pb": self._bring_in}.get(move, lambda s: self._bet(s, arg))(seat)
        # Counted once the move is made, at the bet it left the street at. The bring-in is
        # forced, like a blind: a completion over it leaves its player free to raise.
        if move != "pb":
            self.acted_at[seat.name] = self.level

    def _next_in_turn(self, start: int, eligible: Any) -> int | None:
        """The first player after index *start*, round the table, that *eligible* accepts."""
        count = len(self.seats)
        for step in range(1, count + 1):
            index = (start + step) % count
            if eligible(self.seats[index]):
                return index
        return None

    def _take_turn(self, seat: _Seat) -> None:
        """A bet, call, check or fold by the player whose turn it is, in a button game."""
        expected = self._next_in_turn(self.last_actor, lambda other: not other.folded and other.behind > 0)
        index = self.seats.index(seat)
        if expected is not None and expected != index:
            raise self.fail(f"{seat.name} acts out of turn: it is {self.seats[expected].name}'s turn")
        self.last_actor = index

    def _check_or_call(self, seat: _Seat) -> None:
        to_call = min(self.level - self.street_bets[seat.name], seat.behind)
        if to_call <= 0:
            self.hand.addCheck(self.street, seat.name)
            return
        self.hand.addCall(self.street, seat.name, str(to_call))
        self._put_in(seat, to_call)

    def _bring_in(self, seat: _Seat) -> None:
        if self.base != "stud" or self.street_index:
            raise self.fail("a bring-in is only posted on third street in stud")
        if self.level > 0:
            raise self.fail("the bring-in is already posted, or completed")
        amount = min(_amount(self.data["bring_in"], "bring_in", self.fail), seat.behind)
        self.hand.addBringIn(seat.name, str(amount))
        self._put_in(seat, amount)

    def _bet(self, seat: _Seat, arg: str | None) -> None:
        """``cbr``: complete, bet or raise *to* the amount (the street's total, PHH's meaning)."""
        if arg is None:
            raise self.fail("'cbr' needs the amount bet or raised to")
        total = _amount(arg, "the bet", self.fail, text=True)
        added = total - self.street_bets[seat.name]
        if total <= self.level or added <= 0:
            raise self.fail(f"a bet or raise to {total} does not exceed the current bet of {self.level}")
        if added > seat.behind:
            raise self.fail(f"{seat.name} bets {added} with {seat.behind} behind")
        self._check_unverifiable_open_pair(total)
        if self.level > 0 and not any(
            other is not seat and not other.folded and other.behind > 0 for other in self.seats
        ):
            # Everyone else is all in: there is nobody left to call a raise (as PokerKit plays it).
            raise self.fail(f"{seat.name} raises with everyone else all in; only a call is possible")
        self._check_size(seat, total, added)
        if self.mapping.limit_type == "fl" and total - self.level == self._fixed_sizes()[-1]:
            self.big_bet_made = True
        if self._completes():
            # Third street, facing only the bring-in -- or in its place: completing to the small bet.
            self.hand.addComplete(self.street, seat.name, str(total))
            self.completed = True
            # The completion is the street's first bet above the forced bring-in, so it reopens
            # the action for whoever has only called that bring-in -- an all-in completion
            # below the small bet is still that first bet (PokerKit's rule is on who has acted
            # and on the short all-ins adding up, not on the completion's size).
            self.acted_at = {}
        elif self.level == 0:
            self.hand.addBet(self.street, seat.name, str(added))
        else:
            self.hand.addRaiseTo(self.street, seat.name, str(total))
        self._put_in(seat, added)

    def _check_unverifiable_open_pair(self, total: Decimal) -> None:
        if self.street != "FOURTH" or self.mapping.category != "studhi":
            return
        small = _amount(self.data.get("small_bet"), "small_bet", self.fail)
        big = _amount(self.data.get("big_bet"), "big_bet", self.fail)
        increment = total - self.level
        if increment <= small or self._open_pair() is not ValidationOutcome.UNVERIFIABLE:
            return
        diagnostic = {
            "code": "STUD_OPEN_PAIR_UNVERIFIABLE",
            "severity": "warning",
            "validation": ValidationOutcome.UNVERIFIABLE.value,
            "street": "FOURTH",
            "action_index_1based": self.action_position + 1,
            "observed_bet": str(increment),
            "small_bet": str(small),
            "big_bet": str(big),
            "reason": "Missing exposed ranks prevent open-pair verification",
            "import_accepted": not self.strict_validation,
        }
        self.diagnostics.append(diagnostic)
        if self.strict_validation:
            raise self.fail("STUD_OPEN_PAIR_UNVERIFIABLE: missing exposed ranks prevent open-pair verification")

    def _check_size(self, seat: _Seat, total: Decimal, added: Decimal) -> None:
        """The amount is one the variant allows; all in for less always is.

        Fixed limit: the street's bet size (a stud completion goes to the small bet, and
        fourth street may use the big bet). No and pot limit: at least the minimum bet, or a
        raise by at least the last raise; pot limit: at most the pot after calling.
        """
        all_in = added == seat.behind
        limit = self.mapping.limit_type
        # Every structure: a player who acted may raise again only over a full raise since.
        full = min(self._fixed_sizes()) if limit == "fl" else self.raise_size
        faced = self.acted_at.get(seat.name)
        if faced is not None and self.level - faced < full:
            raise self.fail(f"{seat.name} may only call or fold: an all-in for less did not reopen the betting")
        if limit == "fl":
            sizes = self._fixed_sizes()
            allowed = {self.level + size for size in sizes} if not self._completes() else {sizes[0]}
            if total not in allowed and not (all_in and total < max(allowed)):
                raise self.fail(
                    f"a fixed-limit bet or raise goes to {' or '.join(map(str, sorted(allowed)))}, not {total}"
                )
            return
        minimum = self.level + max(self.raise_size, _amount(self.data.get("min_bet", 0), "min_bet", self.fail))
        if total < minimum and not all_in:
            raise self.fail(f"a bet or raise to {total} is below the minimum of {minimum}")
        if limit == "pl":
            pot = sum((other.contributed for other in self.seats), Decimal(0))
            maximum = self.level + pot + (self.level - self.street_bets[seat.name])
            if total > maximum:
                raise self.fail(f"a pot-limit bet or raise goes at most to {maximum}, not {total}")
        if total - self.level >= self.raise_size:
            self.raise_size = total - self.level

    def _fixed_sizes(self) -> list[Decimal]:
        """The fixed-limit bet sizes of the current street, smallest first."""
        small = _amount(self.data.get("small_bet"), "small_bet", self.fail)
        big = _amount(self.data.get("big_bet"), "big_bet", self.fail)
        early = {"hold": ("PREFLOP", "FLOP"), "stud": ("THIRD",), "draw": ("DEAL", "DRAWONE")}[self.base]
        if self.street == "FOURTH" and self.mapping.category == "studhi":
            open_pair = self._open_pair()
            if open_pair is not ValidationOutcome.INVALID:
                # A known open pair permits the big bet in stud high. If the upcards are
                # missing, either size may be legal, so keep both available. Once the
                # big bet is made, the raises after it are big bets too.
                return [big] if self.big_bet_made else [small, big]
        if self.base == "stud" and self.street == "FOURTH":
            return [small]
        return [small] if self.street in early else [big]

    def _open_pair(self) -> ValidationOutcome:
        """Classify whether a live exposed pair is proven, ruled out, or unknown."""
        unknown = False
        for seat in self.seats:
            up = self.cards[seat.name][2:4]
            if seat.folded:
                continue
            if len(up) != 2 or not _known(up):
                unknown = True
                continue
            if up[0][0] == up[1][0]:
                return ValidationOutcome.VALID
        return ValidationOutcome.UNVERIFIABLE if unknown else ValidationOutcome.INVALID

    def _completes(self) -> bool:
        if self.base != "stud" or self.street_index or self.completed:
            return False
        bring_in = _amount(self.data["bring_in"], "bring_in", self.fail)
        return self.level <= bring_in

    def _put_in(self, seat: _Seat, amount: Decimal) -> None:
        seat.behind -= amount
        seat.contributed += amount
        self.street_bets[seat.name] += amount
        self.level = max(self.level, self.street_bets[seat.name])

    def _deal(self, kind: str, target: str | None, text: str) -> None:
        cards = self._cards(text)
        self._note_dealt(cards)
        if kind == "db":
            if target is not None:
                raise self.fail("a board is dealt to no player")
            self._deal_board(cards)
            return
        if target is None:
            raise self.fail("'d dh' needs the player dealt to")
        seat = self._seat(target)
        size = _HAND_SIZES.get(self.mapping.category)
        if size is not None and (self.base == "hold" or self.street_index == 0) and len(cards) != size:
            raise self.fail(f"{self.mapping.name} deals {size} hole cards, not {len(cards)}")
        if self.base == "hold":
            if self.street_index or self.acted_this_street:
                raise self.fail("hole cards are dealt before any action")
            self._check_deal_order(seat)
            self.dealt_this_street.add(seat.name)
            self._hole(seat, "PREFLOP", closed=cards)
        elif self.base == "stud":
            self._stud_deal(seat, cards)
        else:
            self._draw_deal(seat, cards)

    def _note_dealt(self, cards: list[str]) -> None:
        """Refuse a known card that is already in play, then count these in.

        A discarded card is out of play but not gone: a draw game shuffles the discards into the
        stub once the stub runs out, so one may be dealt again -- but only then. For that to be
        what happened the deal has to want more cards than the stub still holds, which is what
        stops a hand from dealing back the card it discarded a moment ago with the deck still
        full (PokerKit's simulation shuffles on the draw that exhausts the stub). That deal is
        the one the shuffle answers, so the whole pile goes back into the stub here: what a
        later draw of the same hand discards is out of play again, and a hand that deals one of
        those straight back -- the stub still holding cards -- is malformed as before.
        """
        known = [card for card in cards if card != "0x"]
        repeated = [card for card in known if card in self.seen]
        if repeated or len(set(known)) != len(known):
            raise self.fail(f"{' '.join(repeated) or 'a card'} is dealt twice")
        if len(known) > self._stub():
            self.discarded.clear()
        elif back := [card for card in known if card in self.discarded]:
            raise self.fail(
                f"{' '.join(back)} was discarded, and the stub still holds cards: "
                "the discards are not shuffled back in yet"
            )
        self.seen.update(known)

    def _stub(self) -> int:
        """What is left of the stub: the deck, less every card in play, discarded or unknown.

        Read before a deal counts its own cards in, so it is what that deal has to draw from
        before the discards are shuffled into it. Only a draw game discards, so only a draw game
        reads this, and every draw game in PHH deals from the 52-card deck (``_DECK_SIZE``).
        """
        unknown = sum(cards.count("0x") for cards in self.cards.values())
        return _DECK_SIZE - len(self.seen) - len(self.discarded) - unknown

    def _deal_board(self, cards: list[str]) -> None:
        if self.base == "stud":
            self._deal_shared_stud_card(cards)
            return
        if self.base != "hold":
            raise self.fail("only hold'em games deal a board")
        if self.runout_start_street_index is None:
            self._detect_two_runouts()
        street, suffix = self._next_board_street()
        self.boards += 1
        if len(cards) != _BOARD_SIZES[street]:
            raise self.fail(f"the {street.lower()} deals {_BOARD_SIZES[street]} cards, not {len(cards)}")
        self.hand.setCommunityCards(f"{street}{suffix}", cards)
        if self.runout_start_street_index is not None:
            self.runout_deals_seen += 1

    def _deal_shared_stud_card(self, cards: list[str]) -> None:
        if self.street != "SIXTH":
            raise self.fail("a shared stud card is only dealt on seventh street")
        if len(cards) != 1:
            raise self.fail(f"seventh street deals one shared card, not {len(cards)}")
        self._next_street()
        if self.street != "SEVENTH":
            raise self.fail("a shared stud card is only dealt on seventh street")
        recipients = [seat.name for seat in self.seats if not seat.folded]
        self.hand.setSharedStudCard(cards[0], recipients)
        for name in recipients:
            self.cards[name].append(cards[0])
        self.dealt_this_street.update(recipients)

    def _detect_two_runouts(self) -> None:
        next_street_index = self.street_index + 1
        remaining_streets = len(self.streets) - next_street_index
        can_run_out = (
            remaining_streets > 0
            and len([seat for seat in self.seats if not seat.folded and seat.behind > 0]) <= 1
            and self._street_closed()
            and not self._undealt()
        )
        remaining_deals = sum(position >= self.action_position for position in self.board_deal_positions)
        if not can_run_out or remaining_deals <= remaining_streets:
            return
        if remaining_deals != 2 * remaining_streets:
            raise self.fail(
                "board deals after an all-in must describe one or two complete runouts",
                UNSUPPORTED,
            )
        self.runout_board_count = 2
        self.runout_start_street_index = next_street_index
        self.hand.runItTimes = 2

    def _next_board_street(self) -> tuple[str, str]:
        if self.runout_start_street_index is None:
            if self.boards >= len(_BOARD_SIZES):
                raise self.fail("more than three board deals: run-it-twice boards are not supported", UNSUPPORTED)
            self._next_street()
            return self.street, ""
        total_runout_deals = self.runout_board_count * (len(self.streets) - self.runout_start_street_index)
        if self.runout_deals_seen >= total_runout_deals:
            raise self.fail("more than two board runs are not supported", UNSUPPORTED)
        streets_per_runout = len(self.streets) - self.runout_start_street_index
        board_index, street_offset = divmod(self.runout_deals_seen, streets_per_runout)
        street_index = self.runout_start_street_index + street_offset
        if board_index == 0:
            if self.street_index + 1 != street_index:
                raise self.fail("board deals do not follow the hand's remaining streets")
            self._next_street()
        # Run-suffixed streets identify each board independently; streets dealt before the
        # all-in remain shared and keep the base name.
        return self.streets[street_index], str(board_index + 1)

    def _check_deal_order(self, seat: _Seat) -> None:
        """Hole cards go round from the first player still in to the last, once each."""
        if seat.name in self.dealt_this_street:
            raise self.fail(f"{seat.name} is dealt twice")
        expected = next(
            (other for other in self.seats if not other.folded and other.name not in self.dealt_this_street), None
        )
        if expected is not None and expected is not seat:
            raise self.fail(f"{seat.name} is dealt out of turn: {expected.name} is next")

    def _undrawn(self) -> list[str]:
        """Players still in who have not stood pat or discarded on this draw."""
        return [seat.name for seat in self.seats if not seat.folded and seat.name not in self.drew_this_street]

    def _undealt(self) -> list[str]:
        """Players still in who should have their cards before this street's betting."""
        live = [seat for seat in self.seats if not seat.folded]
        if self.base == "stud" or self.street_index == 0:
            return [seat.name for seat in live if seat.name not in self.dealt_this_street]
        if self.base == "draw":
            # A draw street bets once everyone still in has drawn (or stood pat) and been served.
            return [seat.name for seat in live if seat.name not in self.drew_this_street or self.awaiting[seat.name]]
        return []

    def _hole(self, seat: _Seat, street: str, *, open: list[str] | None = None, closed: list[str]) -> None:
        self.cards[seat.name] = [*self.cards[seat.name], *(open or []), *closed]
        # Kept as soon as one card is known: the unknown ones stay "0x", fpdb's own blank.
        if _any_known([*(open or []), *closed]):
            self.hand.addHoleCards(street, seat.name, open=open or [], closed=closed, dealt=seat.name == self.hand.hero)

    def _stud_deal(self, seat: _Seat, cards: list[str]) -> None:
        if seat.name in self.dealt_this_street:
            # Dealt again: the previous street is over.
            self._next_street()
        if seat.name in self.dealt_this_street:
            raise self.fail(f"{seat.name} is dealt twice on one street")
        self._check_deal_order(seat)
        self.dealt_this_street.add(seat.name)
        street = self.street
        expected = 3 if street == "THIRD" else 1
        if len(cards) != expected:
            raise self.fail(f"{street.lower()} street deals {expected} cards, not {len(cards)}")
        previous = list(self.cards[seat.name])
        self.cards[seat.name] = [*previous, *cards]
        self._place_stud(seat.name, street, previous, cards)

    def _place_stud(self, name: str, street: str, previous: list[str], cards: list[str]) -> None:
        """A stud street's cards where fpdb reads them (``StudHand.join_holecards``)."""
        if street == "THIRD":
            self.hand.addPlayerCards(name, street, open=[cards[2]], closed=cards[:2])
        elif street == "SEVENTH" and name != self.hand.hero:
            # Only the hero's seventh card is read from the open slot, as a room shows it.
            self.hand.addPlayerCards(name, street, open=[], closed=cards)
        else:
            self.hand.addPlayerCards(name, street, open=cards, closed=previous)

    def _draw_deal(self, seat: _Seat, cards: list[str]) -> None:
        if self.street_index == 0:
            if self.acted_this_street or seat.name in self.dealt_this_street:
                raise self.fail("the hands are dealt once, before any action")
            self._check_deal_order(seat)
            self.dealt_this_street.add(seat.name)
            self._hole(seat, "DEAL", closed=cards)
            return
        # Cards drawn after this street's discards: kept cards stay closed, new ones open.
        if seat.name in self.dealt_this_street:
            raise self.fail(f"{seat.name} draws twice on one street")
        if len(cards) != self.awaiting[seat.name]:
            raise self.fail(f"{seat.name} draws {len(cards)} cards for {self.awaiting[seat.name]} discarded")
        if undrawn := self._undrawn():
            raise self.fail(f"replacements are dealt once everyone has drawn: {', '.join(undrawn)} has not")
        # Like the deal, from the first player still in to the last (those who discarded).
        expected = next(
            (
                other
                for other in self.seats
                if not other.folded and self.awaiting[other.name] and other.name not in self.dealt_this_street
            ),
            None,
        )
        if expected is not None and expected is not seat:
            raise self.fail(f"{seat.name} is dealt out of turn: {expected.name} is next")
        self.hand.drawReplacementEvidence[(self.street, seat.name)] = tuple(cards)
        self.awaiting[seat.name] = 0
        self.dealt_this_street.add(seat.name)
        kept = self.cards[seat.name]
        self.cards[seat.name] = [*kept, *cards]
        if _any_known([*kept, *cards]):
            self.hand.addHoleCards(self.street, seat.name, open=cards, closed=kept, dealt=seat.name == self.hand.hero)

    def _draw(self, seat: _Seat, text: str | None) -> None:
        if self.base != "draw":
            raise self.fail("only draw games stand pat or discard")
        # A draw opens the next street: after the deal, after this street's betting, or --
        # when everyone is all in and nobody bets -- when this player has drawn here already.
        if self.street_index == 0 or self.acted_this_street or seat.name in self.drew_this_street:
            self._next_street()
        expected = self._next_in_turn(
            self.last_drawer, lambda other: not other.folded and other.name not in self.drew_this_street
        )
        index = self.seats.index(seat)
        if expected is not None and expected != index:
            raise self.fail(f"{seat.name} draws out of turn: it is {self.seats[expected].name}'s turn")
        self.last_drawer = index
        self.drew_this_street.add(seat.name)
        discarded = self._cards(text) if text else []
        if not discarded:
            self.hand.addStandsPat(self.street, seat.name)
            return
        held = self.cards[seat.name]
        known = [card for card in discarded if card != "0x"]
        if len(set(known)) != len(known):
            raise self.fail(f"{seat.name} discards the same card twice")
        self.cards[seat.name] = self._discard(seat, held, discarded)
        # Every named card was this player's (held, or one of their unknown cards): it leaves
        # the hand for the discards, which a reshuffled stub may deal back.
        self.seen.difference_update(known)
        self.discarded.update(known)
        if known:
            self.hand.addDiscard(self.street, seat.name, len(discarded), " ".join(known))
        else:
            self.hand.addDiscard(self.street, seat.name, len(discarded))
        self.awaiting[seat.name] = len(discarded)

    def _discard(self, seat: _Seat, held: list[str], discarded: list[str]) -> list[str]:
        """What is left of *held* once *discarded* is gone.

        A named card leaves the hand itself -- or, when the deal did not say it, one of the
        hand's unknown cards; ``??`` takes one of the unknown cards.
        """
        remaining = list(held)
        for card in discarded:
            if card != "0x" and card in remaining:
                remaining.remove(card)
            elif "0x" in remaining:
                if card in self.seen:
                    raise self.fail(f"{seat.name} discards {card}, which is dealt elsewhere")
                remaining.remove("0x")
            elif card == "0x":
                raise self.fail(f"{seat.name} discards an unnamed card from a hand whose cards are all known")
            else:
                raise self.fail(f"{seat.name} discards {card}, which they do not hold")
        return remaining

    def _reconcile(self, seat: _Seat, dealt: list[str], shown: list[str]) -> list[str]:
        """The shown hand, checked against the deal: the cards it names are the dealt ones
        (in any order) or fill the deal's unknown or undealt cards.

        The result keeps the deal's order -- each card where it was dealt (down or up, on its
        street) -- the newly named cards filling its unknown and undealt places: a partly shown
        ``??Kd`` keeps a dealt ``As``, and ``KsAs`` over ``AsKs`` changes nothing.
        """
        # A replacement not dealt yet is a card of the hand too (the history stops early).
        pending = self.awaiting[seat.name]
        if dealt and len(shown) > len(dealt) + pending:
            raise self.fail(f"{seat.name} shows {len(shown)} cards for {len(dealt) + pending} dealt")
        # Fewer cards is a partial show (a cash game, as PokerKit plays it): the rest unknown.
        shown = shown + ["0x"] * (len(dealt) + pending - len(shown))
        named = [card for card in shown if card != "0x"]
        if len(set(named)) != len(named):
            raise self.fail(f"{seat.name} shows the same card twice")
        new = [card for card in named if card not in dealt]
        clash = [card for card in new if card in self.seen]
        if clash:
            raise self.fail(f"{seat.name} shows {' '.join(clash)}, which is dealt elsewhere")
        if dealt and len(new) > dealt.count("0x") + pending:
            raise self.fail(f"{seat.name} shows {' '.join(new)}, which the deal did not give them")
        self.seen.update(new)
        self.discarded.difference_update(new)
        if not dealt:
            return shown
        merged = [*dealt, *["0x"] * pending]  # a replacement not dealt yet has a place too
        for index, card in enumerate(shown):
            if card == "0x" or card in dealt:
                continue
            # A new card goes where it is shown when the deal left that place unknown, else
            # to the first place the deal left unknown.
            slot = index if merged[index] == "0x" else merged.index("0x")
            merged[slot] = card
        return merged

    def _show(self, seat: _Seat, text: str | None) -> None:
        if not text:
            # "sm" alone: the cards go back unseen, and the player's claim to the pot with them.
            self.hand.mucked.add(seat.name)
            seat.mucked = True
            return
        # "sm -" shows the cards the deal already named; anything else names them here.
        dealt = self.cards[seat.name]
        cards = list(dealt) if text == "-" else self._cards(text)
        merged = self._reconcile(seat, dealt, cards)
        # Showing is the fact of showing, whatever the cards say: fpdb records it in `shown`,
        # which the reports read (DerivedStats' `showed`) and the showdown section is written
        # from. A show of unknown cards -- "p1 sm ????" -- is still a show; the cardless "sm"
        # that mucks is told apart above. Nothing is placed: the cards stay as they were.
        self.hand.shown.add(seat.name)
        if not _any_known(merged):
            return
        self.cards[seat.name] = merged
        if self.base == "hold" and seat.name == self.hand.hero:
            # fpdb's hold'em show only flags the hero as shown, trusting the dealt cards.
            self.hand.addHoleCards("PREFLOP", seat.name, closed=merged, shown=True, dealt=True)
            return
        if self.base == "stud" and seat.name == self.hand.hero:
            # Likewise in stud: the shown cards go back into each street the deal filled.
            self.hand.shown.add(seat.name)
            for index, street in enumerate(("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")):
                dealt_to = 3 + index
                if len(merged) < dealt_to:
                    break
                if street == "SEVENTH" and seat.name in self.hand.sharedCard7Players:
                    continue
                cards = merged[:3] if index == 0 else [merged[dealt_to - 1]]
                self._place_stud(seat.name, street, merged[: dealt_to - len(cards)], cards)
            return
        if self.base == "stud":
            # Shown in an all-in runout, the hand may still get cards: fpdb places a stud show
            # by its streets, so it is recorded once every card is dealt (see build).
            self.hand.shown.add(seat.name)
            self.stud_shown.append(seat.name)
            return
        self.hand.addShownCards(merged, seat.name, shown=True)

    # -- results --------------------------------------------------------------------
    def _street_surplus(self) -> dict[str, Decimal]:
        """What the current street's top bettor put in above anyone else's bet on it.

        Bets, not whole contributions: antes are dead money nobody has to match. A forced
        post only counts as matched money in a fold-out -- when everybody folds to the big
        blind, the difference between the blinds is pot the big blind wins, not an uncalled
        bet returned to him. When someone is merely all in for less, nobody folded, and the
        difference is still returned to the top bettor. The surplus is therefore measured
        above the second-highest bet, and above the largest forced post too but only when
        every other player folded.
        """
        ordered = sorted(self.street_bets.items(), key=lambda item: item[1], reverse=True)
        (top, top_bet), (_second, second_bet) = ordered[0], ordered[1]
        floor = second_bet
        if all(seat.folded for seat in self.seats if seat.name != top):
            floor = max(second_bet, max(self.forced_bets.values(), default=Decimal(0)))
        return {top: top_bet - floor} if top_bet > floor else {}

    def _returned(self) -> dict[str, Decimal]:
        """Every uncalled bet of the hand: earlier streets' and the last one's."""
        returned = {name: amount for name, amount in self.uncalled.items() if amount > 0}
        for name, amount in self._street_surplus().items():
            returned[name] = returned.get(name, Decimal(0)) + amount
        return returned

    def _finished(self) -> bool:
        """Whether the actions reach the end of the hand: the last street dealt and closed."""
        if self.street_index != len(self.streets) - 1:
            return False
        if self.runout_start_street_index is not None:
            total_runout_deals = self.runout_board_count * (len(self.streets) - self.runout_start_street_index)
            if self.runout_deals_seen < total_runout_deals:
                return False
        live = [seat for seat in self.seats if not seat.folded]
        if self.base == "hold" and self.boards < len(_BOARD_SIZES):
            return False
        if self.base == "stud" and not {seat.name for seat in live} <= self.dealt_this_street:
            return False
        if self.base == "draw" and not {seat.name for seat in live} <= self.drew_this_street:
            return False
        if any(self.awaiting.values()):
            return False
        return self._street_closed()

    def _showdown_begun(self) -> bool:
        """Whether cards may be shown: the hand's end, or an all-in runout (nobody left to bet)."""
        if self._finished():
            return True
        if self.base == "draw":
            # Every draw changes the hand: it is shown once the last one is over.
            return False
        can_act = [seat for seat in self.seats if not seat.folded and seat.behind > 0]
        return len(can_act) <= 1 and self._street_closed() and not self._undealt()

    def _street_closed(self) -> bool:
        """Whether this street's betting is over: every player who can still act has had a
        turn and matched the bet -- one check on the river with the other player still to
        speak, or a flop dealt before the big blind's option, is a street left open."""
        can_act = [seat for seat in self.seats if not seat.folded and seat.behind > 0]
        matched = all(self.street_bets[seat.name] == self.level for seat in can_act)
        if len(can_act) <= 1:
            return matched
        return matched and all(seat.name in self.acted_players for seat in can_act)

    def _collect(self) -> None:
        # Whether the hand is over is decided by its actions, before any result is read:
        # PHH lets an ongoing hand carry zero winnings or its stacks so far.
        live = [seat for seat in self.seats if not seat.folded]
        if len(live) != 1 and not self._finished():
            raise self.fail("the history stops before the hand ends (a partial hand)", PARTIAL)
        collected = self._collected(live)
        returned = self._returned()
        available = sum((seat.contributed for seat in self.seats), Decimal(0))
        available -= sum(returned.values(), Decimal(0))
        total = sum(collected, Decimal(0))
        shares = collected
        gross_collectors: set[str] = set()
        if total > available:
            if self.data.get("winnings") is None:
                # Stack-derived and fold-out collections are already net of the
                # derived returns: an excess over the pot means the document
                # created chips, whatever the excess equals.
                raise self.fail(f"{total} is collected from a pot of {available}")
            # Some rooms announce a win gross: the winner's own uncalled bet comes back
            # inside the winnings. Accept that only when the excess is exactly the
            # collectors' own derived returns -- anything else would store a win nobody
            # paid for. The shares are checked net of those returns, but the winnings are
            # booked as announced, so the hand keeps the labeling the room used.
            collectors = {seat.name for seat, amount in zip(self.seats, collected, strict=True) if amount > 0}
            own = sum((returned.get(name, Decimal(0)) for name in collectors), Decimal(0))
            if total - available != own:
                # What is collected comes out of the pot (less the rake); fpdb would otherwise
                # grow the pot to match and store a win nobody paid for.
                raise self.fail(f"{total} is collected from a pot of {available}")
            shares = [
                amount - returned.get(seat.name, Decimal(0)) for seat, amount in zip(self.seats, collected, strict=True)
            ]
            gross_collectors = collectors
        self._check_shares(shares)
        if self.layered_antes:
            # With the antes inside the contributions, fpdb can no longer tell an unmatched
            # bet from the antes it sits on top of: the returns tracked here are applied.
            # A gross-announced collector's own return needs no booking: it is already
            # inside the winnings booked below, and booking it again would credit those
            # chips twice.
            for name, amount in returned.items():
                if name in gross_collectors:
                    continue
                self.hand.addUncalled(self.street, name, str(amount))
        for seat, amount in zip(self.seats, collected, strict=True):
            if amount > 0:
                self.hand.addCollectPot(seat.name, str(amount))

    def _check_shares(self, collected: list[Decimal]) -> None:
        """Refuse a player collecting more than the pots they are in hold."""
        eligible = self._eligible()
        for seat, amount in zip(self.seats, collected, strict=True):
            if amount > eligible[seat.name]:
                where = "a folded player" if seat.folded else "a mucked hand" if seat.mucked else "the pots they are in"
                raise self.fail(f"{seat.name} collects {amount}, more than {where} can win ({eligible[seat.name]})")
        # Together, too: the players capped at a pot can share it, not each take it whole.
        # Eligibility is nested (who put in more is in every pot of who put in less), so
        # checking each cap against all the players held to it is enough.
        for cap in sorted(set(eligible.values())):
            held = [amount for seat, amount in zip(self.seats, collected, strict=True) if eligible[seat.name] <= cap]
            if sum(held, Decimal(0)) > cap:
                raise self.fail(f"{sum(held, Decimal(0))} is collected from pots of {cap}")

    def _collected(self, live: list[_Seat]) -> list[Decimal]:
        """What each player collected: from winnings, from finishing stacks, or by a fold-out."""
        winnings = self.data.get("winnings")
        finishing = self.data.get("finishing_stacks")
        count = len(self.seats)
        if winnings is not None:
            collected = self._per_player("winnings", count)
        elif finishing is not None:
            returned = self._returned()
            finals = self._per_player("finishing_stacks", count)
            collected = [
                final - (seat.stack - seat.contributed + returned.get(seat.name, Decimal(0)))
                for seat, final in zip(self.seats, finals, strict=True)
            ]
            if any(amount < 0 for amount in collected):
                raise self.fail("finishing_stacks are lower than the betting allows")
        else:
            if len(live) != 1:
                raise self.fail(
                    "the hand reaches a showdown but gives no winnings or finishing_stacks: "
                    "its winners cannot be stated without guessing",
                    UNSUPPORTED,
                )
            pot = sum((seat.contributed for seat in self.seats), Decimal(0))
            pot -= sum(self._returned().values(), Decimal(0))
            collected = [pot if seat is live[0] else Decimal(0) for seat in self.seats]
        return collected

    def _eligible(self) -> dict[str, Decimal]:
        """The most each player could collect: the main and side pots they are in.

        Pots are cut at each player's net wager (antes aside, uncalled bets returned); a layer
        is won only by a player still in the hand who wagered at least that much. Antes are
        common money, as fpdb books them, which every player still in can win -- except in a
        trimmed hand with a short ante (#419), where they are part of the wager the pots are
        cut at. A folded player, or one who mucked, is eligible for nothing.
        """
        returned = self._returned()
        layered = self.layered_antes
        net = {
            seat.name: seat.contributed - (Decimal(0) if layered else seat.antes) - returned.get(seat.name, Decimal(0))
            for seat in self.seats
        }
        antes = Decimal(0) if layered else sum((seat.antes for seat in self.seats), Decimal(0))
        eligible = {seat.name: Decimal(0) if seat.folded or seat.mucked else antes for seat in self.seats}
        previous = Decimal(0)
        for level in sorted({amount for amount in net.values() if amount > 0}):
            layer = sum((min(amount, level) - min(amount, previous) for amount in net.values()), Decimal(0))
            for seat in self.seats:
                if not seat.folded and not seat.mucked and net[seat.name] >= level:
                    eligible[seat.name] += layer
            previous = level
        return eligible


class _PHHSource:
    """The ``hhc`` a Hand is built with: only its source path is read."""

    def __init__(self, in_path: str) -> None:
        self.in_path = in_path


class _PHHConfig:
    """Enough configuration to build a Hand outside the importer, when none is given."""

    def __init__(self, site_id: int = PHH_SITE_ID) -> None:
        self.site_id = site_id

    def get_site_id(self, sitename: str) -> int:
        return self.site_id

    def get_import_parameters(self) -> dict[str, Any]:
        return {"saveActions": True, "callFpdbHud": False, "cacheSessions": False, "publicDB": False}


def _hand_refusal(error: FpdbParseError, document: PHHDocument) -> PHHImportError:
    """``Hand.py``'s own refusal of a hand that does not add up, as the refusal of its source."""
    kind = PARTIAL if isinstance(error, FpdbHandPartial) else MALFORMED
    return PHHImportError(kind, f"{type(error).__name__}: {error}", source=document.where, hand=document.label)


def build_hand(
    document: PHHDocument,
    config: Any = None,
    taken: Mapping[str, str] | None = None,
    tournament: PHHTournamentContext | None = None,
    *,
    strict_validation: bool = False,
) -> Any:
    """The fpdb Hand a PHH hand describes, or :class:`PHHImportError` when it is refused.

    Any other exception is a failure of fpdb, not of the hand, and is left to the caller: one
    that reads many hands must catch it, or lose the hands after this one.

    *taken* is the PHH players already in the database, keyed by the name the unique index
    compares them under: a hand that names one of them with a different trailing run of spaces
    is refused rather than merged into them (see :func:`_storage_key`).
    """
    data = document.data
    if "variant" not in data:
        raise PHHImportError(MALFORMED, "missing required field 'variant'", source=document.where, hand=document.label)
    mapping = mapping_for(data["variant"], source=document.where, hand=document.label)
    try:
        builder = _Builder(document, mapping, config or _PHHConfig(), taken, tournament)
        builder.strict_validation = strict_validation
        hand = builder.build()
        hand._phh_diagnostics = list(builder.diagnostics)
        return hand
    except FpdbParseError as error:
        raise _hand_refusal(error, document) from error


# -- storing ----------------------------------------------------------------------------

_SITE_LOOKUP_SQL: Final = "SELECT name, code FROM Sites WHERE id = %s"
_SITE_INSERT_SQL: Final = "INSERT INTO Sites (id, name, code) VALUES (%s, %s, %s)"


def ensure_phh_site(db: Any) -> int:
    """The PHH data-source row of the Sites table, created when a database has none yet."""
    placeholder = db.sql.query.get("placeholder", "%s")
    cursor = db.get_cursor()
    cursor.execute(_SITE_LOOKUP_SQL.replace("%s", placeholder), (PHH_SITE_ID,))
    row = cursor.fetchone()
    if row is None:
        cursor.execute(_SITE_INSERT_SQL.replace("%s", placeholder), (PHH_SITE_ID, PHH_SITE_NAME, PHH_SITE_CODE))
        db.commit()
    elif tuple(row) != (PHH_SITE_NAME, PHH_SITE_CODE):
        # Another source holds the id: its hands must not be mixed with PHH's.
        raise PHHImportError(
            UNSUPPORTED, f"site id {PHH_SITE_ID} is {row[0]!r} ({row[1]!r}) in this database, not the PHH data source"
        )
    return PHH_SITE_ID


#: The PHH players a report filter offers: the files' heroes (``_hero``) first, then the most
#: active -- a dataset may hold thousands of players, so only the first of them.
_SOURCE_PLAYERS_SQL: Final = (
    "SELECT p.name FROM Players p JOIN HandsPlayers hp ON hp.playerId = p.id WHERE p.siteId = %s "
    "GROUP BY p.id, p.name, p.hero ORDER BY p.hero DESC, COUNT(*) DESC, p.name LIMIT 50"
)


#: The PHH players already stored, by the name the unique index compares them under. A player
#: is one row per ``(name, siteId)``; the collation is binary, so only a trailing space still
#: makes two names one row (see :func:`_storage_key`).
_STORED_PLAYER_NAMES_SQL: Final = "SELECT name FROM Players WHERE siteId = %s"


def _stored_player_names(cursor: Any, placeholder: str = "%s") -> dict[str, str]:
    """The PHH players the database holds, keyed by ``_storage_key`` of their stored name.

    ``insertPlayer`` upserts on the unique ``(name, siteId)`` index, so a hand naming ``Alice``
    where the database holds ``Alice `` is stored under that player's id on MySQL: the two
    hands' actions and winnings become one player's. Keyed as the index compares them, so a
    builder can refuse that hand rather than merge it. A name that differs in case or accent
    is a different player now, and is stored as one.
    """
    cursor.execute(_STORED_PLAYER_NAMES_SQL.replace("%s", placeholder), (PHH_SITE_ID,))
    return {_storage_key(str(name)): str(name) for (name,) in cursor.fetchall()}


def phh_source_players(cursor: Any, placeholder: str = "%s") -> list[str]:
    """The PHH players to offer in the report filters; none when no PHH hand is stored.

    PHH is a data source, not a room: it has no configured hero, so the filters list the
    players its hands hold, read from the database.
    """
    cursor.execute(_SITE_LOOKUP_SQL.replace("%s", placeholder), (PHH_SITE_ID,))
    row = cursor.fetchone()
    if row is None or tuple(row) != (PHH_SITE_NAME, PHH_SITE_CODE):
        return []
    cursor.execute(_SOURCE_PLAYERS_SQL.replace("%s", placeholder), (PHH_SITE_ID,))
    return [str(name) for (name,) in cursor.fetchall()]


class _ImportConfig(_PHHConfig):
    """The real configuration's import settings, with the PHH site id."""

    def __init__(self, config: Any) -> None:
        super().__init__()
        self.config = config

    def get_import_parameters(self) -> dict[str, Any]:
        getter = getattr(self.config, "get_import_parameters", None)
        parameters = dict(getter()) if callable(getter) else super().get_import_parameters()
        parameters["callFpdbHud"] = False
        return parameters

    def __getattr__(self, name: str) -> Any:
        return getattr(self.config, name)


#: Why a file is refused outright when ``Players.name`` has not been migrated yet.
_NAMES_NOT_BINARY = (
    "Players.name does not compare names byte for byte yet: the collation change could not run "
    "(another connection holds the table) and is retried on the next connection. A hand naming "
    "Alice and alice would file both seats in one player, so nothing was imported"
)


def _players_name_compares_binary(db: Any) -> bool:
    """Whether *db* keeps two names that differ only in case or accent as two players (#417).

    The importer's guard below assumes the unique ``(name, siteId)`` index compares names as
    written. The migration that makes it do so is best-effort, so the database is asked instead
    of taken on trust: one that cannot answer -- a stub in a test, a backend whose comparison is
    already binary -- is taken at its word.
    """
    check = getattr(db, "players_name_compares_binary", None)
    return True if not callable(check) else bool(check())


def import_file(
    db: Any,
    config: Any,
    path: str | Path,
    *,
    file_id: int = 0,
    on_stored: Callable[[list[Any]], None] | None = None,
    before_hand_commit: Callable[[Any, list[int]], None] | None = None,
    tournament: PHHTournamentContext | None = None,
    strict_validation: bool = False,
) -> PHHImportResult:
    """Import every hand of one PHH file into *db*; what was found and done.

    *on_stored* gets the ids of each hand right after its commit. The bulk buffers are emptied
    before every hand, so ``db.hids`` only ever holds the last one when this returns.
    """
    from fpdb_3_legacy.http_capture_hand_builder import import_fpdb_hand  # noqa: PLC0415

    started = time.monotonic()
    result = PHHImportResult()
    if tournament is None:
        try:
            tournament = _tournament_sidecar(path)
        except PHHImportError as error:
            result.add_failure(error)
            result.seconds = time.monotonic() - started
            return result
    if not _prepare_import_database(db, path, result):
        result.seconds = time.monotonic() - started
        return result
    build_config = _ImportConfig(config)
    # The players this database already holds, and the ones each hand adds to it as the file is
    # read: a hand that names one of them with a different trailing run of spaces is refused
    # rather than merged into them (the MySQL index would file both hands under one player).
    taken = _stored_player_names(db.get_cursor(), db.sql.query.get("placeholder", "%s"))
    for item in iter_documents(path):
        result.discovered += 1
        if isinstance(item, PHHImportError):
            result.add_failure(item)
            continue
        hand = _build_import_hand(item, build_config, taken, tournament, strict_validation)
        if isinstance(hand, PHHImportError):
            result.add_failure(hand)
            continue
        # The names as they will be stored, read before the store: a hand the database refuses
        # must not reserve them.
        names = [str(player[1]) for player in hand.players]
        # Each hand is stored and committed on its own: empty the shared bulk buffers first,
        # or the previous hand's rows would be inserted again.
        db.resetBulkCache()
        try:
            import_fpdb_hand(hand, db, file_id=file_id, before_commit=before_hand_commit)
        except FpdbHandDuplicate:
            result.duplicates += 1
            continue
        except Exception as error:  # noqa: BLE001 - one hand the database refuses must not stop the file.
            db.rollback()
            db.resetBulkCache()
            result.add_failure(_failure_record(error, item, "not stored: "))
            continue
        _notify_hand_stored(on_stored, db)
        _collect_hand_diagnostics(result, hand)
        for name in names:
            taken[_storage_key(name)] = name
        result.imported += 1
    result.seconds = time.monotonic() - started
    return result


def _failure_record(error: Exception, document: PHHDocument, step: str = "") -> PHHImportError:
    """What the import keeps of a hand it could not take: its refusal, or a failure of fpdb or
    of its database, whose traceback goes to the log."""
    if isinstance(error, PHHImportError):
        return error
    if isinstance(error, FpdbParseError):
        return _hand_refusal(error, document)
    log.error("PHH: failed on %s, hand %s", document.where, document.label, exc_info=error)
    reason = f"{step}{type(error).__name__}: {error}"
    return PHHImportError(INTERNAL, reason, source=document.where, hand=document.label)


def _build_import_hand(
    document: PHHDocument,
    config: Any,
    taken: Mapping[str, str],
    tournament: PHHTournamentContext | None,
    strict_validation: bool = False,
) -> Any | PHHImportError:
    try:
        return build_hand(document, config, taken, tournament, strict_validation=strict_validation)
    except Exception as error:  # noqa: BLE001 - one hand fpdb fails on must not stop the file.
        return _failure_record(error, document)


def _collect_hand_diagnostics(result: PHHImportResult, hand: Any) -> None:
    diagnostics = getattr(hand, "_phh_diagnostics", [])
    if diagnostics:
        result.diagnostics.extend(diagnostics)
        result.accepted_with_warnings += 1


def _notify_hand_stored(callback: Callable[[list[Any]], None] | None, db: Any) -> None:
    if callback is not None:
        callback(list(db.hids))


def _prepare_import_database(db: Any, path: str | Path, result: PHHImportResult) -> bool:
    if not _players_name_compares_binary(db):
        # Checked before writing: an older collation could merge distinct player names.
        result.add_failure(PHHImportError(UNSUPPORTED, _NAMES_NOT_BINARY, source=str(path)))
        return False
    try:
        ensure_phh_site(db)
    except PHHImportError as error:
        result.add_failure(PHHImportError(error.kind, error.reason, source=str(path)))
        return False
    return True


def _tournament_sidecar(path: str | Path) -> PHHTournamentContext | None:
    """Read explicit tournament identity from ``<file>.tournament.toml``, if present."""
    source = Path(path).with_suffix(".tournament.toml")
    if not source.exists():
        return None
    try:
        with source.open("rb") as file:
            document = tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise PHHImportError(MALFORMED, f"invalid tournament sidecar ({error})", source=str(source)) from None

    section = document.get("tournament")
    unexpected_sections = set(document) - {"tournament"}
    if unexpected_sections:
        raise PHHImportError(
            MALFORMED,
            f"unknown tournament sidecar tables: {', '.join(sorted(unexpected_sections))}",
            source=str(source),
        )
    if not isinstance(section, dict):
        raise PHHImportError(MALFORMED, "sidecar must contain a [tournament] table", source=str(source))
    unexpected = set(section) - {"number", "name", "buyin", "fee", "currency"}
    if unexpected:
        raise PHHImportError(
            MALFORMED, f"unknown tournament sidecar fields: {', '.join(sorted(unexpected))}", source=str(source)
        )
    number, name = section.get("number"), section.get("name")
    if not isinstance(number, str) or not number.strip():
        raise PHHImportError(MALFORMED, "tournament.number must be a non-empty string", source=str(source))
    if name is not None and not isinstance(name, str):
        raise PHHImportError(MALFORMED, "tournament.name must be a string", source=str(source))
    buyin = _sidecar_amount(section, "buyin", source)
    fee = _sidecar_amount(section, "fee", source)
    currency = section.get("currency")
    if not isinstance(currency, str) or currency not in _ISO_4217:
        raise PHHImportError(MALFORMED, "tournament.currency must be a three-letter ISO 4217 code", source=str(source))
    return PHHTournamentContext(number.strip(), buyin, fee, currency, name)


def _sidecar_amount(section: Mapping[str, Any], key: str, source: Path) -> Decimal:
    value = section.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise PHHImportError(MALFORMED, f"tournament.{key} must be a number", source=str(source))
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise PHHImportError(MALFORMED, f"tournament.{key} must be a finite amount", source=str(source)) from None
    if not amount.is_finite() or amount < 0:
        raise PHHImportError(MALFORMED, f"tournament.{key} must be a non-negative finite amount", source=str(source))
    return amount
