"""Generate the per-category capability matrix of #380 from code evidence.

Every cell is derived from the code or from a measured scan, never declared by
hand, so the matrix cannot drift from what fpdb actually does:

- **PHH import**: the variants of ``phh_import.GAMES`` mapping to the category.
- **PHH export**: ``phh_export.phh_export_capability`` evaluated for each
  limit type fpdb uses for the category (PHH mappings plus limit types
  observed in the native scan), refusals carrying their explicit reason.
- **Round-trip**: the PHH variants that are lossless on both sides.
- **PokerKit oracle**: the PHH fixtures of ``tests/fixtures/phh`` whose
  variant maps to the category and carry PokerKit-computed reference results
  (``pokerkit_results.json``); the systematic differential validation is #385.
- **Native corpus**: accepted hands per category measured by a
  ``tools.corpus.coverage`` scan of the local raw-room-hh corpora.
- **Replay / stats**: model-level support, derived from the ``Hand`` subclass
  of the category's base (``Hand.py``); the stats modules operate on the
  recorded actions generically. Corpus-level certification of both is the
  #384 phase-2 work, and the matrix says so rather than overclaiming.

Run from the repository root:

    python -m tools.capability_matrix --markdown docs/capability-matrix.md --output reports/capability-matrix.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from tools.corpus import coverage, fetch

REPO_ROOT = Path(__file__).resolve().parents[1]
PHH_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "phh"

#: Limit type evaluated for a category no mapping and no scanned hand names.
#: The refusal of an unmapped category does not depend on it; the choice only
#: keeps the evaluated game dict realistic.
BASE_DEFAULT_LIMIT = {"hold": "nl", "stud": "fl", "draw": "fl"}

#: The Hand subclass that replays and stats a category's base (Hand.py).
BASE_HAND_CLASS = {"hold": "HoldemOmahaHand", "stud": "StudHand", "draw": "DrawHand"}

_VARIANT_LINE = re.compile(r'^variant\s*=\s*"(?P<variant>[^"]+)"', re.MULTILINE)


def _games_by_category() -> dict[str, list[tuple[str, Any]]]:
    """The PHH variants mapping to each fpdb category, from phh_import.GAMES."""
    from fpdb_3_legacy.phh_import import GAMES  # noqa: PLC0415

    by_category: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    for variant, mapping in GAMES.items():
        by_category[mapping.category].append((variant, mapping))
    return by_category


def _pokerkit_fixtures() -> dict[str, list[str]]:
    """The PHH fixtures carrying PokerKit reference results, per fpdb category."""
    from fpdb_3_legacy.phh_import import GAMES  # noqa: PLC0415

    results = json.loads((PHH_FIXTURES / "pokerkit_results.json").read_text(encoding="utf-8"))
    by_category: dict[str, list[str]] = defaultdict(list)
    for name in sorted(results):
        text = (PHH_FIXTURES / f"{name}.phh").read_text(encoding="utf-8")
        match = _VARIANT_LINE.search(text)
        if match is None:
            continue
        mapping = GAMES.get(match["variant"])
        if mapping is not None:
            by_category[mapping.category].append(name)
    return by_category


def _native_scan(limit: int | None) -> tuple[dict[str, int], dict[str, set[str]], dict[str, set[str]]]:
    """Accepted hands, parsing parsers and observed limit types per category."""
    registry = fetch.load_registry()
    corpus_ids = sorted(c.id for c in registry.values() if c.kind == "raw-room-hh" and not c.downloadable)
    plans = coverage._plans(registry, corpus_ids, fetch.cache_root(), limit)  # pylint: disable=protected-access
    records = coverage._scan(coverage._resolve(plans), "", "")  # pylint: disable=protected-access
    hands: dict[str, int] = defaultdict(int)
    parsers: dict[str, set[str]] = defaultdict(set)
    limits: dict[str, set[str]] = defaultdict(set)
    for record in records:
        if record.status == coverage.corpus_run.READ and record.variant:
            hands[record.variant] += 1
            parsers[record.variant].add(record.parser)
            if record.limit:
                limits[record.variant].add(record.limit)
    return dict(hands), {category: set(names) for category, names in parsers.items()}, {c: set(v) for c, v in limits.items()}


def _export_cell(category: str, limit_types: list[str]) -> dict[str, Any]:
    """The PHH export capability of a category at each limit type fpdb uses."""
    from fpdb_3_legacy.phh_export import phh_export_capability  # noqa: PLC0415

    evaluated = {}
    for limit_type in limit_types:
        capability = phh_export_capability({"category": category, "limitType": limit_type, "type": "ring"})
        evaluated[limit_type] = {
            "variant": capability.variant,
            "supported": capability.supported,
            "lossless": capability.lossless,
            "reason": capability.reason,
        }
    return evaluated


def build_matrix(limit: int | None = None, *, scan_native: bool = True) -> dict[str, Any]:
    """The whole matrix: every canonical category of Card.games, with evidence."""
    from fpdb_3_legacy.Card import games  # noqa: PLC0415

    games_by_category = _games_by_category()
    pokerkit = _pokerkit_fixtures()
    native_hands: dict[str, int] = {}
    native_parsers: dict[str, set[str]] = {}
    native_limits: dict[str, set[str]] = {}
    if scan_native:
        native_hands, native_parsers, native_limits = _native_scan(limit)

    categories: dict[str, Any] = {}
    for category, info in games.items():
        base = info[0]
        mappings = games_by_category.get(category, [])
        limit_types = sorted({mapping.limit_type for _, mapping in mappings} | native_limits.get(category, set()))
        if not limit_types:
            limit_types = [BASE_DEFAULT_LIMIT[base]]
        export = _export_cell(category, limit_types)
        round_trip = [
            variant
            for variant, mapping in mappings
            if mapping.lossless and export.get(mapping.limit_type, {}).get("lossless")
        ]
        categories[category] = {
            "base": base,
            "hand_class": BASE_HAND_CLASS[base],
            "phh_import": [
                {"variant": variant, "limit_type": mapping.limit_type, "lossless": mapping.lossless}
                for variant, mapping in sorted(mappings)
            ],
            "phh_export": export,
            "round_trip": sorted(round_trip),
            "pokerkit_fixtures": pokerkit.get(category, []),
            "native_hands": native_hands.get(category, 0),
            "native_parsers": sorted(native_parsers.get(category, set())),
            "replay": f"model-level ({BASE_HAND_CLASS[base]})",
            "stats": "model-level (generic over recorded actions)",
        }
    return {
        "tool": "tools.capability_matrix",
        "scan": {"native": scan_native, "limit": limit},
        "categories": categories,
    }


def render_markdown(matrix: dict[str, Any], *, command: str) -> str:
    """The human-readable matrix, committable as docs/capability-matrix.md."""
    lines = [
        "# Capability matrix per game category",
        "",
        "Generated by `tools.capability_matrix` from code evidence — every cell is derived",
        "from the code or from a measured scan, never declared by hand. Regenerate with:",
        "",
        f"    {command}",
        "",
        "Column evidence:",
        "",
        "- **Import PHH / Export PHH / Round-trip**: `phh_import.GAMES` and",
        "  `phh_export.phh_export_capability`; refusals carry their explicit reason.",
        "- **PokerKit oracle**: fixtures of `tests/fixtures/phh` with PokerKit-computed",
        "  reference results. The systematic differential validation is #385.",
        "- **Native corpus**: accepted hands measured by a `tools.corpus.coverage` scan",
        "  of the local raw-room-hh corpora.",
        "- **Replay / Stats**: model-level support (the `Hand` subclass of the category's",
        "  base; the stats modules are generic over recorded actions). Corpus-level",
        "  certification of both is #384 phase 2 — these cells do not overclaim it.",
        "",
    ]
    scan = matrix.get("scan") or {}
    if not scan.get("native", True):
        lines += [
            "> Native corpus column: scan SKIPPED (--no-native-scan) — 'none' means unobserved, not measured missing coverage.",
            "",
        ]
    elif scan.get("limit") is not None:
        lines += [
            f"> Native corpus column: BOUNDED scan (--limit {scan['limit']}) — counts are lower bounds; 'none' means unobserved within the bound.",
            "",
        ]
    lines += [
        "| Category | Base | Import PHH | Export PHH | Round-trip | PokerKit oracle | Native corpus | Replay | Stats |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for category, entry in matrix["categories"].items():
        imports = ", ".join(f"{item['variant']} ({item['limit_type']})" for item in entry["phh_import"]) or "—"
        export_parts = []
        for limit_type, capability in entry["phh_export"].items():
            if capability["lossless"]:
                export_parts.append(f"{limit_type} lossless")
            elif capability["supported"]:
                export_parts.append(f"{limit_type} lossy")
            else:
                export_parts.append(f"{limit_type} refused")
        export = "; ".join(export_parts) or "—"
        reasons = sorted({c["reason"] for c in entry["phh_export"].values() if c["reason"]})
        if reasons and not any(c["lossless"] for c in entry["phh_export"].values()):
            export += f" ({reasons[0]})"
        round_trip = ", ".join(entry["round_trip"]) or "—"
        pokerkit = f"{len(entry['pokerkit_fixtures'])} fixtures" if entry["pokerkit_fixtures"] else "—"
        if entry["native_hands"]:
            hands = entry["native_hands"]
            parsers = len(entry["native_parsers"])
            native = f"{hands} hand{'s' if hands != 1 else ''} / {parsers} parser{'s' if parsers != 1 else ''}"
        else:
            native = "none"
        lines.append(
            f"| {category} | {entry['base']} | {imports} | {export} | {round_trip} "
            f"| {pokerkit} | {native} | {entry['replay']} | {entry['stats']} |"
        )
    lines.append("")
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, help="write the JSON matrix there")
    parser.add_argument("--markdown", type=Path, help="write the Markdown matrix there")
    parser.add_argument("--limit", type=int, help="only the first N files of each corpus in the native scan")
    parser.add_argument("--no-native-scan", action="store_true", help="skip the native scan (native cells become empty)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        matrix = build_matrix(args.limit, scan_native=not args.no_native_scan)
    except fetch.CorpusError as exc:
        print(f"capability-matrix: error: {exc}", file=sys.stderr)
        return 2
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        command = "python -m tools.capability_matrix"
        if args.no_native_scan:
            command += " --no-native-scan"
        if args.limit is not None:
            command += f" --limit {args.limit}"
        command += f" --markdown {args.markdown}"
        if args.output:
            command += f" --output {args.output}"
        args.markdown.write_text(render_markdown(matrix, command=command), encoding="utf-8")
    categories = matrix["categories"]
    importable = sum(1 for entry in categories.values() if entry["phh_import"])
    print(f"{len(categories)} categories, {importable} importable from PHH")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
