"""Shared contracts of the bulk hand-history anonymizer (#1625).

Every stage (inventory, identity, privacy policy, integrity, batch service,
desktop dialog, community package) exchanges these types and nothing else.

Two rules hold for every type that can leave the private staging directory
(findings, reports, progress events):

* no raw line, player name, source identifier, token or absolute path;
* files and hands are designated by their local ordinals only.

The few fields that do carry private data say so and are marked ``repr=False``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from .policies import Category, PreviewSpan


class Profile(StrEnum):
    CONTRIBUTOR = "contributor"
    DEVELOPER_FIXTURE = "developer_fixture"


class Severity(StrEnum):
    BLOCKER = "blocker"  # the batch cannot be marked ready
    WARNING = "warning"  # shown before export, the user decides
    INFO = "info"


class InputStatus(StrEnum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    DUPLICATE = "duplicate"
    UNREADABLE = "unreadable"
    EMPTY = "empty"


@dataclass(frozen=True)
class Finding:
    """One reason, redacted. ``code`` is a stable ``area.reason`` identifier.

    The UI owns the translated text of each code. ``params`` holds counts and
    field names only, never anything read from a source file. In a report, file
    and hand ordinals count from 1 (as ``HandEntry`` does); the identity, policy
    and integrity stages count hands from 0 and the engine converts.
    """

    code: str
    severity: Severity
    file_ordinal: int | None = None
    hand_ordinal: int | None = None
    params: Mapping[str, int | str] = field(default_factory=dict)


def blocks(findings: Iterable[Finding]) -> bool:
    return any(finding.severity is Severity.BLOCKER for finding in findings)


@dataclass(frozen=True)
class SourceItem:
    """One file of the selection."""

    ordinal: int
    path: Path = field(repr=False)  # private
    status: InputStatus = InputStatus.UNSUPPORTED
    reason: str = ""  # a finding code
    room: str = ""  # fpdb converter name
    sha256: str = field(default="", repr=False)  # private
    size: int = 0


@dataclass(frozen=True)
class SourceFacts:
    """What a room policy reads in the raw text of one file, before conversion.

    Everything here is private and stays in the worker's memory.
    """

    # One tuple per hand, in file order: (seat, name) exactly as written.
    seats: tuple[tuple[tuple[int, str], ...], ...] = field(default=(), repr=False)
    # Every player name found in a structural field of the file.
    names: tuple[str, ...] = field(default=(), repr=False)
    # Source identifiers by kind: "hand", "tournament", "table".
    ids: Mapping[str, tuple[str, ...]] = field(default_factory=dict, repr=False)
    hands: int = 0
    findings: tuple[Finding, ...] = ()
    kind: str = "transcript"  # or "summary" (a tournament summary holds no hand)


@dataclass(frozen=True)
class IdentityPlan:
    """Batch-wide identities. Private."""

    aliases: Mapping[str, str] = field(default_factory=dict, repr=False)  # real -> alias
    hero: str | None = field(default=None, repr=False)  # real name
    findings: tuple[Finding, ...] = ()
    site: str | None = field(default=None, repr=False)


@dataclass
class IdRegistry:
    """Source identifier to replacement identifier, one table per kind.

    Kept in memory; written only to the private mapping when the user asks.
    """

    tables: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class TransformContext:
    identities: IdentityPlan
    ids: IdRegistry
    time_shift: timedelta = timedelta(0)


@dataclass(frozen=True)
class TransformOutput:
    """The rewritten text of one file. ``text`` is None when a blocker was found."""

    text: str | None = field(repr=False)
    filename: str = ""  # neutral output name, no directory
    findings: tuple[Finding, ...] = ()
    masked: Mapping[str, int] = field(default_factory=dict)  # category -> count
    retained: tuple[str, ...] = ()  # categories kept on purpose
    spans: tuple[PreviewSpan, ...] = field(default=(), repr=False)
    removed_lines: tuple[tuple[Category, int], ...] = field(default=(), repr=False)
    removed_positions: tuple[int, ...] = field(default=(), repr=False)


class RoomPolicy(Protocol):
    """The contributor rules of one room. Default-deny: unknown lines block."""

    room: str

    def supports(self, text: str) -> bool: ...

    def scan(self, text: str, file_ordinal: int) -> SourceFacts: ...

    def transform(self, text: str, context: TransformContext, file_ordinal: int) -> TransformOutput: ...

    def converter_view(self, text: str) -> str:
        """``text`` as the converter can read it: transcript headings removed."""
        ...


@dataclass(frozen=True)
class BatchOptions:
    profile: Profile = Profile.CONTRIBUTOR
    hero: str | None = field(default=None, repr=False)
    # Private mapping to reuse across runs. Never inside the output or the repository.
    mapping_path: Path | None = field(default=None, repr=False)
    time_shift: timedelta | None = None  # None: the service picks one per batch
    room: str | None = None  # required by the developer fixture profile
    review_alignment: bool = False  # private desktop source snapshot and line index


class FileState(StrEnum):
    VALIDATED = "validated"
    REJECTED = "rejected"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class FileResult:  # pylint: disable=too-many-instance-attributes
    ordinal: int
    state: FileState
    output_name: str = ""  # neutral name, relative to the staging/destination root
    hands: int = 0
    findings: tuple[Finding, ...] = ()
    room: str = ""
    kind: str = ""  # "transcript" or "summary"
    games: tuple[str, ...] = ()  # converter categories, e.g. ("razz", "studhi")


@dataclass(frozen=True)
class BatchReport:
    """Result of a preview or a save. Shareable fields only."""

    profile: Profile
    files: tuple[FileResult, ...] = ()
    findings: tuple[Finding, ...] = ()  # batch-wide
    masked: Mapping[str, int] = field(default_factory=dict)
    retained: tuple[str, ...] = ()
    cancelled: bool = False

    @property
    def ready(self) -> bool:
        """True only when every file that was processed validated and nothing blocks.

        The engine also adds a blocker for a supported input it did not validate.
        """
        validated = [result for result in self.files if result.state is FileState.VALIDATED]
        return (
            not self.cancelled
            and bool(validated)
            # A transcript with no hand has had nothing compared.
            and not any(result.hands == 0 and result.kind != "summary" for result in validated)
            and not any(result.state is FileState.REJECTED for result in self.files)
            and not blocks(self.findings)
            and not any(blocks(result.findings) for result in self.files)
        )


@dataclass(frozen=True)
class Progress:
    stage: str  # "scan", "identity", "transform", "validate", "save"
    done: int
    total: int
    file_ordinal: int | None = None


@dataclass(frozen=True)
class ConvertedHand:
    """What the room converter made of one hand, for identity resolution. Private."""

    hand_id: str = field(default="", repr=False)
    hero: str | None = field(default=None, repr=False)
    seats: tuple[tuple[int, str], ...] = field(default=(), repr=False)
    # Every player the converter saw receive a private deal (``Hand.dealt``).
    # More than one, or one that is not the hero, makes the hero ambiguous.
    dealt: tuple[str, ...] = field(default=(), repr=False)
    site: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class PreviewResult:  # pylint: disable=too-many-instance-attributes
    """A staged, reviewed batch, not yet published.

    Staged outputs are ``staging_dir / "out" / FileResult.output_name``. Only
    ``report`` may be shown outside the local preview.
    """

    report: BatchReport
    items: tuple[SourceItem, ...] = field(default=(), repr=False)
    staging_dir: Path | None = field(default=None, repr=False)
    # Private reverse mapping: "names", "tokens", "hand", "tournament", "table".
    mapping: Mapping[str, Mapping[str, str]] = field(default_factory=dict, repr=False)
    options: BatchOptions = field(default_factory=BatchOptions)
    # Resolved values, so a later stage can revalidate what was reviewed.
    hero: str | None = field(default=None, repr=False)
    time_shift: timedelta = timedelta(0)
    # Fingerprint of each staged output, by file ordinal: publish only those bytes.
    output_sha256: Mapping[int, str] = field(default_factory=dict, repr=False)
    hands: tuple[HandEntry, ...] = ()
    # Local preview only. Never include these in reports or exported metadata.
    spans: Mapping[int, tuple[PreviewSpan, ...]] = field(default_factory=dict, repr=False)
    removed_lines: Mapping[int, tuple[tuple[Category, int], ...]] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class HandEntry:
    """One hand of a validated output, for selection by local ordinal."""

    file_ordinal: int
    hand_ordinal: int
    game: str  # converter category, e.g. "studhi"; never an identifier
    # Private byte range in the validated UTF-8 output, when the room supports it.
    start: int | None = None
    end: int | None = None
    start_units: int | None = None  # UTF-16 position for local highlighting


#: Collection codes from the private intake index (#1619).
COLLECTION_CODES = tuple(
    f"{prefix}{number:02d}"
    for prefix, count in (("S", 20), ("D", 20), ("M", 4))
    for number in range(1, count + 1)
)


@dataclass(frozen=True)
class Selection:
    file_ordinal: int
    hand_ordinals: tuple[int, ...] | None = None  # None: the whole file
    code: str = ""  # optional collection code of #1619, e.g. "S01"


@dataclass(frozen=True)
class PackageResult:
    path: Path = field(repr=False)  # local destination
    entries: tuple[str, ...] = ()  # archive member names, all neutral
    findings: tuple[Finding, ...] = ()
    offer_text: str = ""  # minimal, non-identifying, never sent anywhere
    archive_sha256: str = field(default="", repr=False)  # binds publication to the verified ZIP


class BatchError(Exception):
    """A batch operation failed. Carries a finding code only, never source data."""

    def __init__(self, code: str, **params: int | str) -> None:
        super().__init__(code)
        self.code = code
        self.params = params
