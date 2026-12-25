"""Build the reviewed local package of a validated preview (#1631).

The archive is made from an explicit allowlist: the staged, reviewed outputs the
user selected, under names this module chooses, plus a manifest made of counts,
local ordinals and words of this module's own. Originals, the private mapping,
source identifiers and paths, logs and anything else that merely sits next to the
outputs have no way in.

Only the bytes of the preview are published: each output and each source must
still have the fingerprint recorded then. Before the package appears at its
destination it is reopened, compared byte for byte with the reviewed copies,
parsed again and checked against the sources by the integrity stage. Nothing is
ever sent anywhere, and nothing here turns a private history into a test fixture.

:func:`list_hands` reads text only, so the dialog can call it without loading a
converter. :func:`build_package` loads one and belongs in the worker process.
"""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import re
import stat
import tempfile
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    FileResult,
    FileState,
    Finding,
    HandEntry,
    IdentityPlan,
    IdRegistry,
    PackageResult,
    PreviewResult,
    Profile,
    Progress,
    Selection,
    Severity,
    TransformContext,
    blocks,
)
from fpdb_3_legacy.hh_batch.policy_pokerstars import is_grammar_like

HANDLING = "Private handoff only; public reuse and CI need separate approval."
MANIFEST_NAME = "manifest.json"
MANIFEST_SCHEMA = 1
REPOSITORY = Path(__file__).resolve().parents[2]

#: The collection codes of #1619.
CASE_CODES: frozenset[str] = frozenset(
    [f"S{n:02d}" for n in range(1, 21)] + [f"D{n:02d}" for n in range(1, 21)] + [f"M{n:02d}" for n in range(1, 5)],
)
#: Codes that ask for consecutive hands, and the one that asks for a game change.
CONSECUTIVE_CODES: frozenset[str] = frozenset({"M02", "M04"})
GAME_CHANGE_CODE = "M02"
GAME_CHANGE_MAX_HANDS = 5

#: Everything an offer may say besides the case code: a closed list of keys and of
#: values, so that nothing typed or read from a file can travel in it.
DESCRIPTOR_CHOICES: Mapping[str, tuple[str, ...]] = {
    "room": ("PokerStars",),
    "game": (
        "HORSE",
        "HOSE",
        "8-Game",
        "Triple Stud",
        "Mixed",
        "Stud",
        "Stud Hi/Lo",
        "Razz",
        "Hold'em",
        "Omaha",
        "Omaha Hi/Lo",
        "2-7 Triple Draw",
        "2-7 Single Draw",
        "5 Card Draw",
        "Badugi",
    ),
    "format": ("tournament", "cash"),
    "limit": ("FL", "PL", "NL", "mixed"),
    "stakes": ("micro stakes", "low stakes", "mid stakes", "high stakes"),
    "year": tuple(str(year) for year in range(2005, 2031)),
    "language": ("English",),
}

# Archived transcripts indent every line by one space.
_HAND_HEADER = re.compile(r"^ ?PokerStars (?:Home Game |Zoom )?(?:Hand|Game) #(?P<hand>[0-9]+):", re.MULTILINE)
_SUMMARY_HEADER = re.compile(r"PokerStars Tournament #[0-9]+,")
_TOURNAMENT = re.compile(r"Tournament #(?P<id>[0-9]+)")
# The lines a transcript may carry outside its hands: an archive's title, request
# and separators. A source may say more on them than a reviewed copy may keep.
_SEPARATOR = r"\*{3,} # [0-9]{1,6} \*{3,}"
_SOURCE_HEADING = rf" ?(?:{_SEPARATOR}|transcript for tournament #[0-9]+.*|(?:transcript )?requested by.*|requester:.*)"
_TRAILING_HEADING = re.compile(
    rf"^{_SOURCE_HEADING}[ \t\r]*(?:\n(?:[ \t\r]*|{_SOURCE_HEADING}[ \t\r]*))*\Z",
    re.IGNORECASE | re.MULTILINE,
)
_PUBLISHED_HEADING = re.compile(
    rf" ?(?:{_SEPARATOR}|transcript for tournament #(?P<id>[0-9]+))?[ \t\r]*",
    re.IGNORECASE,
)
_SEAT = re.compile(r"^ ?Seat [0-9]+: .+ \(.+ in chips", re.MULTILINE)
_SUMMARY_SECTION = re.compile(r"^ ?\*\*\* SUMMARY \*\*\*", re.MULTILINE)
_TOTAL_POT = re.compile(r"^ ?Total pot ", re.MULTILINE)
_ARCHIVED = re.compile(rf"^ ?{_SEPARATOR}[ \t\r]*$", re.MULTILINE)
_GAMES: Mapping[str, str] = {
    "7 card stud hi/lo": "studhilo",
    "7 card stud": "studhi",
    "razz": "razz",
    "6+ hold'em": "6_holdem",
    "hold'em": "holdem",
    "5 card omaha hi/lo": "5_omaha8",
    "5 card omaha": "5_omahahi",
    "6 card omaha hi/lo": "6_omaha8",
    "6 card omaha": "6_omahahi",
    "omaha hi/lo": "omahahilo",
    "omaha": "omahahi",
    "courchevel hi/lo": "cour_hilo",
    "courchevel": "cour_hi",
    "triple draw 2-7 lowball": "27_3draw",
    "single draw 2-7 lowball": "27_1draw",
    "5 card draw": "fivedraw",
    "badugi": "badugi",
}
_GAME = re.compile(
    "(?P<game>" + "|".join(re.escape(name) for name in sorted(_GAMES, key=len, reverse=True)) + ")"
    r" (?:no limit|pot limit|fixed limit|limit)",
    re.IGNORECASE,
)
_GAME_CATEGORIES = frozenset(_GAMES.values())
_OUTPUT_SUFFIXES = (".txt", ".xml")
# Source identifiers shorter than this (a table number) also occur as amounts.
_SWEPT_ID_LENGTH = 6


@dataclass(frozen=True)
class _Block:
    text: str
    hand_id: str
    game: str

    @property
    def body(self) -> str:
        """The hand and its blank lines, without a heading that belongs to the next one."""
        return _TRAILING_HEADING.sub("", self.text)

    @property
    def tournament(self) -> str:
        match = _TOURNAMENT.search(self.text.partition("\n")[0])
        return match.group("id") if match else ""

    @property
    def complete(self) -> bool:
        return (
            len(_SEAT.findall(self.text)) >= 2
            and _SUMMARY_SECTION.search(self.text) is not None
            and _TOTAL_POT.search(self.text) is not None
        )


@dataclass(frozen=True)
class _Reviewed:  # pylint: disable=too-many-instance-attributes
    """One staged output, read once."""

    ordinal: int
    kind: str
    # The local ordinal of each block, in the numbering of the preview.
    numbers: tuple[int, ...]
    raw: bytes
    bom: bytes
    codec: str
    text: str
    blocks: tuple[_Block, ...]
    preamble: str
    suffix: str

    @property
    def is_summary(self) -> bool:
        return not self.blocks and self.kind != "transcript" and _SUMMARY_HEADER.match(self.text.lstrip()) is not None

    def block(self, number: int) -> _Block:
        return self.blocks[self.numbers.index(number)]

    def extract(self, ordinals: Sequence[int]) -> str:
        """Whole hands cut from the file, as a converter can read them on their own."""
        return _hands_text([self.block(number) for number in ordinals], self.text)

    @property
    def heading_reviewable(self) -> bool:
        """Whether what lies outside the hands is only a masked title and separators."""
        outside = [self.preamble, *(block.text[len(block.body) :] for block in self.blocks)]
        tournaments = {block.tournament for block in self.blocks}
        for line in "\n".join(outside).split("\n"):
            match = _PUBLISHED_HEADING.fullmatch(line)
            if match is None or (match["id"] and match["id"] not in tournaments):
                return False
        return True


@dataclass(frozen=True)
class _Entry:
    """One history of the archive."""

    name: str
    source: _Reviewed
    ordinals: tuple[int, ...]  # () for a tournament summary
    whole: bool
    codes: Mapping[str, tuple[int, ...]]
    data: bytes


# --- reading the staged outputs ----------------------------------------------


def _result_of(preview: PreviewResult, file_ordinal: int) -> FileResult:
    found = [result for result in preview.report.files if result.ordinal == file_ordinal]
    if len(found) != 1:
        raise BatchError("package.unknown_file", file=file_ordinal)
    result = found[0]
    if result.state is not FileState.VALIDATED or blocks(result.findings):
        raise BatchError("package.file_not_validated", file=file_ordinal)
    return result


def _staged_path(preview: PreviewResult, result: FileResult) -> Path:
    """The staged output of one result, refusing anything outside ``out``."""
    unsafe = BatchError("package.unsafe_entry", file=result.ordinal)
    name = result.output_name
    relative = PurePosixPath(name)
    if (  # pylint: disable=too-many-boolean-expressions
        preview.staging_dir is None
        or not name
        or "\\" in name
        or "\0" in name
        or relative.is_absolute()
        or any(part.startswith(".") or ":" in part for part in relative.parts)
        or relative.suffix.lower() not in _OUTPUT_SUFFIXES
    ):
        raise unsafe
    current = preview.staging_dir / "out"
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        if current.is_symlink():
            raise unsafe
    return current


def _read_regular(path: Path, ordinal: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise BatchError("package.unsafe_entry", file=ordinal)
            return handle.read()
    except OSError:
        raise BatchError("package.staged_output_missing", file=ordinal) from None


def _decode(raw: bytes, ordinal: int) -> tuple[bytes, str, str]:
    """Split a file into its BOM, the codec that writes it back and its text."""
    bom = b"\xef\xbb\xbf"
    candidates: tuple[tuple[bytes, str], ...]
    if raw.startswith(bom):
        candidates = ((bom, "utf-8"),)
    elif raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        candidates = ((b"", "utf-16"),)
    else:
        candidates = ((b"", "utf-8"), (b"", "cp1252"))
    for prefix, codec in candidates:
        try:
            return prefix, codec, raw[len(prefix) :].decode(codec)
        except UnicodeDecodeError:
            continue
    raise BatchError("package.unreadable_output", file=ordinal)


def _game_of(header: str) -> str:
    match = _GAME.search(header)
    return _GAMES[match.group("game").lower()] if match else ""


def _split(text: str) -> tuple[_Block, ...]:
    """Cut a transcript before each hand header; blank lines stay with their hand."""
    starts = list(_HAND_HEADER.finditer(text))
    ends = [match.start() for match in starts[1:]] + [len(text)]
    return tuple(
        _Block(
            text=text[match.start() : end],
            hand_id=match.group("hand"),
            game=_game_of(text[match.start() : end].partition("\n")[0]),
        )
        for match, end in zip(starts, ends[: len(starts)], strict=True)
    )


def _hands_text(blocks: Sequence[_Block], source: str) -> str:
    """The hands of these blocks as a converter reads them, without an archive's indent."""
    text = "".join(block.body for block in blocks)
    if _ARCHIVED.search(source):
        text = "\n".join(line.removeprefix(" ") for line in text.split("\n"))
    return text


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _review(preview: PreviewResult, file_ordinal: int) -> _Reviewed:
    result = _result_of(preview, file_ordinal)
    if result.room not in ("", "PokerStars"):
        raise BatchError("package.format_unsupported", file=file_ordinal)
    path = _staged_path(preview, result)
    raw = _read_regular(path, file_ordinal)
    if preview.output_sha256.get(file_ordinal) != _sha256(raw):
        # Not the bytes that were reviewed, or nothing to tell that they are.
        raise BatchError("package.output_changed", file=file_ordinal)
    bom, codec, text = _decode(raw, file_ordinal)
    hand_blocks = _split(text)
    if hand_blocks and len(hand_blocks) != result.hands:
        raise BatchError("package.hand_count_mismatch", file=file_ordinal)
    listed = [entry for entry in preview.hands if entry.file_ordinal == file_ordinal]
    numbers = tuple(entry.hand_ordinal for entry in listed) or tuple(range(1, len(hand_blocks) + 1))
    if len(set(numbers)) != len(numbers) or len(numbers) != len(hand_blocks):
        raise BatchError("package.hand_count_mismatch", file=file_ordinal)
    if listed:
        # The converter's category, held to the ones this module knows.
        hand_blocks = tuple(
            replace(block, game=entry.game if entry.game in _GAME_CATEGORIES else block.game)
            for block, entry in zip(hand_blocks, listed, strict=True)
        )
    return _Reviewed(
        ordinal=file_ordinal,
        kind=result.kind,
        numbers=numbers,
        raw=raw,
        bom=bom,
        codec=codec,
        text=text,
        blocks=hand_blocks,
        preamble=text[: len(text) - sum(len(block.text) for block in hand_blocks)] if hand_blocks else "",
        suffix=path.suffix.lower(),
    )


def list_hands(preview: PreviewResult, file_ordinal: int) -> list[HandEntry]:
    """The hands of one validated file, by local ordinal.

    Those of the preview when it lists them, else read from the reviewed text
    and numbered from 1. Empty for a file that can only be taken whole.
    """
    _result_of(preview, file_ordinal)
    listed = [entry for entry in preview.hands if entry.file_ordinal == file_ordinal]
    if listed:
        return listed
    reviewed = _review(preview, file_ordinal)
    return [
        HandEntry(file_ordinal, number, block.game)
        for number, block in zip(reviewed.numbers, reviewed.blocks, strict=True)
    ]


def _verified_sources(preview: PreviewResult) -> dict[int, bytes]:
    """The bytes of every validated source, unchanged since the preview.

    Identities are batch-wide, so one changed source makes the whole preview stale.
    """
    items = {item.ordinal: item for item in preview.items}
    sources = {}
    for result in preview.report.files:
        if result.state is not FileState.VALIDATED:
            continue
        item = items.get(result.ordinal)
        try:
            data = None if item is None else item.path.read_bytes()
        except OSError:
            data = None
        if item is None or data is None or not item.sha256 or _sha256(data) != item.sha256:
            raise BatchError("package.source_changed", file=result.ordinal)
        sources[result.ordinal] = data
    return sources


# --- selection ----------------------------------------------------------------


def _ordinals_of(selection: Selection, reviewed: _Reviewed) -> tuple[int, ...]:
    if selection.hand_ordinals is None:
        return reviewed.numbers
    if not reviewed.numbers:
        raise BatchError("package.extraction_unsupported", file=reviewed.ordinal)
    if not selection.hand_ordinals:
        raise BatchError("package.empty_selection", file=reviewed.ordinal)
    if any(
        isinstance(number, bool) or not isinstance(number, int) or number not in reviewed.numbers
        for number in selection.hand_ordinals
    ):
        raise BatchError("package.unknown_hand", file=reviewed.ordinal)
    return tuple(sorted(set(selection.hand_ordinals)))


def _check_window(code: str, ordinals: tuple[int, ...], reviewed: _Reviewed) -> list[Finding]:
    """Hold a code that asks for consecutive hands to its word."""
    if code not in CONSECUTIVE_CODES:
        return []
    if not ordinals or ordinals[-1] - ordinals[0] + 1 != len(ordinals):
        raise BatchError("package.window_not_consecutive", file=reviewed.ordinal, case=code)
    window = [reviewed.block(number) for number in ordinals]
    if len({block.tournament for block in window}) != 1:
        raise BatchError("package.window_across_tournaments", file=reviewed.ordinal, case=code)
    if code != GAME_CHANGE_CODE:
        return []
    games = [block.game for block in window]
    if "" in games or len(set(games)) < 2:
        raise BatchError("package.window_without_game_change", file=reviewed.ordinal, case=code)
    if len(ordinals) <= GAME_CHANGE_MAX_HANDS:
        return []
    return [
        Finding(
            "package.window_longer_than_requested",
            Severity.WARNING,
            file_ordinal=reviewed.ordinal,
            params={"hands": len(ordinals)},
        ),
    ]


@dataclass
class _Choice:
    """What the selections ask of one file."""

    source: _Reviewed
    ordinals: set[int] = field(default_factory=set)
    whole: bool = False
    codes: dict[str, set[int]] = field(default_factory=dict)


def _choose(preview: PreviewResult, selections: Sequence[Selection]) -> tuple[dict[int, _Choice], list[Finding]]:
    """Gather the selections per file, each one checked on its own."""
    if not selections:
        raise BatchError("package.empty_selection")
    findings: list[Finding] = []
    choices: dict[int, _Choice] = {}
    for selection in selections:
        if selection.code and selection.code not in CASE_CODES:
            raise BatchError("package.invalid_code")
        number = selection.file_ordinal
        choice = choices.get(number)
        if choice is None:
            choice = choices[number] = _Choice(_review(preview, number))
        if not choice.source.blocks and not choice.source.is_summary:
            raise BatchError("package.format_unsupported", file=number)
        ordinals = _ordinals_of(selection, choice.source)
        findings += _check_window(selection.code, ordinals, choice.source)
        choice.ordinals.update(ordinals)
        choice.whole = choice.whole or selection.hand_ordinals is None
        if selection.code:
            choice.codes.setdefault(selection.code, set()).update(ordinals)
    return choices, findings


def _entry(number: int, choice: _Choice) -> _Entry:
    """The archive member of one file: its own bytes, or whole hands cut from them."""
    source = choice.source
    ordinals = tuple(sorted(choice.ordinals))
    if source.blocks and not source.heading_reviewable:
        raise BatchError("package.unrecognised_heading", file=number)
    if any(not source.block(n).complete for n in ordinals):
        raise BatchError("package.incomplete_hand", file=number)
    whole = choice.whole or len(ordinals) == len(source.numbers)
    return _Entry(
        name=f"hands/file-{number:04d}{source.suffix}",
        source=source,
        ordinals=ordinals,
        whole=whole,
        codes={code: tuple(sorted(hands)) for code, hands in sorted(choice.codes.items())},
        data=source.raw if whole else source.bom + source.extract(ordinals).encode(source.codec),
    )


def _plan(preview: PreviewResult, selections: Sequence[Selection]) -> tuple[list[_Entry], list[Finding]]:
    choices, findings = _choose(preview, selections)
    return [_entry(number, choices[number]) for number in sorted(choices)], findings


# --- manifest and offer --------------------------------------------------------


def _manifest(preview: PreviewResult, entries: Sequence[_Entry]) -> bytes:
    """What the archive holds. Masked and retained categories stay in the local report."""
    files = []
    for entry in entries:
        games: dict[str, int] = {}
        for number in entry.ordinals:
            game = entry.source.block(number).game or "unknown"
            games[game] = games.get(game, 0) + 1
        files.append(
            {
                "name": entry.name,
                "kind": "hands" if entry.ordinals else "tournament_summary",
                "whole_file": entry.whole,
                "hands": len(entry.ordinals),
                # Ordinals in the reviewed local file, not identifiers of the room.
                "hand_ordinals": list(entry.ordinals),
                "games": games,
                "codes": {code: list(hands) for code, hands in entry.codes.items()},
            },
        )
    document = {
        "schema": MANIFEST_SCHEMA,
        "kind": "fpdb-hand-history-private-handoff",
        "handling": HANDLING,
        "profile": str(preview.report.profile),
        "files": files,
    }
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def offer_text(code: str, descriptors: dict) -> str:
    """The short offer a contributor may post on #1619, if they choose to.

    It holds the case code and the descriptors the user approved, nothing else.
    A rejected value is never repeated in the error.
    """
    if code not in CASE_CODES:
        raise BatchError("package.invalid_code")
    if any(key not in DESCRIPTOR_CHOICES for key in descriptors):
        raise BatchError("package.descriptor_rejected", field="unknown")
    parts = [code]
    for key in DESCRIPTOR_CHOICES:  # pylint: disable=consider-using-dict-items
        if key not in descriptors:
            continue
        value = descriptors[key]
        if not isinstance(value, str) or value not in DESCRIPTOR_CHOICES[key]:
            raise BatchError("package.descriptor_rejected", field=key)
        parts.append(value)
    parts.append("private handoff offered")
    return " · ".join(parts)


def _offers(entries: Sequence[_Entry], descriptors: dict | None) -> str:
    if descriptors is None:
        return ""
    codes = sorted({code for entry in entries for code in entry.codes})
    if not codes:
        raise BatchError("package.offer_needs_code")
    return "\n".join(offer_text(code, descriptors) for code in codes)


# --- safety checks -------------------------------------------------------------


def _private_patterns(preview: PreviewResult) -> list[re.Pattern[str]]:
    """What must not be found anywhere in the archive: the originals we know."""
    patterns: list[str] = []
    for kind, table in preview.mapping.items():
        for original, replacement in table.items():
            if not original or original == replacement:
                continue
            if kind in ("names", "tokens"):
                # "Hand", "Rake" or "100" are also written by every hand. The
                # policy checked the name fields; a text search would refuse all.
                if is_grammar_like(original):
                    continue
                patterns.append(rf"(?<![\w-]){re.escape(original)}(?![\w-])")
            elif len(original) >= _SWEPT_ID_LENGTH:
                patterns.append(rf"(?<![0-9A-Za-z]){re.escape(original)}(?![0-9A-Za-z])")
    hero = preview.hero
    if hero and preview.mapping.get("names", {}).get(hero) != hero and not is_grammar_like(hero):
        patterns.append(rf"(?<![\w-]){re.escape(hero)}(?![\w-])")
    paths = [preview.staging_dir, preview.options.mapping_path, Path.home()]
    for item in preview.items:
        paths += [item.path, item.path.parent]
        if item.sha256:
            patterns.append(re.escape(item.sha256))
    # A path of one component ("/", "incoming") says nothing and matches too much.
    patterns += [re.escape(str(path)) for path in paths if path is not None and len(path.parts) > 2]
    return [re.compile(pattern) for pattern in patterns]


def _sweep(preview: PreviewResult, entries: Sequence[_Entry]) -> None:
    patterns = _private_patterns(preview)
    for entry in entries:
        text = _decode(entry.data, entry.source.ordinal)[2]
        if any(pattern.search(text) for pattern in patterns):
            raise BatchError("package.private_value_found", file=entry.source.ordinal)


def _check_destination(preview: PreviewResult, destination: Path) -> None:
    if destination.suffix.lower() != ".zip" or not destination.parent.is_dir():
        raise BatchError("package.destination_invalid")
    if os.path.lexists(destination):
        raise BatchError("package.destination_exists")
    resolved = destination.parent.resolve() / destination.name
    if resolved.is_relative_to(REPOSITORY):
        raise BatchError("package.destination_in_repository")
    if preview.staging_dir is None or resolved.is_relative_to(preview.staging_dir.resolve()):
        raise BatchError("package.destination_invalid")
    if any(resolved.is_relative_to(item.path.resolve().parent) for item in preview.items):
        raise BatchError("package.destination_in_input")
    _check_selected_roots(preview, destination)


def _check_selected_roots(preview: PreviewResult, destination: Path) -> None:
    """Stay out of the folders the user selected, which may hold no source directly.

    The staging stage records them; without it, the folders of the sources,
    checked by the caller, are all that is known.
    """
    try:
        staging = importlib.import_module("fpdb_3_legacy.hh_batch.staging")
    except ImportError:
        return
    try:
        staging.check_destination(preview, destination)
    except BatchError as error:
        inside = error.code == "save.destination_inside_input"
        raise BatchError("package.destination_in_input" if inside else "package.destination_invalid") from None


# --- reopening and reparsing ---------------------------------------------------


def _write_archive(path: Path, members: Sequence[tuple[str, bytes]], check: Callable[[], None]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members:
            check()
            # A fixed date and mode: the archive says nothing about this machine.
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(info, data)


def _reopen(content: bytes, members: Sequence[tuple[str, bytes]]) -> dict[str, bytes]:
    """Read the built archive back and require exactly the planned members."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = archive.namelist()
            found = {name: archive.read(name) for name in names}
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise BatchError("package.reopen_failed") from None
    if names != [name for name, _ in members] or any(found[name] != data for name, data in members):
        raise BatchError("package.reopen_failed")
    return found


def _integrity_stage() -> Any:
    try:
        return importlib.import_module("fpdb_3_legacy.hh_batch.integrity")
    except ImportError:
        # Unable to check is not the same as checked.
        raise BatchError("package.validator_unavailable") from None


def _context(preview: PreviewResult) -> TransformContext:
    """What the preview applied to the sources."""
    return TransformContext(
        identities=IdentityPlan(aliases=dict(preview.mapping.get("names", {})), hero=preview.hero),
        ids=IdRegistry({kind: dict(preview.mapping.get(kind, {})) for kind in ("hand", "tournament", "table")}),
        time_shift=preview.time_shift,
    )


def _plain(text: str) -> str:
    return text.replace("\r\n", "\n")


def _parse_hands(anonymizer: Any, config: Any, path: Path, blocks_expected: Sequence[_Block]) -> list[Any]:
    """Parse ``path`` and require one hand per block, the same ones, in order."""
    parsed = anonymizer._parse(anonymizer.get_parser_class("PokerStars"), config, path)
    hands = list(parsed.hands)
    if parsed.failed or [str(hand.handid) for hand in hands] != [block.hand_id for block in blocks_expected]:
        raise BatchError("package.reparse_failed")
    return hands


def _require_verified(findings: Sequence[Finding], entry_of: Mapping[int, _Entry]) -> list[Finding]:
    """Raise on the first blocker; give the others back in the preview's numbering.

    The integrity stage counts hands from 0 within the text it was given, which
    here is the extract.
    """
    renumbered = []
    for finding in findings:
        entry = entry_of.get(finding.file_ordinal) if finding.file_ordinal is not None else None
        position = finding.hand_ordinal
        hand = None
        if entry is not None and position is not None and 0 <= position < len(entry.ordinals):
            hand = entry.ordinals[position]
        renumbered.append(replace(finding, hand_ordinal=hand))
    for finding in renumbered:
        if finding.severity is Severity.BLOCKER:
            params: dict[str, int | str] = {"first": finding.code}
            if finding.file_ordinal is not None:
                params["file"] = finding.file_ordinal
            if finding.hand_ordinal is not None:
                params["hand"] = finding.hand_ordinal
            raise BatchError("package.revalidation_failed", **params)
    return renumbered


def _revalidate(
    preview: PreviewResult,
    entries: Sequence[_Entry],
    sources: Mapping[int, bytes],
    reopened: Mapping[str, bytes],
    work: Path,
    step: Callable[[int, int], None],
) -> list[Finding]:
    """Parse what was packaged and have the integrity stage compare it to its source.

    Hands and text are cut identically on both sides. A tournament summary holds
    no hand, and must belong to hands of the same package.
    """
    integrity = _integrity_stage()
    anonymizer = importlib.import_module("fpdb_3_legacy.anonymize_hh")
    config = anonymizer._temp_config(work)
    context = _context(preview)
    findings: list[Finding] = []
    checks: list[tuple[list[Any], list[Any], str, str, int]] = []
    entry_of = {entry.source.ordinal: entry for entry in entries}
    for done, entry in enumerate(entries):
        number = entry.source.ordinal
        step(done, number)
        try:
            check = _sides(anonymizer, config, context, entry, sources[number], reopened[entry.name], work)
            found = integrity.verify_file(
                check[0], check[1], context, before_text=check[2], after_text=check[3], file_ordinal=number
            )
        except BatchError as error:
            raise BatchError(error.code, file=number) from None
        except Exception:
            # A converter or validator message may quote the hand: drop it.
            raise BatchError("package.reparse_failed", file=number) from None
        checks.append(check)
        findings += _require_verified([replace(finding, file_ordinal=number) for finding in found], entry_of)
    try:
        across = integrity.verify_batch(checks, context)
    except Exception:
        raise BatchError("package.reparse_failed") from None
    return findings + _require_verified(across, entry_of)


def _sides(
    anonymizer: Any,
    config: Any,
    context: TransformContext,
    entry: _Entry,
    source: bytes,
    packaged: bytes,
    work: Path,
) -> tuple[list[Any], list[Any], str, str, int]:
    """The hands and text of one member and of the part of its source it came from."""
    number = entry.source.ordinal
    source_text = _decode(source, number)[2]
    packaged_text = _decode(packaged, number)[2]
    if not entry.ordinals:
        return [], [], _plain(source_text), _plain(packaged_text), number
    positions = [entry.source.numbers.index(n) for n in entry.ordinals]
    source_blocks, selected = _split(source_text), _split(packaged_text)
    if len(source_blocks) != len(entry.source.blocks) or len(selected) != len(positions):
        raise BatchError("package.source_mismatch")
    # A converter counts a heading as a hand it could not read: parse hands only.
    source_path = work / f"source-{number:04d}{entry.source.suffix}"
    packaged_path = work / f"packaged-{number:04d}{entry.source.suffix}"
    source_path.write_bytes(_hands_text(source_blocks, source_text).encode("utf-8"))
    packaged_path.write_bytes(_hands_text(selected, packaged_text).encode("utf-8"))
    originals = [source_blocks[position] for position in positions]
    renamed = context.ids.tables["hand"]
    if any(renamed.get(old.hand_id, new.hand_id) != new.hand_id for old, new in zip(originals, selected, strict=True)):
        raise BatchError("package.source_mismatch")
    every_source_hand = _parse_hands(anonymizer, config, source_path, source_blocks)
    return (
        [every_source_hand[position] for position in positions],
        _parse_hands(anonymizer, config, packaged_path, selected),
        _plain(_hands_text(originals, source_text)),
        _plain(_hands_text(selected, packaged_text)),
        number,
    )


# --- publication ---------------------------------------------------------------


def _link_new(temporary: Path, destination: Path) -> None:
    """Give ``temporary`` its final name without ever replacing a file."""
    if os.name == "nt":
        os.rename(temporary, destination)  # refuses an existing name on Windows
        return
    try:
        os.link(temporary, destination)
    except FileExistsError:
        raise
    except OSError:
        # No hard links on this filesystem (FAT, some network shares).
        if os.path.lexists(destination):
            raise FileExistsError from None
        os.replace(temporary, destination)


def _publish(content: bytes, destination: Path, check: Callable[[], None]) -> None:
    descriptor, name = tempfile.mkstemp(prefix=".fpdb-package-", suffix=".tmp", dir=destination.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        check()  # the last moment a cancellation can leave nothing behind
        try:
            _link_new(temporary, destination)
        except FileExistsError:
            raise BatchError("package.destination_exists") from None
    finally:
        temporary.unlink(missing_ok=True)


def build_package(
    preview: PreviewResult,
    selections: Sequence[Selection],
    destination_zip: Path,
    *,
    descriptors: dict | None = None,
    progress: Callable[[Progress], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> PackageResult:
    """Write the private handoff package of the selection, or nothing at all.

    ``descriptors`` is the user's opt-in to an offer text: ``None`` produces
    none, a dictionary (possibly empty) one line per case code of the selection.

    Raises :class:`BatchError` with a ``package.`` code. On any failure or
    cancellation no file exists at ``destination_zip``.
    """

    def check() -> None:
        if should_cancel is not None and should_cancel():
            raise BatchError("package.cancelled")

    report = preview.report
    if report.profile is not Profile.CONTRIBUTOR:
        # The developer fixture profile keeps the room's identifiers.
        raise BatchError("package.profile_not_packageable")
    if not report.ready:
        raise BatchError("package.batch_not_ready")
    destination = Path(destination_zip)
    _check_destination(preview, destination)
    check()
    sources = _verified_sources(preview)
    entries, findings = _plan(preview, selections)
    offers = _offers(entries, descriptors)
    manifest = _manifest(preview, entries)
    _sweep(preview, entries)
    members = [(MANIFEST_NAME, manifest), *((entry.name, entry.data) for entry in entries)]

    def step(done: int, file_ordinal: int) -> None:
        check()
        if progress is not None:
            progress(Progress("validate", done, len(entries), file_ordinal))

    try:
        # In the worker this is the package job's own folder, which goes with it
        # if the application is killed.
        with tempfile.TemporaryDirectory(prefix="package-") as directory:
            work = Path(directory)
            built = work / "package.zip"
            _write_archive(built, members, check)
            content = built.read_bytes()
            findings += _revalidate(preview, entries, sources, _reopen(content, members), work, step)
            if progress is not None:
                progress(Progress("save", 0, 1))
            _publish(content, destination, check)
    except OSError:
        raise BatchError("package.write_failed") from None
    if progress is not None:
        progress(Progress("save", 1, 1))
    return PackageResult(
        path=destination,
        entries=tuple(name for name, _ in members),
        findings=tuple(findings),
        offer_text=offers,
    )
