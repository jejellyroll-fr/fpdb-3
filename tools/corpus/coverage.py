"""Inventory native fixtures and report per-parser coverage (#386).

Reads the registered local raw-room-hh corpora, parses every hand with the
room's own converter, and aggregates a machine-readable coverage matrix: per
parser, how many files and hands parse, which variants, limits, ring or
tournament kinds, currencies and hand dates the fixtures actually exercise,
plus the registered parsers that have no fixture at all.

The matrix answers the coverage questions of #386 (which parsers have only a
handful of fixtures, which lack tournament or non-Hold'em samples, which client
eras are untested) and can emit runner selections filtered by site or parser:

    python -m tools.corpus.coverage --emit-selections --parser PokerStarsToFpdb
    python -m tools.corpus.run --corpus <each emitted line>

The selection, file-walking and error-classification helpers are imported from
tools.corpus.run so a coverage scan and a regression run never disagree about
what a file, a room or a hand outcome is.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.corpus import fetch
from tools.corpus import run as corpus_run


@dataclass
class HandRecord:  # pylint: disable=too-many-instance-attributes
    """The coverage metadata of one hand (or, when no hand could be told apart, of one file)."""

    corpus: str
    file: str
    index: int | None
    parser: str
    room: str
    status: str
    category: str = ""
    reason: str = ""
    variant: str = ""
    base: str = ""
    limit: str = ""
    kind: str = ""
    currency: str = ""
    date: str = ""


def _parser_class_for(room: str, name: str) -> type:
    """The converter class for a file: the iPoker skin is told by the corpus-relative path."""
    if room == "iPoker":
        from fpdb_3_legacy.iPoker.dispatcher import get_parser_class_for_path  # noqa: PLC0415

        return get_parser_class_for_path(name)
    from fpdb_3_legacy.parser_registry import get_parser_class  # noqa: PLC0415

    return get_parser_class(room)


def scan_file(
    config: Any,
    corpus: str,
    name: str,
    path: Path,
    room: str,
    scrub: corpus_run._Scrubber,  # pylint: disable=protected-access
) -> list[HandRecord]:
    """Parse one native file with its room converter and record each hand's coverage metadata."""
    try:
        parser_class = _parser_class_for(room, name)
    except Exception as error:  # noqa: BLE001 - an unresolvable room is a finding
        return [HandRecord(corpus, name, None, "", room, corpus_run.REJECTED, "unknown-parser", scrub(str(error)))]

    records: list[HandRecord] = []

    def record(index: int | None, status: str, category: str = "", reason: str = "", hand: Any = None) -> None:
        gametype = getattr(hand, "gametype", None) or {}
        start = getattr(hand, "startTime", None)
        records.append(
            HandRecord(
                corpus,
                name,
                index,
                parser_class.__name__,
                room,
                status,
                category,
                scrub(reason),
                variant=str(gametype.get("category", "") or ""),
                base=str(gametype.get("base", "") or ""),
                limit=str(gametype.get("limitType", "") or ""),
                kind=str(gametype.get("type", "") or ""),
                currency=str(gametype.get("currency", "") or ""),
                date=start.date().isoformat() if isinstance(start, datetime.datetime) else "",
            )
        )

    try:
        parser = parser_class(config=config, in_path=str(path), autostart=False)
    except Exception as error:  # noqa: BLE001 - a converter that cannot open a file is a finding
        record(None, corpus_run.REJECTED, "crash", corpus_run._reason(error))  # pylint: disable=protected-access
        return records

    split = parser.processHand

    def recording(hand_text: str) -> Any:
        index = len(records) + 1
        try:
            hand = split(hand_text)
        except Exception as error:
            status, category = corpus_run._native_error(error)  # pylint: disable=protected-access
            record(index, status, category, corpus_run._reason(error))  # pylint: disable=protected-access
            raise
        record(index, corpus_run.READ, hand=hand)
        return hand

    # The converter's own loop decides what a hand is; only the outcome and the
    # gametype metadata are recorded on the way, as the runner does.
    parser.processHand = recording  # type: ignore[method-assign]
    try:
        parser.start()
    except Exception as error:  # noqa: BLE001 - anything the converter lets escape is a crash
        if not records or records[-1].category != "crash":
            record(None, corpus_run.REJECTED, "crash", corpus_run._reason(error))  # pylint: disable=protected-access
        return records
    if getattr(parser, "parsedObjectType", "HH") == "Summary":
        return [
            HandRecord(
                corpus, name, None, parser_class.__name__, room, corpus_run.SKIPPED, "summary-file", "a tournament summary, not hands"
            )
        ]
    if not records:
        return [
            HandRecord(
                corpus, name, None, parser_class.__name__, room, corpus_run.SKIPPED, "no-hands", "the converter found no hand in the file"
            )
        ]
    return records


def _new_parser_entry(room: str) -> dict[str, Any]:
    return {
        "room": room,
        "files": set(),
        "hands": 0,
        "accepted": 0,
        "rejected": Counter(),
        "skipped": Counter(),
        "variants": Counter(),
        "bases": Counter(),
        "limits": Counter(),
        "kinds": Counter(),
        "currencies": set(),
        "dates": [],
        "years": Counter(),
    }


def _accumulate(entry: dict[str, Any], record: HandRecord) -> None:
    """Fold one hand record into its parser's running totals."""
    entry["files"].add(f"{record.corpus}:{record.file}")
    if record.index is None:
        # A file-level outcome (converter crash, summary file, no hands found):
        # preserve its status -- a crash is a rejection, not a skip.
        bucket = entry["rejected"] if record.status == corpus_run.REJECTED else entry["skipped"]
        bucket[record.category or "file"] += 1
        return
    entry["hands"] += 1
    if record.status == corpus_run.READ:
        entry["accepted"] += 1
        for key, value in (
            ("variants", record.variant),
            ("bases", record.base),
            ("limits", record.limit),
            ("kinds", record.kind),
        ):
            if value:
                entry[key][value] += 1
        if record.currency:
            entry["currencies"].add(record.currency)
        if record.date:
            entry["dates"].append(record.date)
            entry["years"][record.date[:4]] += 1
    elif record.status == corpus_run.REJECTED:
        entry["rejected"][record.category or "rejected"] += 1
    else:
        entry["skipped"][record.category or "skipped"] += 1


def _serialize(entry: dict[str, Any]) -> dict[str, Any]:
    dates = entry["dates"]
    return {
        "room": entry["room"],
        "files": len(entry["files"]),
        "hands": entry["hands"],
        "accepted": entry["accepted"],
        "rejected": dict(sorted(entry["rejected"].items())),
        "skipped": dict(sorted(entry["skipped"].items())),
        "variants": dict(sorted(entry["variants"].items())),
        "bases": dict(sorted(entry["bases"].items())),
        "limits": dict(sorted(entry["limits"].items())),
        "kinds": dict(sorted(entry["kinds"].items())),
        "currencies": sorted(entry["currencies"]),
        "first_hand_date": min(dates) if dates else "",
        "last_hand_date": max(dates) if dates else "",
        "years": dict(sorted(entry["years"].items())),
    }


def build_matrix(records: Iterable[HandRecord]) -> dict[str, Any]:
    """Aggregate hand records into the per-parser coverage matrix."""
    parsers: dict[str, dict[str, Any]] = {}
    unattributed: list[str] = []
    for record in records:
        if not record.parser:
            unattributed.append(f"{record.corpus}:{record.file}")
            continue
        entry = parsers.setdefault(record.parser, _new_parser_entry(record.room))
        _accumulate(entry, record)
    matrix: dict[str, Any] = {"parsers": {}, "unattributed_files": sorted(set(unattributed))}
    for parser, entry in sorted(parsers.items()):
        matrix["parsers"][parser] = _serialize(entry)
    return matrix


def _dispatched_skins() -> list[tuple[type, str]]:
    """Every (converter class, room name) the iPoker skin dispatcher can return.

    Skins are dispatched per path instead of being registered one by one, so
    their classes never appear in PARSER_CLASS_REGISTRY -- yet the scan
    attributes their files to them (e.g. WinnerIPoker, ChampionPokerIPoker).
    """
    from fpdb_3_legacy.iPoker.dispatcher import IPOKER_SKINS, get_parser_class_for_skin  # noqa: PLC0415

    return [(get_parser_class_for_skin(skin), skin.site_name) for skin in IPOKER_SKINS]


def registered_parsers() -> dict[str, str]:
    """Every parser class fpdb can dispatch, as {class name: room name}."""
    from fpdb_3_legacy.parser_registry import PARSER_CLASS_REGISTRY  # noqa: PLC0415

    registered = {cls.__name__: room for room, cls in PARSER_CLASS_REGISTRY.items()}
    for cls, room in _dispatched_skins():
        registered.setdefault(cls.__name__, room)
    return registered


def parser_aliases() -> dict[str, str]:
    """Every accepted --parser spelling (class name or module name) -> class name.

    The matrix and the runner name parsers by class (``PokerStars``); the
    module spelling (``PokerStarsToFpdb``) is accepted too, as #386 uses it.
    Dispatched iPoker skin classes are accepted by class name as well,
    otherwise their files could not be selected with --parser.
    """
    from fpdb_3_legacy.parser_registry import PARSER_CLASS_REGISTRY  # noqa: PLC0415

    aliases: dict[str, str] = {}
    for cls in PARSER_CLASS_REGISTRY.values():
        aliases[cls.__name__] = cls.__name__
        module = cls.__module__.rsplit(".", 1)[-1]
        if module.endswith("ToFpdb"):
            aliases[module] = cls.__name__
    for cls, _room in _dispatched_skins():
        aliases.setdefault(cls.__name__, cls.__name__)
    return aliases


def canonical_parser_name(name: str) -> str:
    """Resolve an accepted parser class/module spelling or report a CLI error."""
    aliases = parser_aliases()
    if name not in aliases:
        known = ", ".join(sorted(aliases))
        raise fetch.CorpusError(f"unknown parser {name!r}; known parsers: {known}")
    return aliases[name]


def _validate_native_corpora(corpus_ids: list[str], registry: Mapping[str, fetch.Corpus]) -> None:
    """Keep native parser coverage selectors scoped to raw room histories."""
    for corpus_id in corpus_ids:
        corpus = registry.get(corpus_id)
        if corpus is None:
            raise fetch.CorpusError(f"unknown corpus {corpus_id!r}")
        if corpus.kind != "raw-room-hh":
            raise fetch.CorpusError(f"corpus {corpus_id!r} is {corpus.kind}, not raw-room-hh")


def missing_parsers(matrix: Mapping[str, Any], registered: Mapping[str, str]) -> list[str]:
    """Registered parsers with no fixture in the matrix, sorted by class name."""
    return sorted(parser for parser in registered if parser not in matrix["parsers"])


def find_gaps(matrix: Mapping[str, Any], registered: Mapping[str, str], *, min_hands: int = 20) -> list[str]:
    """The actionable coverage questions of #386, answered from the matrix.

    Parsers with no fixture at all are reported by :func:`missing_parsers`
    (and the Markdown section built on it) rather than here: with every
    dispatchable iPoker skin in the inventory that list is long, and the gap
    report stays focused on parsers whose fixtures exist but are thin.
    """
    gaps: list[str] = []
    for parser, room in sorted(registered.items()):
        entry = matrix["parsers"].get(parser)
        if entry is None:
            continue
        if entry["accepted"] < min_hands:
            gaps.append(f"{parser} ({room}): weak coverage, {entry['accepted']} accepted hands")
        if not entry["kinds"].get("tour"):
            gaps.append(f"{parser} ({room}): no tournament hand")
        if set(entry["variants"]) <= {"holdem"}:
            gaps.append(f"{parser} ({room}): Hold'em only, no other variant")
    return gaps


def render_markdown(report: Mapping[str, Any], *, command: str) -> str:
    """The human-readable coverage matrix, committable as docs/parser-coverage.md."""
    lines = [
        "# Native parser coverage matrix",
        "",
        "Generated by `tools.corpus.coverage` from the registered local raw-room-hh corpora.",
        "Regenerate with:",
        "",
        f"    {command}",
        "",
        "Counts are what the fixtures actually parse to today: a rejected hand still",
        "exercises its parser, but only accepted hands count towards variant, kind,",
        "currency and date coverage.",
        "",
        "| Parser | Room | Files | Hands | Accepted | Rejected | Variants | Ring/Tour | Currencies | First hand | Last hand |",
        "|---|---|---:|---:|---:|---:|---|---|---|---|---|",
    ]
    for parser, entry in report["parsers"].items():
        rejected = sum(entry["rejected"].values())
        variants = ", ".join(f"{name} {count}" for name, count in entry["variants"].items()) or "-"
        kinds = " / ".join(f"{name} {entry['kinds'].get(name, 0)}" for name in ("ring", "tour"))
        lines.append(
            f"| {parser} | {entry['room']} | {entry['files']} | {entry['hands']} | {entry['accepted']} "
            f"| {rejected} | {variants} | {kinds} | {', '.join(entry['currencies']) or '-'} "
            f"| {entry['first_hand_date'] or '-'} | {entry['last_hand_date'] or '-'} |"
        )
    missing = missing_parsers(report, report["registered_parsers"])
    lines += ["", f"## Parsers registered without any local fixture ({len(missing)} of {len(report['registered_parsers'])})", ""]
    lines += [f"- {parser} ({report['registered_parsers'][parser]})" for parser in missing] or ["- none"]
    lines += ["", "## Coverage gaps", ""]
    lines += [f"- {gap}" for gap in report["gaps"]] or ["- none"]
    lines += ["", "## Files that could not be attributed to a parser", ""]
    lines += [f"- {name}" for name in report["unattributed_files"]] or ["- none"]
    lines.append("")
    return "\n".join(lines)


def _matches(room: str, parser_name: str, site: str, wanted_parser: str) -> bool:
    if site and room.casefold() != site.casefold():
        return False
    return not wanted_parser or parser_name == wanted_parser


def runner_selections(
    corpus_ids: list[str],
    *,
    site: str = "",
    parser: str = "",
    limit: int | None = None,
    registry: Mapping[str, fetch.Corpus] | None = None,
    cache: Path | None = None,
) -> list[str]:
    """Return runner file selections matching a room or parser.

    The returned ``CORPUS:PATH`` values make the selection explicit in the
    runner report, so the same command can be compared with a baseline later.
    This is also the shared selection path used by ``--emit-selections``.
    """
    registry = fetch.load_registry() if registry is None else registry
    cache = fetch.cache_root() if cache is None else cache
    _validate_native_corpora(corpus_ids, registry)
    wanted_parser = canonical_parser_name(parser) if parser else ""
    resolved = _resolve(_plans(registry, corpus_ids, cache, limit))
    return [
        f"{plan.corpus.id}:{name}"
        for plan, name, _path, room, parser_name in resolved
        if room and parser_name and _matches(room, parser_name, site, wanted_parser)
    ]


def _plans(registry: Mapping[str, fetch.Corpus], corpus_ids: list[str], cache: Path, limit: int | None) -> list[Any]:
    selections = [corpus_run.Selection(corpus_id) for corpus_id in corpus_ids]
    return [
        corpus_run._plan(selection, registry, fetch.ROOT, cache, limit)  # pylint: disable=protected-access
        for selection in selections
    ]


def _resolve(plans: Iterable[Any]) -> list[tuple[Any, str, Path, str, str]]:
    """Each file's room and converter class name, resolved once for filtering and emission."""
    resolved: list[tuple[Any, str, Path, str, str]] = []
    for plan in plans:
        for name, path in plan.files:
            room = plan.rooms.get(name, "") or corpus_run.room_for(name, plan.corpus)
            parser_name = ""
            if room is not None:
                with contextlib.suppress(Exception):  # scan_file records the finding itself
                    parser_name = _parser_class_for(room, name).__name__
            resolved.append((plan, name, path, room or "", parser_name))
    return resolved


def _scan(resolved: Iterable[tuple[Any, str, Path, str, str]], site: str, wanted_parser: str) -> list[HandRecord]:
    records: list[HandRecord] = []
    with contextlib.ExitStack() as stack:
        stack.enter_context(corpus_run._quiet(True))  # pylint: disable=protected-access
        config = stack.enter_context(corpus_run.parser_config(fetch.ROOT))
        for plan, name, path, room, parser_name in resolved:
            if not room:
                if not site and not wanted_parser:
                    records.append(
                        HandRecord(
                            plan.corpus.id,
                            name,
                            None,
                            "",
                            "",
                            corpus_run.SKIPPED,
                            "unknown-room",
                            "no room directory in its path",
                        )
                    )
                continue
            if (site or wanted_parser) and not _matches(room, parser_name, site, wanted_parser):
                continue
            scrub = corpus_run._Scrubber()  # pylint: disable=protected-access
            scrub.add(plan.base)
            scrub.add(fetch.ROOT)
            records.extend(scan_file(config, plan.corpus.id, name, path, room, scrub))
    return records


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--corpus",
        action="append",
        default=[],
        metavar="ID",
        help="a registry corpus; repeatable (default: every local raw-room-hh corpus)",
    )
    parser.add_argument("--directory", type=Path, help="scan a private local folder without modifying or publishing its files")
    parser.add_argument("--site", default="", help="only files of this room (directory or registry name)")
    parser.add_argument("--parser", default="", dest="wanted_parser", help="only files of this converter class name")
    parser.add_argument(
        "--emit-selections",
        action="store_true",
        help="print runner CORPUS:PATH selections for the matching files instead of scanning",
    )
    parser.add_argument("--limit", type=int, help="only the first N files of each corpus, in name order")
    parser.add_argument("--min-hands", type=int, default=20, help="accepted hands below which a parser is reported as weak")
    parser.add_argument("--output", type=Path, help="write the JSON matrix there")
    parser.add_argument("--markdown", type=Path, help="write the Markdown matrix there")
    parser.add_argument("--cache", type=Path, default=fetch.cache_root(), help="the corpus cache of tools.corpus.fetch")
    return parser


def _build_report(records: list[HandRecord], corpus_ids: list[str], min_hands: int) -> dict[str, Any]:
    matrix = build_matrix(records)
    registered = registered_parsers()
    return {
        "tool": "tools.corpus.coverage",
        "corpora": corpus_ids,
        "parsers": matrix["parsers"],
        "unattributed_files": matrix["unattributed_files"],
        "registered_parsers": registered,
        "gaps": find_gaps(matrix, registered, min_hands=min_hands),
    }


def _write_report(report: Mapping[str, Any], args: argparse.Namespace) -> None:
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        command = "python -m tools.corpus.coverage"
        if args.corpus:
            command += "".join(f" --corpus {corpus_id}" for corpus_id in args.corpus)
        command += f" --markdown {args.markdown}"
        if args.output:
            command += f" --output {args.output}"
        args.markdown.write_text(render_markdown(report, command=command), encoding="utf-8")
    for parser_name, entry in report["parsers"].items():
        print(f"{parser_name}: {entry['accepted']}/{entry['hands']} hands accepted in {entry['files']} files")
    print(f"{len(report['gaps'])} coverage gaps, {len(report['unattributed_files'])} unattributed files")


def _coverage_plans(
    args: argparse.Namespace,
    registry: Mapping[str, fetch.Corpus],
    corpus_ids: list[str],
) -> list[Any]:
    if args.directory is not None:
        return [corpus_run.private_directory_plan(args.directory, limit=args.limit, cache=args.cache)]
    _validate_native_corpora(corpus_ids, registry)
    return _plans(registry, corpus_ids, args.cache, args.limit)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.directory is not None and (args.corpus or args.emit_selections):
            raise fetch.CorpusError("--directory cannot be combined with --corpus or --emit-selections")
        registry = fetch.load_registry()
        corpus_ids = ["local-private"] if args.directory is not None else args.corpus or sorted(
            corpus.id for corpus in registry.values() if corpus.kind == "raw-room-hh" and not corpus.downloadable
        )
        if not corpus_ids:
            raise fetch.CorpusError("no local raw-room-hh corpus is registered")
        resolved = _resolve(_coverage_plans(args, registry, corpus_ids))
        if args.emit_selections:
            for selection in runner_selections(
                corpus_ids,
                site=args.site,
                parser=args.wanted_parser,
                limit=args.limit,
                registry=registry,
                cache=args.cache,
            ):
                print(selection)
            return 0
        wanted_parser = args.wanted_parser
        if wanted_parser:
            wanted_parser = canonical_parser_name(wanted_parser)
        records = _scan(resolved, args.site, wanted_parser)
        if args.directory is not None:
            for record in records:
                if record.status == corpus_run.REJECTED:
                    record.reason = "private input failed; details are redacted from shared reports"
    except fetch.CorpusError as exc:
        print(f"coverage: error: {exc}", file=sys.stderr)
        return 2

    _write_report(_build_report(records, corpus_ids, args.min_hands), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
