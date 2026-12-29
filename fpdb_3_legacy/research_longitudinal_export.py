"""The versioned longitudinal export format (#1062, third tranche).

The first two tranches compute longitudinal studies locally; this module lets
one leave the machine under the #1061 privacy contract. The document is a new
kind in the #1061 schema family -- same ``schema`` id, same integer
``schema_version`` gate, same manifest shape and the same ``content_hash`` --
so a consumer verifies it with #1061's own :func:`verify_manifest`, and the
safe configuration is the default configuration, as everywhere in #1061.

What the format writes, and what it never writes
------------------------------------------------
Never: source hand ids, screen names, account identifiers, and the exact
timestamps of individual hands (``hand_ids``, ``actual_start``,
``actual_end`` are stripped from the report; transition events keep their
date but not their hand id). Every *observed* timestamp in the export is
coarsened to its date -- transition dates, session bounds -- so no exact
hand time is written; the only time-precise values are the caller's own
window bounds and cutoff, which are the question, not the data. #1061
already exports the population's window start/end timestamps, so
date-granularity event data stays inside that line; hand-level identifiers
do not.

Small windows: a window holding fewer hands than ``small_cell_threshold``
is a small cell itself. Its result figures (profit, bb/100, drawdown, priced
EV, interval bounds) and its dated events are withheld -- a one-hand window
cannot expose a single hand's result through the window-level fields --
while its counts and composition stay, as the document-level sample #1061
always exports. A threshold of 0 disables suppression explicitly.

Permissions, reusing #1061's :class:`ExportConfig` as-is:

* identity filters (``player`` and friends) are redacted from the criteria by
  default, through #1061's own :func:`_redact_criteria` -- the shape of the
  question survives, the names do not;
* rake figures follow ``include_rake`` (off by default);
* stake-carrying sections -- the per-stake exposure and the dated
  stake-transition events -- follow ``include_stakes``; without it they are
  withheld whole, the way #1061 refuses a grouping keyed by a stake;
* the uncertainty interval follows ``include_intervals``;
* small cells follow ``small_cell_threshold``: per-stake rows under the
  threshold are withheld one by one, and the session quote series is
  withheld *whole* when any session is under it -- the chained open/close
  values would otherwise let a reader subtract a withheld session out of its
  neighbours.

Hand-count windows are exportable here, unlike #1061's population export:
that refusal exists because ``build_export`` must embed an engine-expressible
query, and this document carries computed aggregates instead -- no hand is
ever named either way.

Out of scope for this tranche (#1062 follow-ups): any UI. The consented
paired comparison lives in :mod:`research_longitudinal_paired`.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NoReturn

from fpdb_3_legacy import __version__ as FPDB_VERSION

from .analytics_query import bound_value
from .research_export import MANIFEST_FILE, ExportConfig, _csv_cell, _redact_criteria
from .research_export_manifest import EXPORT_SCHEMA_ID, EXPORT_SCHEMA_VERSION, content_hash
from .research_longitudinal import Window, WindowReport, _report_from_rows, _window_query, read_series
from .research_longitudinal_series import SessionQuote, StakeTransition, session_quotes, stake_transitions

#: The document kind, inside the #1061 schema family.
KIND_LONGITUDINAL_STUDY: Final = "longitudinal_window_study"

#: The files :meth:`LongitudinalExport.write` produces.
LONGITUDINAL_FILE: Final = "longitudinal.json"
QUOTES_FILE: Final = "quotes.csv"

#: The generator name stamped into the document and the manifest.
LONGITUDINAL_GENERATOR_NAME: Final = "fpdb-3 research_longitudinal_export"

#: The inference limits every longitudinal export states, so a consumer who
#: reads only the data file still reads them.
LONGITUDINAL_LIMITS: Final[tuple[str, ...]] = (
    "Descriptive only: observed profit, stake transitions and quote curves are not evidence of skill, "
    "coaching or a recommendation to move up.",
    "Aggregate window figures only: no hand ids, screen names, account identifiers or per-hand histories "
    "are included, and the exact timestamps of individual hands are never written.",
    "The uncertainty interval resamples sessions, the named unit; hands inside a session are not independent draws.",
    "All-in adjusted EV covers priced hands only; rewards/rakeback are not recorded and are never derived from profit.",
    "A withheld section or a suppressed cell is withheld by rule, not a zero: read the suppression "
    "counts and the redactions in the document and the manifest.",
    "A window below the small-cell threshold exports counts and composition only: its result figures "
    "and dated events are withheld.",
    "Offline research only: this export performs no network access, includes no tracking, and is not an "
    "automatic upload.",
)

#: The sections every longitudinal document carries.
_REQUIRED_SECTIONS: Final[tuple[str, ...]] = (
    "generator",
    "population",
    "sample",
    "missingness",
    "report",
    "transitions",
    "quotes",
    "suppression",
    "redactions",
    "notes",
    "limits",
    "disclosure_review",
)

#: The JSON Schema of the longitudinal document, as data, for the independent
#: validator in the tests (which shares no code with this writer).
LONGITUDINAL_JSON_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": [
        "schema",
        "schema_version",
        "kind",
        "generator",
        "population",
        "sample",
        "missingness",
        "report",
        "transitions",
        "quotes",
        "suppression",
        "redactions",
        "notes",
        "limits",
        "disclosure_review",
    ],
    "properties": {
        "schema": {"type": "string", "enum": [EXPORT_SCHEMA_ID]},
        "schema_version": {"type": "integer", "minimum": 1},
        "kind": {"type": "string", "enum": [KIND_LONGITUDINAL_STUDY]},
        "study_id": {"type": ["string", "null"]},
        "generator": {
            "type": "object",
            "required": ["name", "version"],
            "properties": {"name": {"type": "string"}, "version": {"type": "string"}},
        },
        "population": {
            "type": "object",
            "required": ["criteria", "window", "cutoff"],
            "properties": {
                "criteria": {"type": "object"},
                "window": {
                    "type": "object",
                    "required": ["description", "start", "end", "hand_count"],
                    "properties": {
                        "description": {"type": "string"},
                        "start": {"type": ["string", "null"]},
                        "end": {"type": ["string", "null"]},
                        "hand_count": {"type": ["integer", "null"], "minimum": 1},
                    },
                },
                "cutoff": {"type": ["object", "null"]},
            },
        },
        "sample": {
            "type": "object",
            "required": ["hands", "sessions", "distinct_days", "players"],
            "properties": {
                "hands": {"type": "integer", "minimum": 0},
                "sessions": {"type": "integer", "minimum": 0},
                "distinct_days": {"type": "integer", "minimum": 0},
                "players": {"type": "integer", "minimum": 0},
            },
        },
        "missingness": {
            "type": "object",
            "required": ["hands", "ev_priced_hands", "rewards_status"],
            "properties": {
                "hands": {"type": "integer", "minimum": 0},
                "ev_priced_hands": {"type": "integer", "minimum": 0},
                "rewards_status": {"type": "string"},
            },
        },
        "report": {"type": "object"},
        "transitions": {"type": "array", "items": {"type": "object"}},
        "quotes": {"type": "array", "items": {"type": "object"}},
        "suppression": {
            "type": "object",
            "required": ["small_cell_threshold", "suppressed_cells", "withheld_sections"],
            "properties": {
                "small_cell_threshold": {"type": "integer", "minimum": 0},
                "suppressed_cells": {"type": "integer", "minimum": 0},
                "withheld_sections": {"type": "array", "items": {"type": "string"}},
            },
        },
        "redactions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["field", "reason"],
                "properties": {"field": {"type": "string"}, "reason": {"type": "string"}},
            },
        },
        "notes": {"type": "array", "items": {"type": "string"}},
        "limits": {"type": "array", "items": {"type": "string"}},
        "disclosure_review": {"type": "object"},
    },
}


# ---------------------------------------------------------------------------
# The permission filters, each a pure function of the computed study.
# ---------------------------------------------------------------------------


def _exported_report(
    report: WindowReport,
    config: ExportConfig,
    redactions: list[dict[str, str]],
    withheld: list[str],
    prefix: str = "report",
) -> tuple[dict[str, Any], int, bool]:
    """The report dict with #1061's permissions applied, its suppressed cells, and whether the window is a small cell.

    ``prefix`` names the report in redaction and withholding entries, so a
    caller exporting two reports (the paired analysis) can tell them apart.
    Hand ids and the exact timestamps of individual hands are stripped, never
    redacted: they are not written at all. Rake, intervals and the per-stake
    exposure follow their permissions; exposure rows under the small-cell
    threshold are withheld one by one and counted. A window holding fewer
    hands than the threshold is a small cell itself: its result figures are
    withheld, so a one-hand window cannot expose a single hand's result
    through the window-level fields. Counts and composition stay -- they are
    the document-level sample #1061 always exports.
    """
    document = report.as_dict()
    for key in ("hand_ids", "actual_start", "actual_end"):
        document.pop(key, None)
    if not config.include_rake:
        redactions.append(
            {
                "field": f"{prefix}.rake_minor",
                "reason": "rake figures are exported only when explicitly permitted (include_rake)",
            }
        )
        document["rake_minor"] = None
        document["rake_per_100_hands"] = None
    if not config.include_intervals:
        redactions.append(
            {
                "field": f"{prefix}.uncertainty.interval",
                "reason": "interval bounds travel only when permitted (include_intervals)",
            }
        )
        document["uncertainty"]["low"] = None
        document["uncertainty"]["high"] = None
    suppressed = 0
    if not config.include_stakes:
        redactions.append(
            {
                "field": f"{prefix}.stake_exposure",
                "reason": "stake levels are exported only when permitted (include_stakes)",
            }
        )
        withheld.append(f"{prefix}.stake_exposure")
        document["stake_exposure"] = []
    else:
        exposure = document["stake_exposure"]
        kept = [row for row in exposure if row["hands"] >= config.small_cell_threshold]
        document["stake_exposure"] = kept
        suppressed = len(exposure) - len(kept)
    small_window = 0 < report.hands < config.small_cell_threshold
    if small_window:
        redactions.append(
            {
                "field": f"{prefix}.results",
                "reason": "the window holds fewer hands than the small-cell threshold; its result figures are withheld",
            }
        )
        withheld.append(f"{prefix}.results")
        for key in (
            "profit_minor",
            "profit_bb",
            "bb_per_100",
            "max_drawdown_minor",
            "max_drawdown_bb",
            "rake_minor",
            "rake_per_100_hands",
        ):
            document[key] = None
        document["ev"]["ev_bb_per_100"] = None
        document["uncertainty"]["low"] = None
        document["uncertainty"]["high"] = None
    return document, suppressed, small_window


def _exported_transitions(
    transitions: Sequence[StakeTransition],
    config: ExportConfig,
    redactions: list[dict[str, str]],
    withheld: list[str],
    small_window: bool,
) -> list[dict[str, Any]]:
    """The dated transition events, gated on the stake permission and the window size.

    The events carry exact big-blind values, so they follow ``include_stakes``
    like the exposure does, and a small window withholds its events like its
    results. The hand id is stripped from every event and the timestamp is
    coarsened to its date: a dated event stays, a named hand and an exact
    hand time never do.
    """
    if not config.include_stakes:
        redactions.append(
            {
                "field": "transitions",
                "reason": "stake-transition events carry exact stake levels and are exported only "
                "when permitted (include_stakes)",
            }
        )
        withheld.append("transitions")
        return []
    if small_window:
        redactions.append(
            {
                "field": "transitions",
                "reason": "the window holds fewer hands than the small-cell threshold; its events are withheld",
            }
        )
        withheld.append("transitions")
        return []
    return [
        {
            **{key: value for key, value in event.as_dict().items() if key not in ("hand_id", "at")},
            "at": event.at.date().isoformat(),
        }
        for event in transitions
    ]


def _exported_quotes(
    quotes: Sequence[SessionQuote],
    config: ExportConfig,
    withheld: list[str],
) -> tuple[list[dict[str, Any]], int]:
    """The session quote series, withheld whole when any session is a small cell.

    The candles chain (a close is the next open), so withholding one session
    would let a reader subtract it out of its neighbours: the series travels
    whole or not at all, and the withheld session count is stated. Session
    bounds are coarsened to their dates, like every observed timestamp in
    this export.
    """
    small = [quote for quote in quotes if quote.hands < config.small_cell_threshold]
    if small:
        withheld.append("quotes")
        return [], len(quotes)
    exported = []
    for quote in quotes:
        data = quote.as_dict()
        data["start"] = quote.start.date().isoformat()
        data["end"] = quote.end.date().isoformat()
        exported.append(data)
    return exported, 0


def _quotes_csv(quotes: Sequence[Mapping[str, Any]]) -> str:
    """The quote series as deterministic CSV, for a charting tool."""
    columns = ("number", "start", "end", "hands", "open_bb", "high_bb", "low_bb", "close_bb", "profit_bb")
    lines = [",".join(columns)]
    for quote in quotes:
        lines.append(",".join(_csv_cell(quote[column]) for column in columns))
    return "\n".join(lines) + "\n"


def _notes(report: WindowReport, withheld: Sequence[str]) -> list[str]:
    """The report's own notes plus what this export withheld and why."""
    notes = list(report.notes)
    notes.append("Source hand ids and the exact timestamps of individual hands are never written to this export.")
    if withheld:
        notes.append(f"Withheld sections: {', '.join(withheld)}; see the suppression counts and redactions.")
    if "quotes" in withheld:
        notes.append(
            "The session quote series is withheld whole when any session is below the small-cell "
            "threshold: its chained open/close values would let a reader subtract a withheld session out."
        )
    return notes


def _describe(criteria: Mapping[str, Any], window: Window, cutoff: Mapping[str, Any] | None) -> str:
    """A readable rendering of the question, built from the *redacted* criteria.

    Same side-door protection as #1061's own description: a screen name cannot
    reach the manifest through the description.
    """
    lines = [f"kind: {KIND_LONGITUDINAL_STUDY}", f"window: {window.describe()}"]
    if criteria:
        rendered = ", ".join(f"{name}={value!r}" for name, value in sorted(criteria.items()))
        lines.append(f"filters: {rendered}")
    if cutoff is not None:
        lines.append(f"cutoff: strictly before {cutoff['start_time']} ({cutoff['provenance']})")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The export.
# ---------------------------------------------------------------------------


def _prepare_longitudinal_files(staging: Path, paths: dict[str, Path], export: LongitudinalExport) -> None:
    for key, document in (("document", export.document), ("manifest", export.manifest)):
        (staging / paths[key].name).write_text(
            json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n", encoding="utf-8"
        )
    if export.quotes_csv is not None:
        (staging / QUOTES_FILE).write_text(export.quotes_csv, encoding="utf-8")


@dataclass(frozen=True)
class LongitudinalExport:
    """One longitudinal export: the document, its manifest and the quotes CSV."""

    document: dict[str, Any]
    manifest: dict[str, Any]
    quotes_csv: str | None

    @property
    def hash(self) -> str:
        """The content hash the manifest stamps."""
        return str(self.manifest["content_hash"])

    def write(self, directory: str | Path) -> dict[str, Path]:
        """Write the files to a local directory, and nothing else.

        No network, no upload, no telemetry: the directory the caller chose is
        the only place these bytes go. A re-write that withholds the quote
        series removes a stale ``quotes.csv`` from the directory, so the
        directory never contradicts the manifest it just replaced.
        """
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        paths = {
            "document": target / LONGITUDINAL_FILE,
            "manifest": target / MANIFEST_FILE,
        }
        if self.quotes_csv is not None:
            paths["quotes"] = target / QUOTES_FILE
        # Prepare every file before changing the destination. Keep the previous
        # files until installation finishes so a failed rename can be undone.
        staging = Path(tempfile.mkdtemp(prefix=".longitudinal-", dir=target))
        backups: list[tuple[Path, Path]] = []
        installed: list[Path] = []
        cleanup = True
        try:
            _prepare_longitudinal_files(staging, paths, self)
            try:
                for destination in (*paths.values(), *((target / QUOTES_FILE,) if self.quotes_csv is None else ())):
                    if destination.is_dir() and not destination.is_symlink():
                        raise IsADirectoryError(destination)
                    if destination.exists() or destination.is_symlink():
                        backup = staging / (destination.name + ".previous")
                        destination.replace(backup)
                        backups.append((destination, backup))
                    if destination in paths.values():
                        (staging / destination.name).replace(destination)
                        installed.append(destination)
            except OSError:
                cleanup = False
                for destination in reversed(installed):
                    destination.unlink(missing_ok=True)
                for destination, backup in reversed(backups):
                    backup.replace(destination)
                cleanup = True
                raise
        finally:
            if cleanup:
                shutil.rmtree(staging, ignore_errors=True)
        return paths


def export_longitudinal_study(
    db: Any,
    filters: Mapping[str, Any],
    window: Window,
    *,
    config: ExportConfig | None = None,
    study_id: str = "",
) -> LongitudinalExport:
    """The versioned, permission-filtered, deterministic export of one window study.

    The series is read once and feeds the report, the transitions and the
    quotes, so the three can never disagree. The manifest carries #1061's
    ``content_hash`` over the canonical document: #1061's own
    :func:`verify_manifest` verifies it unchanged. Local only, deterministic:
    the same rows and the same config always produce the same bytes.
    """
    config = config or ExportConfig()
    query = _window_query(filters, window)
    rows = read_series(db, filters, window)
    report = _report_from_rows(rows, window)
    redactions: list[dict[str, str]] = []
    criteria = _redact_criteria(query.filters, "filters", config, redactions)
    withheld: list[str] = []
    report_dict, suppressed_cells, small_window = _exported_report(report, config, redactions, withheld)
    transitions_list = _exported_transitions(stake_transitions(rows), config, redactions, withheld, small_window)
    quotes_list, quote_cells = _exported_quotes(session_quotes(rows), config, withheld)
    suppressed_cells += quote_cells
    document: dict[str, Any] = {
        "schema": EXPORT_SCHEMA_ID,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "kind": KIND_LONGITUDINAL_STUDY,
        "study_id": study_id or None,
        "generator": {"name": LONGITUDINAL_GENERATOR_NAME, "version": FPDB_VERSION},
        "population": {
            "criteria": criteria,
            "window": {
                "description": window.describe(),
                "start": bound_value(window.start) if window.start is not None else None,
                "end": bound_value(window.end) if window.end is not None else None,
                "hand_count": window.hand_count,
            },
            "cutoff": (
                {
                    "start_time": bound_value(query.cutoff.start_time),
                    "provenance": query.cutoff.provenance,
                }
                if query.cutoff is not None
                else None
            ),
        },
        "sample": {
            "hands": report_dict["hands"],
            "sessions": report_dict["sessions"],
            "distinct_days": report_dict["distinct_days"],
            "players": report_dict["players"],
        },
        "missingness": {
            "hands": report_dict["hands"],
            "ev_priced_hands": report_dict["ev"]["calculated_hands"],
            "rewards_status": report_dict["rewards_status"],
        },
        "report": report_dict,
        "transitions": transitions_list,
        "quotes": quotes_list,
        "suppression": {
            "small_cell_threshold": config.small_cell_threshold,
            "suppressed_cells": suppressed_cells,
            "withheld_sections": withheld,
        },
        "redactions": redactions,
        "notes": _notes(report, withheld),
        "limits": list(LONGITUDINAL_LIMITS),
    }
    document["disclosure_review"] = {
        "small_cell_threshold": config.small_cell_threshold,
        "suppressed_cells": suppressed_cells,
        "redactions": len(redactions),
        "room_disclosed": config.include_room,
        "stakes_disclosed": config.include_stakes,
        "rake_included": config.include_rake,
        "reviewed": False,
        "note": (
            "A human should review this manifest before the export leaves the local machine: "
            "suppression and redaction are defaults, not a guarantee against every re-identification."
        ),
    }
    manifest: dict[str, Any] = {
        "schema": EXPORT_SCHEMA_ID,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "kind": "export_manifest",
        "generator": {"name": LONGITUDINAL_GENERATOR_NAME, "version": FPDB_VERSION},
        "content_hash": content_hash(document),
        "hash_algorithm": "sha256",
        "canonicalization": "json sort_keys, compact separators, ensure_ascii",
        "query_description": _describe(criteria, window, document["population"]["cutoff"]),
        "counts": {
            "transitions": len(transitions_list),
            "quotes": len(quotes_list),
            "suppressed_cells": suppressed_cells,
            "redactions": len(redactions),
        },
        "config": config.as_dict(),
        "files": {
            "document": LONGITUDINAL_FILE,
            "quotes": QUOTES_FILE if "quotes" not in withheld else None,
        },
        "disclosure_review": document["disclosure_review"],
    }
    return LongitudinalExport(
        document=document,
        manifest=manifest,
        quotes_csv=_quotes_csv(quotes_list) if "quotes" not in withheld else None,
    )


# ---------------------------------------------------------------------------
# Reading an export back: the version gate and the structural self-check.
# ---------------------------------------------------------------------------


def _check_version_gate(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The schema id, version and kind gate, refusals included."""
    if document.get("schema") != EXPORT_SCHEMA_ID:
        fail(f"unknown export schema {document.get('schema')!r}; expected {EXPORT_SCHEMA_ID!r}")
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        fail("schema_version must be an integer")
    if version > EXPORT_SCHEMA_VERSION:
        fail(
            f"export schema {version} is newer than {EXPORT_SCHEMA_VERSION}; "
            "upgrade fpdb-3 rather than reading it half-way"
        )
    if version < 1:
        fail(f"schema_version must be positive, not {version}")
    if document.get("kind") != KIND_LONGITUDINAL_STUDY:
        fail(f"unknown export kind {document.get('kind')!r}; expected {KIND_LONGITUDINAL_STUDY!r}")


def _check_sample_units(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The sample units are non-negative integers."""
    sample = document["sample"]
    if not isinstance(sample, Mapping):
        fail("sample must be an object")
    for key in ("hands", "sessions", "distinct_days", "players"):
        value = sample.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            fail(f"sample.{key} must be a non-negative integer")


def validate_longitudinal_document(document: Any, *, source: str = "") -> None:
    """The structural self-check of a longitudinal document.

    Refuses a document this module did not write or cannot read: the wrong
    schema id, a version newer than this module understands, the wrong kind, a
    missing section. The independent validator in the tests checks the same
    document against :data:`LONGITUDINAL_JSON_SCHEMA` with separate code, so
    the schema and the writer cannot drift without a test noticing.
    """

    def fail(message: str) -> NoReturn:
        raise ValueError(f"{message} [{source}]" if source else message)

    if not isinstance(document, Mapping):
        fail(f"an export must be an object, got {type(document).__name__}")
    _check_version_gate(document, fail)
    for key in _REQUIRED_SECTIONS:
        if key not in document:
            fail(f"the export is missing {key!r}")
    _check_sample_units(document, fail)


def load_longitudinal_export(path: str | Path) -> dict[str, Any]:
    """Read a longitudinal document back, refusing anything newer or unknown."""
    source = Path(path)
    document: dict[str, Any] = json.loads(source.read_text(encoding="utf-8"))
    validate_longitudinal_document(document, source=str(source))
    return document


__all__ = [
    "KIND_LONGITUDINAL_STUDY",
    "LONGITUDINAL_FILE",
    "LONGITUDINAL_JSON_SCHEMA",
    "LONGITUDINAL_LIMITS",
    "LONGITUDINAL_GENERATOR_NAME",
    "QUOTES_FILE",
    "LongitudinalExport",
    "export_longitudinal_study",
    "load_longitudinal_export",
    "validate_longitudinal_document",
]
