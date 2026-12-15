"""Run registered hand-history corpora through fpdb's parsers, hand by hand (#384).

Every hand of a selected corpus goes through the parser its kind calls for: a native
room history through that room's converter, a PHH record through the PHH adapter. No
database is opened. Each hand ends as one case of the report:

* ``read``: the parser built a hand (its semantic digest is recorded);
* ``skipped``: the parser deliberately leaves it out (an unsupported game, a summary file);
* ``rejected``: the parser refused it, or crashed on it.

A case id names exactly one hand, ``CORPUS:FILE#INDEX`` (INDEX counts from 1 in the
order the parser splits the file), and doubles as the selection that replays it:

    python -m tools.corpus.run --corpus 'fpdb-native-fixtures:tests/fixtures/hands/cake/x.txt#2'

The same input gives a byte-identical report: cases are sorted, and the report holds
neither timestamps nor absolute paths. A stored report is a baseline; ``--baseline``
compares a run with one and exits 1 on any regression.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import re
import shlex
import shutil
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.corpus import fetch

SCHEMA_VERSION = 1
READ = "read"
SKIPPED = "skipped"
REJECTED = "rejected"
# How bad each outcome is: a case that moves up this scale is a regression.
STATUS_RANK = {READ: 0, SKIPPED: 1, REJECTED: 2}
NATIVE_SUFFIXES = frozenset({".txt", ".xml"})
PHH_SUFFIXES = frozenset({".phh", ".phhs"})
MAX_REASON = 300
REPLAY = "python -m tools.corpus.run --corpus"

# Directory names that say which room wrote a native history, as the repository lays
# out its fixtures (tests/fixtures/hands/<room>/, regression-test-files/cash/<Site>/).
# Values are converter names for ``parser_registry.get_parser_class``.
ROOM_DIRECTORIES = {
    "absolute": "Absolute",
    "betclic": "Betclic",
    "betfair": "Betfair",
    "betonline": "BetOnline",
    "betrivers": "BetRivers",
    "boss": "Boss",
    "bovada": "Bovada",
    "cake": "Cake",
    "coinpoker": "CoinPoker",
    "enet": "Enet",
    "entraction": "Entraction",
    "everest": "Everest",
    "everleaf": "Everleaf",
    "ftp": "Fulltilt",
    "fulltilt": "Fulltilt",
    "ggpoker": "GGPoker",
    "ipoker": "iPoker",
    "kingclub": "KingsClub",
    "kingsclub": "KingsClub",
    "merge": "Merge",
    "microgaming": "Microgaming",
    "ongame": "OnGame",
    "pacific": "PacificPoker",
    "pacificpoker": "PacificPoker",
    "partypoker": "PartyPoker",
    "pkr": "Pkr",
    "pokerstars": "PokerStars",
    "pokertracker": "PokerTracker",
    "sealswithclubs": "SealsWithClubs",
    "stars": "PokerStars",
    "ultimatebet": "Absolute",
    "unibet": "Unibet",
    "winamax": "Winamax",
    "winning": "Winning",
}

log = logging.getLogger("corpus")
# Only a trailing "#INDEX" selects a hand: a "#" inside a file name is part of the path.
_CASE = re.compile(r"^(?P<corpus>[a-z0-9][a-z0-9-]*)(?::(?P<path>.*?))?(?:#(?P<index>[1-9][0-9]*))?$")
_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")


@dataclass(frozen=True)
class Selection:
    """What one ``--corpus`` argument selects: a corpus, a file or directory in it, a hand."""

    corpus: str
    path: str = ""
    index: int | None = None

    @classmethod
    def parse(cls, text: str) -> Selection:
        match = _CASE.fullmatch(text.strip())
        if match is None:
            msg = f"Invalid corpus selection {text!r}; expected CORPUS[:PATH][#INDEX]"
            raise fetch.CorpusError(msg)
        path = (match["path"] or "").strip("/")
        if re.search(r"#[0-9]+$", path):  # "#0", "#01": an index that is not one, not a file name
            raise fetch.CorpusError(f"Invalid hand index in corpus selection {text!r}")
        if path and any(part in {"", ".", ".."} for part in path.split("/")):
            raise fetch.CorpusError(f"Invalid path in corpus selection {text!r}")
        index = int(match["index"]) if match["index"] else None
        if index is not None and not path:
            raise fetch.CorpusError(f"A hand index needs a file: {text!r}")
        return cls(match["corpus"], path, index)

    @property
    def sort_key(self) -> tuple[str, str, int]:
        return (self.corpus, self.path, self.index or 0)

    def __str__(self) -> str:
        text = self.corpus
        if self.path:
            text += f":{self.path}"
        if self.index is not None:
            text += f"#{self.index}"
        return text


@dataclass
class Case:  # pylint: disable=too-many-instance-attributes
    """The outcome of one hand (or, when no hand could be told apart, of one file)."""

    corpus: str
    file: str
    index: int | None
    status: str
    category: str = ""
    reason: str = ""
    hand: str = ""
    parser: str = ""
    digest: str = ""

    @property
    def id(self) -> str:
        return str(Selection(self.corpus, self.file, self.index))

    @property
    def sort_key(self) -> tuple[str, str, int]:
        return (self.corpus, self.file, self.index or 0)

    def record(self) -> dict[str, Any]:
        return {
            "case": self.id,
            "status": self.status,
            "category": self.category,
            "reason": self.reason,
            "hand": self.hand,
            "parser": self.parser,
            "digest": self.digest,
        }


@dataclass
class _Scrubber:
    """Removes machine-specific text from reasons, so reports compare across checkouts."""

    prefixes: list[str] = field(default_factory=list)

    def add(self, path: Path) -> None:
        for form in (str(path), str(path.resolve())):
            self.prefixes.extend((form + "/", form + "\\", form))
        self.prefixes.sort(key=len, reverse=True)

    def __call__(self, text: str) -> str:
        for prefix in self.prefixes:
            text = text.replace(prefix, "")
        text = _ADDRESS.sub(" at 0x?", " ".join(text.split()))
        return text if len(text) <= MAX_REASON else text[: MAX_REASON - 3] + "..."


# -- selecting files ------------------------------------------------------------------


def _corpus_base(corpus: fetch.Corpus, repository: Path, cache: Path) -> tuple[Path, list[Path]]:
    """The directory case files are named from, and the directories that hold the corpus."""
    if not corpus.downloadable:
        sources = [repository / url.removeprefix(fetch.REPOSITORY_PREFIX) for url in corpus.source_urls]
        return repository, sources
    target = fetch.verify(corpus, cache)
    return target, [target]


def _adapter(corpus: fetch.Corpus) -> str:
    if corpus.format == "phh":
        return "phh"
    if corpus.kind == "raw-room-hh":
        return "native"
    raise fetch.CorpusError(f"{corpus.id}: no runner adapter for format {corpus.format!r}")


def _wanted(path: Path, adapter: str) -> bool:
    from fpdb_3_legacy.import_failure_cache import is_sidecar_file  # noqa: PLC0415

    suffixes = PHH_SUFFIXES if adapter == "phh" else NATIVE_SUFFIXES
    return path.suffix.lower() in suffixes and not is_sidecar_file(str(path))


def _files(base: Path, sources: Iterable[Path], selection: Selection, adapter: str) -> list[tuple[str, Path]]:
    """Every file of the selection, as (name relative to *base*, path), sorted by name."""
    found: dict[str, Path] = {}
    for source in sources:
        if source.is_file():
            candidates: Iterable[Path] = [source]
        elif source.is_dir():
            candidates = source.rglob("*")
        else:
            continue
        for path in candidates:
            if path.is_file() and not path.is_symlink() and _wanted(path, adapter):
                found[path.relative_to(base).as_posix()] = path
    prefix = selection.path
    return sorted(
        (name, path) for name, path in found.items() if not prefix or name == prefix or name.startswith(prefix + "/")
    )


def room_for(name: str, corpus: fetch.Corpus) -> str | None:
    """The converter for a native file: the corpus' room, else the first room directory."""
    if corpus.site and corpus.site != "multiple":
        return ROOM_DIRECTORIES.get(corpus.site.casefold(), corpus.site)
    for part in name.split("/")[:-1]:
        room = ROOM_DIRECTORIES.get(part.casefold())
        if room:
            return room
    return None


# -- parsing --------------------------------------------------------------------------


def _stable_cards(value: Any) -> Any:
    """Hole cards as plain, ordered JSON data (street -> player -> cards)."""
    if isinstance(value, dict):
        return {str(key): _stable_cards(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple, set)):
        return [_stable_cards(item) for item in value]
    return value


def hand_digest(hand: Any) -> str:
    """A digest of what a hand means, without its id (PHH ids hash the file's location)."""
    from tests.helpers.parser_regression import hand_fingerprint, snapshot_digest  # noqa: PLC0415

    fingerprint = hand_fingerprint(hand)
    fingerprint.pop("handid", None)
    # The shared fingerprint leaves private cards out; a regression that changes them must still move the digest.
    fingerprint["holecards"] = _stable_cards(getattr(hand, "holecards", None))
    return snapshot_digest([fingerprint])[:16]


def _native_error(error: BaseException) -> tuple[str, str]:
    from fpdb_3_legacy.Exceptions import (  # noqa: PLC0415
        FpdbHandPartialError,
        FpdbHandSkippedError,
        FpdbParseError,
    )

    if isinstance(error, FpdbHandSkippedError):
        return SKIPPED, "skipped"
    if isinstance(error, FpdbHandPartialError):
        return REJECTED, "partial"
    if isinstance(error, FpdbParseError):
        return REJECTED, "parse-error"
    return REJECTED, "crash"


def _reason(error: BaseException) -> str:
    text = str(error)
    return text if text else type(error).__name__


def _run_native(config: Any, corpus: str, name: str, path: Path, room: str, scrub: _Scrubber) -> list[Case]:
    from fpdb_3_legacy.iPoker.dispatcher import get_parser_class_for_path  # noqa: PLC0415
    from fpdb_3_legacy.parser_registry import get_parser_class  # noqa: PLC0415

    # The iPoker skin is told by the file's path: its corpus name, never where the corpus lies.
    parser_class = get_parser_class_for_path(name) if room == "iPoker" else get_parser_class(room)
    cases: list[Case] = []

    def case(index: int | None, status: str, category: str = "", reason: str = "", hand: Any = "") -> Case:
        return Case(corpus, name, index, status, category, scrub(reason), str(hand or ""), parser_class.__name__)

    try:
        parser = parser_class(config=config, in_path=str(path), autostart=False)
    except Exception as error:  # noqa: BLE001 - a converter that cannot open a file is a finding
        log.error("%s:%s crashed the converter", corpus, name, exc_info=error)
        return [case(None, REJECTED, "crash", _reason(error))]
    split = parser.processHand

    def recording(hand_text: str) -> Any:
        index = len(cases) + 1
        try:
            hand = split(hand_text)
        except Exception as error:
            status, category = _native_error(error)
            if category == "crash":
                log.error("%s:%s#%d crashed the converter", corpus, name, index, exc_info=error)
            cases.append(case(index, status, category, _reason(error), getattr(error, "handid", "")))
            raise
        read = case(index, READ, hand=getattr(hand, "handid", ""))
        read.digest = hand_digest(hand)
        cases.append(read)
        return hand

    # The converter's own loop decides what a hand is, what it catches and what it
    # skips; only the outcome of each hand is recorded on the way.
    parser.processHand = recording  # type: ignore[method-assign]
    try:
        parser.start()
    except Exception as error:  # noqa: BLE001 - anything the converter lets escape is a crash
        if not cases or cases[-1].category != "crash":
            log.error("%s:%s crashed the converter", corpus, name, exc_info=error)
            cases.append(case(None, REJECTED, "crash", _reason(error)))
        return cases
    if getattr(parser, "parsedObjectType", "HH") == "Summary":
        return [case(None, SKIPPED, "summary-file", "a tournament summary, not hands")]
    if not cases:
        return [case(None, SKIPPED, "no-hands", "the converter found no hand in the file")]
    return cases


def _run_phh(corpus: str, name: str, path: Path, scrub: _Scrubber) -> list[Case]:
    from fpdb_3_legacy import phh_import  # noqa: PLC0415

    parser = "PHH"
    status_of = {phh_import.UNSUPPORTED: SKIPPED, phh_import.PARTIAL: REJECTED, phh_import.MALFORMED: REJECTED}
    try:
        # The same sidecar rule Bulk Import applies: a tournament hand needs its context.
        tournament = phh_import._tournament_sidecar(path)  # noqa: SLF001 # pylint: disable=protected-access
    except phh_import.PHHImportError as error:
        return [Case(corpus, name, None, status_of[error.kind], error.kind, scrub(error.reason), parser=parser)]
    cases: list[Case] = []
    try:
        for index, item in enumerate(phh_import.iter_documents(path), start=1):
            if isinstance(item, phh_import.PHHImportError):
                cases.append(
                    Case(corpus, name, index, status_of[item.kind], item.kind, scrub(item.reason), item.hand, parser)
                )
                continue
            try:
                hand = phh_import.build_hand(item, None, None, tournament)
            except phh_import.PHHImportError as error:
                status = status_of[error.kind]
                cases.append(Case(corpus, name, index, status, error.kind, scrub(error.reason), item.label, parser))
                continue
            cases.append(Case(corpus, name, index, READ, hand=item.label, parser=parser, digest=hand_digest(hand)))
    except Exception as error:  # noqa: BLE001 - the reader itself failing is a crash, not a bad hand
        log.error("%s:%s crashed the PHH reader", corpus, name, exc_info=error)
        cases.append(Case(corpus, name, None, REJECTED, "crash", scrub(_reason(error)), parser=parser))
    if not cases:
        cases.append(Case(corpus, name, None, SKIPPED, "no-hands", "the file holds no hand", parser=parser))
    return cases


@contextlib.contextmanager
def parser_config(repository: Path) -> Iterator[Any]:
    """The repository's own configuration, read from a throwaway copy.

    Never the user's ``~/.fpdb`` configuration: its rooms, heroes and options differ from
    one machine to the next, and a run must not touch it.
    """
    from fpdb_3_legacy.Configuration import Config  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="fpdb-corpus-config-") as folder:
        copy = Path(folder) / "HUD_config.xml"
        shutil.copyfile(repository / "HUD_config.xml", copy)
        yield Config(file=str(copy))


@contextlib.contextmanager
def _quiet(enabled: bool) -> Iterator[None]:
    """Silence the converters' logging, which reports every refusal at length."""
    if not enabled:
        yield
        return
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


@dataclass
class _Plan:
    """One selection, resolved to its corpus and files."""

    selection: Selection
    corpus: fetch.Corpus
    adapter: str
    base: Path
    files: list[tuple[str, Path]]


def _plan(
    selection: Selection,
    registry: Mapping[str, fetch.Corpus],
    repository: Path,
    cache: Path,
    limit: int | None,
) -> _Plan:
    try:
        corpus = registry[selection.corpus]
    except KeyError as exc:
        msg = f"Unknown corpus id {selection.corpus!r}; use python -m tools.corpus.fetch --list"
        raise fetch.CorpusError(msg) from exc
    adapter = _adapter(corpus)
    base, sources = _corpus_base(corpus, repository, cache)
    files = _files(base, sources, selection, adapter)
    if selection.path and not files:
        raise fetch.CorpusError(f"{selection} selects no {adapter} file")
    return _Plan(selection, corpus, adapter, base, files[:limit] if limit else files)


def _run_file(plan: _Plan, name: str, path: Path, scrub: _Scrubber, config: Any) -> list[Case]:
    if plan.adapter == "phh":
        return _run_phh(plan.corpus.id, name, path, scrub)
    room = room_for(name, plan.corpus)
    if room is None:
        return [Case(plan.corpus.id, name, None, SKIPPED, "unknown-room", "no room directory in its path")]
    return _run_native(config(), plan.corpus.id, name, path, room, scrub)


def run(
    selections: Sequence[Selection],
    *,
    registry: Mapping[str, fetch.Corpus] | None = None,
    repository: Path = fetch.ROOT,
    cache: Path | None = None,
    limit: int | None = None,
    config: Any = None,
    quiet: bool = True,
) -> dict[str, Any]:
    """Run the selected corpora and return the report (see :func:`dumps`)."""
    registry = fetch.load_registry() if registry is None else registry
    cache = fetch.cache_root() if cache is None else cache
    selections = sorted(set(selections), key=lambda selection: selection.sort_key)
    if not selections:
        raise fetch.CorpusError("Select at least one corpus with --corpus")
    plans = [_plan(selection, registry, repository, cache, limit) for selection in selections]

    cases: dict[str, Case] = {}
    with contextlib.ExitStack() as stack:
        stack.enter_context(_quiet(quiet))
        loaded = [config]

        def native_config() -> Any:
            # Read only when a native file comes: a PHH-only run needs no configuration.
            if loaded[0] is None:
                loaded[0] = stack.enter_context(parser_config(repository))
            return loaded[0]

        for plan in plans:
            scrub = _Scrubber()
            scrub.add(plan.base)
            scrub.add(repository)
            for name, path in plan.files:
                found = _run_file(plan, name, path, scrub, native_config)
                if plan.selection.index is not None:
                    found = [case for case in found if case.index == plan.selection.index]
                    if not found:
                        raise fetch.CorpusError(f"{plan.selection}: the file has no hand {plan.selection.index}")
                cases.update((case.id, case) for case in found)
    return build_report(selections, limit, {plan.corpus.id: plan.corpus for plan in plans}, cases.values())


def build_report(
    selections: Iterable[Selection],
    limit: int | None,
    corpora: Mapping[str, fetch.Corpus],
    cases: Iterable[Case],
) -> dict[str, Any]:
    ordered = sorted(cases, key=lambda case: case.sort_key)
    statuses = Counter(case.status for case in ordered)
    categories = Counter(f"{case.status}/{case.category}" for case in ordered if case.category)
    return {
        "schema": SCHEMA_VERSION,
        "selection": [str(selection) for selection in sorted(selections, key=lambda selection: selection.sort_key)],
        "limit": limit,
        "corpora": {
            corpus_id: {
                "kind": corpus.kind,
                "format": corpus.format,
                "version": corpus.version,
                "sha256": corpus.sha256,
            }
            for corpus_id, corpus in sorted(corpora.items())
        },
        "totals": {
            "files": len({(case.corpus, case.file) for case in ordered}),
            "cases": len(ordered),
            **{status: statuses.get(status, 0) for status in STATUS_RANK},
        },
        "categories": dict(sorted(categories.items())),
        "cases": [case.record() for case in ordered],
    }


def dumps(report: Mapping[str, Any]) -> str:
    """The report as JSON with one case per line: stable bytes, readable diffs."""
    head = [
        f"  {json.dumps(key)}: {json.dumps(report[key], sort_keys=True, ensure_ascii=False)}"
        for key in sorted(report)
        if key != "cases"
    ]
    rows = [f"    {json.dumps(record, sort_keys=True, ensure_ascii=False)}" for record in report.get("cases", [])]
    cases = '  "cases": [\n' + ",\n".join(rows) + "\n  ]" if rows else '  "cases": []'
    return "{\n" + ",\n".join([*head, cases]) + "\n}\n"


def load_report(path: Path) -> dict[str, Any]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise fetch.CorpusError(f"Cannot read corpus report {path}: {exc}") from exc
    if (
        not isinstance(report, dict)
        or report.get("schema") != SCHEMA_VERSION
        or not isinstance(report.get("cases"), list)
    ):
        raise fetch.CorpusError(f"{path} is not a schema {SCHEMA_VERSION} corpus report")
    return report


# -- comparing with a baseline ----------------------------------------------------------

COMPARED_FIELDS = ("status", "category", "hand", "parser", "digest")


@dataclass
class Comparison:
    """How a run differs from its baseline, case by case.

    *regressions* moved to a worse status or disappeared; *changes* kept their status but
    not their meaning (another digest, category, hand number or parser). Both fail a check.
    *improvements* and *new* cases pass, and call for a refreshed baseline.
    """

    regressions: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    improvements: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return bool(self.regressions or self.changes)

    def lines(self) -> list[str]:
        out = [
            f"Baseline: {len(self.regressions)} regressions, {len(self.changes)} changes, "
            f"{len(self.improvements)} improvements, {len(self.new)} new cases"
        ]
        for label, entries in (
            ("REGRESSION", self.regressions),
            ("CHANGED", self.changes),
            ("IMPROVED", self.improvements),
            ("NEW", self.new),
        ):
            out.extend(f"{label} {entry}" for entry in entries)
        return out


def _describe(record: Mapping[str, Any] | None) -> str:
    if record is None:
        return "absent"
    text = str(record["status"])
    if record.get("category"):
        text += f"/{record['category']}"
    return text


def compare(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> Comparison:
    before = {record["case"]: record for record in baseline["cases"]}
    after = {record["case"]: record for record in current["cases"]}
    result = Comparison()
    for case_id in sorted(before.keys() | after.keys()):
        old, new = before.get(case_id), after.get(case_id)
        if old == new:
            continue
        line = f"{case_id}: {_describe(old)} -> {_describe(new)}"
        if new is None:
            result.regressions.append(line)
        elif old is None:
            result.new.append(line)
        elif STATUS_RANK[new["status"]] > STATUS_RANK[old["status"]]:
            result.regressions.append(f"{line} ({new['reason']})" if new["reason"] else line)
        elif STATUS_RANK[new["status"]] < STATUS_RANK[old["status"]]:
            result.improvements.append(line)
        else:
            differing = [name for name in COMPARED_FIELDS if old.get(name) != new.get(name)]
            if differing:
                result.changes.append(f"{line}: {', '.join(differing)} differ")
    return result


# -- command line ---------------------------------------------------------------------


def replay_command(case_id: str) -> str:
    return f"{REPLAY} {shlex.quote(case_id)}"


def summary_lines(report: Mapping[str, Any], *, shown: int = 20) -> list[str]:
    totals = report["totals"]
    lines = [
        f"{totals['files']} files, {totals['cases']} cases: "
        f"{totals[READ]} read, {totals[SKIPPED]} skipped, {totals[REJECTED]} rejected"
    ]
    lines.extend(f"  {category}: {count}" for category, count in report["categories"].items())
    rejected = [record for record in report["cases"] if record["status"] == REJECTED]
    for record in rejected[:shown]:
        lines.append(f"REJECTED {record['case']} [{record['category']}] {record['reason']}")
        lines.append(f"  replay: {replay_command(record['case'])}")
    if len(rejected) > shown:
        lines.append(f"... and {len(rejected) - shown} more rejected cases in the report")
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--corpus",
        action="append",
        default=[],
        metavar="ID[:PATH][#INDEX]",
        help="a registry corpus, optionally one file or directory of it, optionally one hand; repeatable",
    )
    parser.add_argument("--limit", type=int, help="only the first N files of each selection, in name order")
    parser.add_argument("--output", type=Path, help="write the JSON report there")
    parser.add_argument(
        "--baseline",
        type=Path,
        help="compare with this stored report and exit 1 on a regression; without --corpus, rerun its selection",
    )
    parser.add_argument("--cache", type=Path, default=fetch.cache_root(), help="the corpus cache of tools.corpus.fetch")
    parser.add_argument("--verbose", action="store_true", help="keep the converters' logging")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        baseline = load_report(args.baseline) if args.baseline else None
        specs = args.corpus or (baseline["selection"] if baseline else [])
        limit = args.limit if args.limit is not None or baseline is None or args.corpus else baseline.get("limit")
        if limit is not None and limit < 1:
            raise fetch.CorpusError("--limit must be at least 1")
        report = run([Selection.parse(spec) for spec in specs], cache=args.cache, limit=limit, quiet=not args.verbose)
    except fetch.CorpusError as exc:
        print(f"corpus: error: {exc}", file=sys.stderr)
        return 2
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(dumps(report), encoding="utf-8")
    print("\n".join(summary_lines(report)))
    if baseline is None:
        return 0
    comparison = compare(baseline, report)
    print("\n".join(comparison.lines()))
    return 1 if comparison.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
