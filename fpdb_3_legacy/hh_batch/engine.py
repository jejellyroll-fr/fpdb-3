"""Scan, rewrite and check a batch of hand histories into a staging folder (#1626).

:func:`build_preview` runs inside the worker process. It never writes outside
``staging_dir``, never touches the sources, and fails closed: a stage that is
missing, raises or cannot finish blocks the batch. Outputs that validated are in
``staging_dir/"out"``; publishing them is :mod:`staging`'s job.

The converters quote paths and hand text in their log records and exception
messages, so FPDB logging is suppressed in the parsing context and no exception text is ever
copied into a finding or a :class:`BatchError`.
"""

from __future__ import annotations

import hashlib
import importlib
import re
import secrets
import shutil
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from typing import Any

from fpdb_3_legacy.parse_logging import private_parse_logging

from . import inventory, provisional, review_alignment, staging
from .contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    ConvertedHand,
    FileResult,
    FileState,
    Finding,
    HandEntry,
    IdentityPlan,
    IdRegistry,
    InputStatus,
    PreviewResult,
    PreviewSpan,
    Profile,
    Progress,
    Severity,
    SourceFacts,
    SourceItem,
    TransformContext,
    blocks,
)
from .policies import PolicyError, contributor_policy

ID_KINDS = ("hand", "tournament", "table")
#: Where the private mapping keeps the date shift, so a later run can reuse it.
SHIFT_TABLE, SHIFT_KEY = "time_shift", "s"
#: A source identifier this long inside an output name is not a coincidence.
_ID_IN_NAME = 6
#: The identifiers the developer fixture profile keeps, as PokerStars writes them.
_KEPT_IDS = {
    "hand": re.compile(r"(?:Hand|Game) #(\d+)"),
    "tournament": re.compile(r"Tournament #(\d+)"),
}


class _Cancelled(Exception):
    """The user asked to stop."""


class _Unreadable(Exception):
    """The converter did not read every hand of a file."""

    def __init__(self, code: str, **params: int) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


@dataclass
class _File:  # pylint: disable=too-many-instance-attributes
    """One input and everything learnt about it. Private."""

    item: SourceItem
    findings: list[Finding] = field(default_factory=list)
    state: FileState = FileState.SKIPPED
    kind: str = ""
    text: str = field(default="", repr=False)
    output: str = field(default="", repr=False)  # rewritten text
    facts: SourceFacts | None = None
    converted: list[ConvertedHand] = field(default_factory=list)
    games: tuple[str, ...] = ()
    hands: int = 0
    output_name: str = ""
    output_sha: str = ""
    entries: list[HandEntry] = field(default_factory=list)
    spans: tuple[PreviewSpan, ...] = field(default=(), repr=False)
    removed_lines: tuple = field(default=(), repr=False)
    removed_positions: tuple[int, ...] = field(default=(), repr=False)

    @property
    def ordinal(self) -> int:
        return self.item.ordinal

    @property
    def open(self) -> bool:
        """Still being processed: supported and not rejected so far."""
        return self.item.status is InputStatus.SUPPORTED and not blocks(self.findings)

    def note(self, code: str, severity: Severity, **params: int | str) -> None:
        self.findings.append(Finding(code, severity, self.ordinal, params=params))

    def reject(self, code: str, **params: int | str) -> None:
        self.note(code, Severity.BLOCKER, **params)
        self.state = FileState.REJECTED

    def result(self) -> FileResult:
        validated = self.state is FileState.VALIDATED
        return FileResult(
            self.ordinal,
            self.state,
            output_name=self.output_name if validated else "",
            hands=self.hands,
            findings=tuple(self.findings),
            room=self.item.room,
            kind=self.kind,
            games=self.games,
        )


@dataclass
class _Run:  # pylint: disable=too-many-instance-attributes
    options: BatchOptions
    paths: tuple[Path, ...]
    work: Path
    out: Path
    progress: Callable[[Progress], None] | None
    should_cancel: Callable[[], bool] | None
    files: list[_File] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    masked: Counter[str] = field(default_factory=Counter)
    retained: dict[str, None] = field(default_factory=dict)
    mapping: dict[str, dict[str, str]] = field(default_factory=dict)
    hero: str | None = None
    time_shift: timedelta = timedelta(0)
    cancelled: bool = False
    reuse: provisional.Reuse | None = field(default=None, repr=False)

    def checkpoint(self) -> None:
        if self.should_cancel is not None and self.should_cancel():
            raise _Cancelled

    def each(self, stage: str, files: Iterable[_File]) -> Iterator[_File]:
        """The files of one stage, reporting progress and honouring cancellation."""
        todo = list(files)
        for done, file in enumerate(todo):
            self.checkpoint()
            self.tell(stage, done, len(todo), file.ordinal)
            yield file
        self.tell(stage, len(todo), len(todo))

    def tell(self, stage: str, done: int, total: int, ordinal: int | None = None) -> None:
        if self.progress is not None:
            self.progress(Progress(stage, done, total, ordinal))

    def block(self, code: str, **params: int | str) -> None:
        self.findings.append(Finding(code, Severity.BLOCKER, params=params))

    def open_files(self) -> list[_File]:
        return [file for file in self.files if file.open]


@contextmanager
def _silenced_logs() -> Iterator[None]:
    # A direct engine caller may share an interpreter with ordinary imports.
    # Never change the process-wide logging level for that other caller.
    with private_parse_logging():
        yield


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stage(name: str, *attributes: str) -> Any:
    """A module of the pipeline, or None: a check that cannot run has not passed."""
    try:
        module = importlib.import_module(f"{__package__}.{name}")
        for attribute in attributes:
            getattr(module, attribute)
    except Exception:  # missing or broken alike
        return None
    return module


def _config(directory: Path) -> Any:
    """A throwaway configuration from the packaged template, never the user's own."""
    from fpdb_3_legacy.Configuration import Config

    directory.mkdir(parents=True, exist_ok=True)
    shutil.copy(inventory.config_template(), directory / "HUD_config.xml")
    config = Config(file=str(directory / "HUD_config.xml"))
    config.dir_database = str(directory)
    return config


def _convert(run: _Run, config: Any, room: str, path: Path) -> list[Any]:
    """The converter's hands, or :class:`_Unreadable` if it did not read them all."""
    from fpdb_3_legacy.ImprovedErrorHandler import ScopedParseErrorHandler
    from fpdb_3_legacy.parser_registry import get_parser_class

    try:
        parser = get_parser_class(room)(
            config=config, in_path=str(path), autostart=False, error_handler=ScopedParseErrorHandler()
        )
        parser.cooperative_checkpoint = run.checkpoint
        parser.start()
        dropped = parser.numErrors + parser.numPartial + parser.numSkipped
        hands = list(parser.getProcessedHands())
    except _Cancelled:
        raise
    except Exception:  # the message may quote the hand
        raise _Unreadable("integrity.converter_failed") from None
    if dropped:
        raise _Unreadable("integrity.converter_rejected_hands", hands=dropped)
    return hands


def _converted(hand: Any) -> ConvertedHand:
    return ConvertedHand(
        hand_id=str(hand.handid),
        hero=hand.hero or None,
        seats=tuple((int(player[0]), str(player[1])) for player in hand.players),
        dealt=tuple(sorted(str(name) for name in hand.dealt)),
        site=getattr(hand, "sitename", None) or None,
    )


def _game(hand: Any) -> str:
    return str(hand.gametype.get("category", ""))


def _read_source(file: _File) -> bytes | None:
    """The bytes the inventory saw, or None with the file rejected."""
    raw = inventory._read_source(file.item.path)
    if isinstance(raw, SourceItem):
        file.reject(raw.reason)
        return None
    if _digest(raw) != file.item.sha256:
        file.reject("inventory.source_changed")
        return None
    return raw


def _skip_others(run: _Run) -> None:
    """Say why each input that is not processed is left out."""
    for file in run.files:
        status = file.item.status
        if status is InputStatus.SUPPORTED:
            if file.item.reason:
                file.note(file.item.reason, Severity.WARNING)
            continue
        quiet = status is InputStatus.DUPLICATE or file.item.reason == "inventory.inside_output"
        file.note(file.item.reason, Severity.INFO if quiet else Severity.WARNING)


# Contributor profile


def _scan(policies: Any, policy: Any, file: _File) -> None:
    raw = _read_source(file)
    if raw is None:
        return
    try:
        file.text = policies.decode_source(raw)
        facts = policy.scan(file.text, file.ordinal)
        supported = policy.supports(file.text)
    except BatchError as error:
        file.reject(error.code)
        return
    except Exception:
        file.reject("privacy.scan_failed")
        return
    file.kind = facts.kind
    if facts.kind == "summary" and blocks(facts.findings):
        # No policy for summaries: not an input of this profile, so not a failure.
        reason = facts.findings[0].code
        file.item = replace(file.item, status=InputStatus.UNSUPPORTED, reason=reason)
        file.note(reason, Severity.WARNING)
        return
    file.facts = facts
    file.hands = facts.hands
    file.findings.extend(_numbered(facts.findings))
    if not supported and facts.kind != "summary" and not blocks(facts.findings):
        file.reject("privacy.unsupported_content")
    elif facts.kind != "summary" and not facts.hands:
        file.reject("integrity.no_hands")
    elif blocks(facts.findings):
        file.state = FileState.REJECTED


def _read_hands(run: _Run, policy: Any, config: Any, file: _File) -> None:
    if file.kind == "summary":
        return
    snapshot = run.work / "source" / f"{file.ordinal:04d}.txt"
    snapshot.parent.mkdir(exist_ok=True)
    snapshot.write_bytes(policy.converter_view(file.text).encode("utf-8"))
    try:
        hands = _convert(run, config, file.item.room, snapshot)
    except _Unreadable as error:
        file.reject(error.code, **error.params)
        return
    finally:
        snapshot.unlink(missing_ok=True)
    assert file.facts is not None  # nosec B101
    if len(hands) != file.facts.hands:
        file.reject("integrity.hand_count_mismatch", source=file.facts.hands, converted=len(hands))
        return
    file.converted = [_converted(hand) for hand in hands]
    file.games = tuple(sorted({_game(hand) for hand in hands}))
    if any(game not in inventory.CONTRIBUTOR_GAMES for game in file.games):
        file.reject("privacy.game_not_supported")


def _numbered(findings: Iterable[Finding]) -> list[Finding]:
    """The stages count hands from 0; everything a report shows counts from 1."""
    return [
        finding if finding.hand_ordinal is None else replace(finding, hand_ordinal=finding.hand_ordinal + 1)
        for finding in findings
    ]


def _resolve(run: _Run, identity: Any, files: list[_File]) -> Any:
    """The batch-wide identity plan; its findings apply to the whole batch."""
    plan = identity.resolve_identities(
        [file.facts for file in files],
        [file.converted for file in files],
        hero_override=run.options.hero,
        existing_aliases=run.mapping.get("names") or None,
        existing_site=run.mapping.get("identity_site", {}).get("site"),
        file_ordinals=[file.ordinal for file in files],
    )
    run.findings.extend(
        # With a room policy, seats that were not read cannot be vouched for.
        replace(finding, severity=Severity.BLOCKER)
        if run.options.profile is Profile.CONTRIBUTOR and finding.code == "identity.source_seats_unavailable"
        else finding
        for finding in _numbered(plan.findings)
    )
    return plan


def _time_shift(run: _Run) -> timedelta:
    if run.options.time_shift is not None:
        return run.options.time_shift
    stored = run.mapping.get(SHIFT_TABLE, {}).get(SHIFT_KEY)
    if stored is not None:
        return timedelta(seconds=int(stored))
    # Whole weeks into the past: weekday and time of day keep their meaning.
    return -timedelta(weeks=5 + secrets.randbelow(100))


def _output_name(run: _Run, file: _File, proposed: str, private: Iterable[str]) -> str:
    """A plain, neutral file name no other output has, or "" to refuse it."""
    from fpdb_3_legacy.anonymize_hh import _name_pattern

    name = Path(proposed)
    if name.name != proposed or not staging.safe_output_name(proposed):
        return ""
    stem = name.stem
    for value in private:
        if value and _name_pattern(value, filename=True).search(stem):
            return ""
    assert file.facts is not None  # nosec B101
    identifiers = (value for kind in ("hand", "tournament") for value in file.facts.ids.get(kind, ()))
    if any(len(value) >= _ID_IN_NAME and value in stem for value in identifiers):
        return ""
    used = {staging.output_name_key(other.output_name) for other in run.files if other is not file}
    candidate, number = proposed, 1
    while staging.output_name_key(candidate) in used:
        number += 1
        candidate = f"{stem}-{number}{name.suffix}"
    return candidate


def _rewrite(run: _Run, policies: Any, policy: Any, context: TransformContext, file: _File) -> None:
    try:
        output = policy.transform(file.text, context, file.ordinal)
    except Exception:
        file.reject("privacy.transform_failed")
        return
    file.findings.extend(_numbered(output.findings))
    if output.text is None or blocks(output.findings):
        if not blocks(output.findings):
            file.note("privacy.transform_failed", Severity.BLOCKER)
        file.state = FileState.REJECTED
        return
    aliases = context.identities.aliases
    private = set(aliases) - set(aliases.values())
    file.output_name = _output_name(run, file, output.filename, private)
    if not file.output_name:
        file.reject("privacy.unsafe_output_name")
        return
    file.output = output.text
    file.spans = output.spans
    file.removed_lines = output.removed_lines
    file.removed_positions = output.removed_positions
    target = run.work / "output" / file.output_name
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(policies.encode_output(output.text))
    run.masked.update(output.masked)
    run.retained.update(dict.fromkeys(output.retained))


def _validate(run: _Run, policy: Any, integrity: Any, config: Any, context: TransformContext, file: _File) -> None:
    """Parse source and output again and compare them; publish to ``out`` only if equal."""
    staged = run.work / "output" / file.output_name
    before: list[Any] = []
    after: list[Any] = []
    if file.kind != "summary":
        snapshot = run.work / "source" / f"{file.ordinal:04d}.txt"
        # The converter reads the hands of the source and of the copy as it was written.
        copy = run.work / "source" / f"{file.ordinal:04d}-copy.txt"
        try:
            snapshot.write_bytes(policy.converter_view(file.text).encode("utf-8"))
            copy.write_bytes(policy.converter_view(staged.read_bytes().decode("utf-8")).encode("utf-8"))
            before = _convert(run, config, file.item.room, snapshot)
            after = _convert(run, config, file.item.room, copy)
        except _Unreadable:
            file.reject("integrity.output_unreadable")
            return
        finally:
            snapshot.unlink(missing_ok=True)
            copy.unlink(missing_ok=True)
        if len(after) != file.hands:
            file.reject("integrity.hand_count_mismatch", source=file.hands, converted=len(after))
            return
    try:
        found = integrity.verify_file(
            before, after, context, before_text=file.text, after_text=file.output, file_ordinal=file.ordinal
        )
    except Exception:
        file.reject("integrity.check_failed")
        return
    file.findings.extend(_numbered(found))
    if blocks(found):
        file.state = FileState.REJECTED
        return
    _accept(run, file, after)


_STARS_PREVIEW_BOUNDARY = re.compile(
    rb"^(?:PokerStars (?:Hand|Game) #\d+:|Transcript for Tournament #\d+|\*{5,} # \d+ \*{5,})",
    re.MULTILINE | re.IGNORECASE,
)
_STARS_PREVIEW_HEADER = re.compile(rb"PokerStars (?:Hand|Game) #\d+:", re.IGNORECASE)


def _hand_ranges(data: bytes, count: int) -> list[tuple[int, int]]:
    """Index room headers in the exact staged bytes, without parsing hands again."""
    ranges = []
    start = None
    for boundary in _STARS_PREVIEW_BOUNDARY.finditer(data):
        if start is not None:
            ranges.append((start, boundary.start()))
            start = None
        if _STARS_PREVIEW_HEADER.match(boundary[0]):
            start = boundary.start()
    if start is not None:
        ranges.append((start, len(data)))
    return ranges if len(ranges) == count else []


def _preview_entries(ordinal: int, hands: list[Any], data: bytes, ranges: list[tuple[int, int]]) -> list[HandEntry]:
    entries = []
    previous = units = 0
    for number, hand in enumerate(hands, start=1):
        if not ranges:
            entries.append(HandEntry(ordinal, number, _game(hand)))
            continue
        start, end = ranges[number - 1]
        units += len(data[previous:start].decode("utf-8").encode("utf-16-le")) // 2
        entries.append(HandEntry(ordinal, number, _game(hand), start, end, units))
        previous = start
    return entries


def _accept(run: _Run, file: _File, after: list[Any]) -> None:
    target = run.out / file.output_name
    (run.work / "output" / file.output_name).replace(target)
    data = target.read_bytes()
    file.output_sha = _digest(data)
    file.hands = len(after)
    file.games = tuple(sorted({_game(hand) for hand in after}))
    ranges = _hand_ranges(data, len(after)) if file.item.room == "PokerStars" else []
    file.entries = _preview_entries(file.ordinal, after, data, ranges)
    file.state = FileState.VALIDATED


def _cross_check(run: _Run, integrity: Any, context: TransformContext, **rules: bool) -> None:
    """Checks spanning files. Its findings are the batch's; each names its file."""
    validated = [file for file in run.files if file.state is FileState.VALIDATED]
    if not validated:
        return
    # The cross-file checks read the text only, so the hands are not kept in memory.
    checks: list[tuple[list[Any], list[Any], str, str, int]] = [
        ([], [], file.text, file.output, file.ordinal) for file in validated
    ]
    try:
        run.findings.extend(_numbered(integrity.verify_batch(checks, context, **rules)))
    except Exception:
        run.block("integrity.check_failed")


def _contributor_mapping(run: _Run, plan: Any, ids: IdRegistry) -> None:
    mapping = run.mapping
    mapping["names"] = {**mapping.get("names", {}), **plan.aliases}
    if plan.site:
        mapping["identity_site"] = {"site": plan.site}
    for kind in ID_KINDS:
        mapping[kind] = dict(ids.tables.get(kind, {}))
    mapping[SHIFT_TABLE] = {SHIFT_KEY: str(int(run.time_shift.total_seconds()))}


def _contributor_stages(run: _Run) -> tuple[Any, Any, Any, Any] | None:
    """The modules of the pipeline and this batch's policy, or None with blockers."""
    policies = _stage("policies", "policy_for", "decode_source", "encode_output")
    identity = _stage("identity", "resolve_identities")
    integrity = _stage("integrity", "verify_file", "verify_batch")
    policy = None
    if policies is not None:
        try:
            # One policy per batch: it remembers every identifier it scanned.
            policy = policies.policy_for("PokerStars")
        except Exception:
            policy = None
    if not hasattr(policy, "check_identifiers"):
        run.block("privacy.module_unavailable")
    if identity is None:
        run.block("identity.module_unavailable")
    if integrity is None:
        run.block("integrity.module_unavailable")
    return None if run.findings else (policies, policy, identity, integrity)


def _identities(run: _Run, identity: Any, policy: Any, files: list[_File]) -> Any:
    """Batch-wide identifier and identity checks; None if the batch cannot go on."""
    run.tell("identity", 0, 1)
    run.findings.extend(_numbered(policy.check_identifiers([file.facts for file in files])))
    plan = _resolve(run, identity, files)
    unmapped = {name for file in files if file.facts for name in file.facts.names if not plan.aliases.get(name)}
    if unmapped:
        run.block("identity.unmapped_name", players=len(unmapped))
    run.tell("identity", 1, 1)
    return None if blocks(run.findings) else plan


def _provisional_file(run: _Run, file: _File, index: int, total: int, revision: bytes) -> None:
    if not file.open or not file.output or file.item.room != "PokerStars":
        return
    data = (run.work / "output" / file.output_name).read_bytes()
    ranges = _hand_ranges(data, file.hands)
    if provisional.publish(run.work.parent / "provisional", file.ordinal, data, ranges, file.item.sha256, revision):
        run.tell("preview", index, total, file.ordinal)


def _contributor(run: _Run) -> None:
    stages = _contributor_stages(run)
    if stages is None:
        return
    policies, policy, identity, integrity = stages
    for file in run.each("scan", run.open_files()):
        if file.item.room not in inventory.CONTRIBUTOR_ROOMS:
            file.reject("privacy.room_not_supported")
        else:
            _scan(policies, policy, file)
    config = _config(run.work / "config")
    for file in run.each("scan", run.open_files()):
        _read_hands(run, policy, config, file)
    files = run.open_files()
    plan = _identities(run, identity, policy, files) if files else None
    if plan is None:
        return

    run.hero = plan.hero
    run.time_shift = _time_shift(run)
    if not run.time_shift:
        run.block("privacy.unsupported_options")
        return
    ids = IdRegistry({kind: dict(run.mapping.get(kind, {})) for kind in ID_KINDS})
    context = TransformContext(plan, ids, run.time_shift)
    revision = provisional.policy_revision(dict(plan.aliases), int(run.time_shift.total_seconds()))
    for index, file in enumerate(run.each("transform", files), start=1):
        _rewrite(run, policies, policy, context, file)
        _provisional_file(run, file, index, len(files), revision)
    for file in run.each("validate", run.open_files()):
        _validate(run, policy, integrity, config, context, file)
    _cross_check(run, integrity, context)
    _contributor_mapping(run, plan, ids)


# Developer fixture profile: the #735 workflow, staged.


def _cli_text(raw: bytes) -> str:
    """A file's text as the #735 CLI reads it."""
    from fpdb_3_legacy.anonymize_hh import _decode

    return _decode(raw)[1]


def _fixture_anonymizer(run: _Run, anonymize_hh: Any, room: str) -> Any:
    """The CLI's anonymizer, configured from the packaged template."""
    anonymizer = object.__new__(anonymize_hh.Anonymizer)
    anonymizer.room = room
    anonymizer.extras = anonymize_hh.ROOMS.get(room, anonymize_hh.RoomExtras())
    anonymizer.converter = anonymize_hh.get_parser_class(room)
    anonymizer.mapping = anonymize_hh.Mapping(
        names=dict(run.mapping.get("names", {})), tokens=dict(run.mapping.get("tokens", {}))
    )
    anonymizer.workdir = run.work / "fixture"
    anonymizer.workdir.mkdir(exist_ok=True)
    anonymizer.config = _config(run.work / "config")
    return anonymizer


def _fixture_inputs(run: _Run) -> list[_File]:
    """What the CLI would read: .txt and .xml in folders, and any file named directly."""
    named = {path.absolute() for path in run.paths}
    chosen = []
    taken: set[str] = set()
    for file in run.files:
        item = file.item
        # A duplicate counts: its first copy may be one this profile does not read.
        statuses = (InputStatus.SUPPORTED, InputStatus.UNSUPPORTED, InputStatus.DUPLICATE)
        eligible = item.path.suffix.lower() in (".txt", ".xml") or item.path.absolute() in named
        if item.sha256 and item.sha256 not in taken and item.status in statuses and eligible:
            taken.add(item.sha256)
            # The room is the user's choice here, as with the CLI's --room.
            file.item = replace(item, status=InputStatus.SUPPORTED, reason="", room=run.options.room or "")
            chosen.append(file)
        elif item.status is InputStatus.SUPPORTED:
            # Recognised, but not a file the CLI reads from a folder.
            file.item = replace(item, status=InputStatus.UNSUPPORTED, reason="inventory.unknown_format")
    return chosen


def _reserve(anonymizer: Any, file: _File) -> Any:
    """Parse one file and reserve its names, as the CLI does for all of them first."""
    raw = _read_source(file)
    if raw is None:
        return None
    try:
        file.text = _cli_text(raw)
        return anonymizer.reserve_input(file.item.path)
    except Exception:  # the CLI's message names the file
        file.reject("integrity.converter_rejected")
        return None


def _collect(run: _Run, anonymizer: Any, file: _File, prepared: Any) -> Any:
    try:
        parsed = anonymizer._collect_prepared(file.item.path, run.options.hero, prepared)
    except Exception:  # the CLI's message names the file
        file.reject("integrity.converter_rejected")
        return None
    file.hands = len(parsed.hands)
    file.kind = "transcript" if parsed.hands else "summary"
    file.games = tuple(sorted({_game(hand) for hand in parsed.hands}))
    file.converted = [_converted(hand) for hand in parsed.hands]
    # The CLI's scoped parser and mapping retain inactive names as well.
    file.facts = SourceFacts(names=tuple(parsed.seated), hands=len(file.converted), kind=file.kind)
    return parsed


def _fixture_names(anonymizer: Any, files: list[_File]) -> None:
    """Rename each file as the CLI does; refuse survivors and clashes before writing."""
    taken: set[str] = set()
    for file in files:
        name = anonymizer.rewrite(file.item.path.name, filename=True)
        if not staging.safe_output_name(name) or anonymizer.leftovers(name, filename=True):
            file.reject("privacy.unsafe_output_name")
        elif staging.output_name_key(name) in taken:
            file.reject("privacy.duplicate_output_name")
        else:
            taken.add(staging.output_name_key(name))
            file.output_name = name


def _fixture_context(run: _Run, anonymizer: Any, files: list[_File]) -> TransformContext:
    """What the CLI declares to change: names only, every identifier kept."""
    ids = {
        kind: {value: value for file in files for value in pattern.findall(file.text)}
        for kind, pattern in _KEPT_IDS.items()
    }
    identities = IdentityPlan(aliases=dict(anonymizer.mapping.names), hero=run.hero)
    return TransformContext(identities, IdRegistry(ids))


def _fixture_check(
    run: _Run, anonymizer: Any, integrity: Any, context: TransformContext, parsed: Any, file: _File
) -> None:
    """The batch integrity check on top of the CLI's own; PokerStars text only."""
    staged = anonymizer.workdir / file.output_name
    try:
        after = _convert(run, anonymizer.config, run.options.room or "", staged) if parsed.hands else []
        found = integrity.verify_file(
            parsed.hands, after, context, before_text=file.text, after_text=file.output, file_ordinal=file.ordinal
        )
    except _Unreadable:
        file.reject("integrity.output_unreadable")
        return
    except _Cancelled:
        raise
    except Exception:
        file.reject("integrity.check_failed")
        return
    file.findings.extend(_numbered(found))
    if blocks(found):
        file.state = FileState.REJECTED


def _fixture_write(
    run: _Run, anonymizer: Any, integrity: Any, context: TransformContext, parsed: Any, file: _File
) -> None:
    try:
        anonymizer.anonymize(file.item.path, run.out / file.output_name, parsed)
    except Exception:
        file.reject("integrity.fixture_verification_failed")
        return
    if _read_source(file) is None:
        return
    staged = anonymizer.workdir / file.output_name
    data = staged.read_bytes()
    file.output = _cli_text(data)
    if integrity is not None:
        _fixture_check(run, anonymizer, integrity, context, parsed, file)
        if file.state is FileState.REJECTED:
            return
    staged.replace(run.out / file.output_name)
    file.output_sha = _digest(data)
    file.entries = [HandEntry(file.ordinal, number, _game(hand)) for number, hand in enumerate(parsed.hands, start=1)]
    file.state = FileState.VALIDATED


def _fixture_stages(run: _Run) -> tuple[Any, Any] | None:
    """Identity and, for PokerStars text, integrity; None with blockers."""
    identity = _stage("identity", "resolve_identities")
    if identity is None:
        run.block("identity.module_unavailable")
    integrity = None
    if run.options.room == "PokerStars":
        integrity = _stage("integrity", "verify_file", "verify_batch")
        if integrity is None:
            run.block("integrity.module_unavailable")
    if not run.options.room:
        run.block("inventory.room_required")
    return None if blocks(run.findings) else (identity, integrity)


def _fixture_hero(run: _Run, anonymizer: Any, readable: list[_File], hero_alias: str) -> None:
    """Check the CLI mapping and converted hands agree on a single hero."""
    if run.options.hero and run.options.hero not in anonymizer.mapping.reserved_names:
        run.block("identity.unknown_hero")
        return
    heroes = [real for real, alias in anonymizer.mapping.names.items() if alias == hero_alias]
    heroes.extend(hand.hero for file in readable for hand in file.converted if hand.hero)
    people = {name.casefold() for name in heroes}
    if len(people) > 1:
        run.block("identity.multiple_heroes", players=len(people))
    run.hero = heroes[0] if heroes else None


def _developer_fixture(run: _Run) -> None:
    files = _fixture_inputs(run)
    _skip_others(run)
    run.findings.append(Finding("privacy.developer_fixture_identifiers_retained", Severity.WARNING))
    stages = _fixture_stages(run)
    if stages is None:
        return
    _, integrity = stages
    from fpdb_3_legacy import anonymize_hh

    try:
        anonymizer = _fixture_anonymizer(run, anonymize_hh, run.options.room or "")
    except KeyError:
        run.block("inventory.room_unknown")
        return

    prepared = {file.ordinal: _reserve(anonymizer, file) for file in run.each("scan", files)}
    reserved = [file for file in files if file.open]
    # Two accounts cannot both become Hero: say so before the CLI's own refusal.
    accounts = {hand.hero.casefold() for file in reserved for hand in prepared[file.ordinal].hands if hand.hero}
    if len(accounts) > 1:
        run.block("identity.multiple_heroes", players=len(accounts))
        return
    parsed = {file.ordinal: _collect(run, anonymizer, file, prepared[file.ordinal]) for file in reserved}
    readable = [file for file in files if file.open]
    if not readable:
        return
    try:
        anonymize_hh.check_hand_consistency(parsed[file.ordinal] for file in readable)
    except ValueError:
        run.block("identity.conflicting_hand_id")
        return
    run.tell("identity", 0, 1)
    # Fixture mode uses the CLI's reserved mapping and scoped seat evidence.
    # Contributor identity rules require an independent room policy, which
    # this profile deliberately does not claim to have.
    _fixture_hero(run, anonymizer, readable, anonymize_hh.HERO)
    run.tell("identity", 1, 1)
    if blocks(run.findings):
        return

    context = _fixture_context(run, anonymizer, readable)
    _fixture_names(anonymizer, readable)
    for file in run.each("transform", run.open_files()):
        _fixture_write(run, anonymizer, integrity, context, parsed[file.ordinal], file)
    if integrity is not None:
        _cross_check(run, integrity, context, require_summary_match=False)
    run.mapping["names"] = dict(anonymizer.mapping.names)
    run.mapping["tokens"] = dict(anonymizer.mapping.tokens)
    run.masked.update({"player_names": len(anonymizer.mapping.names), "account_tokens": len(anonymizer.mapping.tokens)})
    run.retained.update(dict.fromkeys(("hand_ids", "tournament_ids", "table_ids", "source_timestamps")))


# Entry point


def _clear(directory: Path) -> None:
    for child in directory.iterdir():
        child.unlink()


def _process(run: _Run) -> None:
    run.checkpoint()
    if run.options.profile is Profile.CONTRIBUTOR:
        try:
            shift = run.options.time_shift
            if shift is not None and (not shift or shift.microseconds):
                raise PolicyError("invalid shift")
            contributor_policy(
                "pokerstars_tournament_en", time_shift_seconds=None if shift is None else int(shift.total_seconds())
            )
        except PolicyError:
            run.block("privacy.unsupported_options")
            return
    elif run.options.time_shift is not None:
        run.block("privacy.unsupported_options")
        return
    items = inventory.collect_inputs(
        run.paths, exclude=run.work.parent, contributor=run.options.profile is Profile.CONTRIBUTOR
    )
    run.files = [_File(item) for item in items]
    if run.reuse is not None:
        run.mapping = provisional.restore(run.reuse, run.options, tuple(items))
    if run.options.mapping_path is not None:
        try:
            # The same rules as the publication, so a preview never reuses a file that a save would refuse.
            run.mapping = staging.load_mapping(run.options.mapping_path, run.options.profile)
        except BatchError:
            run.block("identity.mapping_unreadable")
            return
    if run.options.profile is Profile.DEVELOPER_FIXTURE:
        _developer_fixture(run)
    elif run.options.profile is Profile.CONTRIBUTOR:
        _skip_others(run)
        _contributor(run)
    else:  # never fall back to another profile
        run.block("privacy.unknown_profile")


def _result(run: _Run, staging_dir: Path) -> PreviewResult:
    if not run.cancelled:
        for file in run.files:
            if file.item.status is InputStatus.SUPPORTED and file.state is not FileState.VALIDATED:
                if not blocks(file.findings):
                    file.note("inventory.not_validated", Severity.BLOCKER)
    validated = [file for file in run.files if file.state is FileState.VALIDATED]
    if not run.cancelled and run.options.review_alignment:
        for file in validated:
            # The desktop pager reads UTF-8 bytes. Legacy fixture exports may
            # retain another encoding or a BOM, so leave those unaligned.
            if run.options.profile is Profile.DEVELOPER_FIXTURE and (
                (run.out / file.output_name).read_bytes() != file.output.encode("utf-8")
            ):
                continue
            review_alignment.publish(staging_dir / "review", file.ordinal, file.text, file.output, file.removed_positions)
    report = BatchReport(
        profile=run.options.profile,
        files=tuple(file.result() for file in run.files),
        findings=tuple(run.findings),
        masked=dict(run.masked),
        retained=tuple(run.retained),
        cancelled=run.cancelled,
    )
    return PreviewResult(
        report=report,
        items=tuple(file.item for file in run.files),
        staging_dir=staging_dir,
        mapping=run.mapping,
        options=run.options,
        hero=run.hero,
        time_shift=run.time_shift,
        output_sha256={file.ordinal: file.output_sha for file in validated},
        hands=tuple(entry for file in validated for entry in file.entries),
        spans={file.ordinal: file.spans for file in validated if file.spans},
        removed_lines={file.ordinal: file.removed_lines for file in validated if file.removed_lines},
    )


def build_preview(
    paths: Iterable[Path],
    options: BatchOptions,
    staging_dir: Path,
    *,
    progress: Callable[[Progress], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    reuse: provisional.Reuse | None = None,
) -> PreviewResult:
    """Anonymize ``paths`` into ``staging_dir/"out"`` and report what can be published.

    A cancelled run leaves no output. Raises :class:`BatchError` (a code, no
    source data) if the run itself cannot proceed.
    """
    staging_dir = Path(staging_dir)
    work, out = staging_dir / "work", staging_dir / "out"
    if (work.exists() or (staging_dir / "provisional").exists() or (staging_dir / "review").exists()
            or (out.exists() and any(out.iterdir()))):
        raise BatchError("worker.staging_not_empty")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    work.mkdir(mode=0o700)
    run = _Run(options, tuple(Path(path) for path in paths), work, out, progress, should_cancel, reuse=reuse)
    completed = False
    try:
        with _silenced_logs():
            try:
                _process(run)
            except _Cancelled:
                run.cancelled = True
        completed = not run.cancelled
    except BatchError:
        raise
    except Exception:
        raise BatchError("worker.engine_failed") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(staging_dir / "provisional", ignore_errors=True)
        if not completed:
            _clear(out)
            for file in run.files:
                file.state = FileState.SKIPPED
    return _result(run, staging_dir)
