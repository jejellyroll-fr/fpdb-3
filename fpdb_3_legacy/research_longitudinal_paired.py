"""The consented paired analysis of two windows of one identity (#1062, 3b).

#1062 asks for a *paired* pre/post analysis: two fixed windows of the same
player compared as dependent samples, under #1061's contract. The pairing is
the sensitive act -- it asserts that two windows belong to one person, and
#1061 redacts identity by default -- so it is **opt-in**: every entry point
refuses without an explicit :class:`PairedConsent`, every export records
the consent it ran under, and the union of player ids across both series is
verified to be a single identity before any comparison is constructed (each
window alone holding one player is not enough -- the two could hold
different players).

What the analysis adds over :func:`research_longitudinal.compare_windows`:

* the **consent gate** and its record;
* a **delta interval** -- a deterministic percentile bootstrap that resamples
  the sessions within each window (the documented unit) and differences the
  two rates. Pairing by identity means player-level effects cancel in the
  difference and are not part of the interval; cross-window session
  dependence is not modeled, and the limits say so rather than hiding it;
* a **versioned export** of the comparison as a new kind in the #1061 schema
  family (``paired_window_comparison``), reusing the third tranche's export
  machinery: #1061's ``ExportConfig`` permissions, ``_redact_criteria``,
  ``_exported_report`` (hand ids and exact hand timestamps stripped, small
  windows withheld), the shared ``content_hash`` -- so #1061's own
  ``verify_manifest`` verifies it unchanged -- and the same reading gate.

The delta itself is withheld in the export when either window is a small
cell: a delta over withheld results would re-derive them.

Out of scope (#1062 follow-ups): any UI.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NoReturn

from fpdb_3_legacy import __version__ as FPDB_VERSION

from .analytics_query import bound_value
from .longitudinal_curves import PairedCurves, session_samples
from .longitudinal_drawdown import drawdown_trace
from .longitudinal_stakes import stake_mix
from .research_export import MANIFEST_FILE, ExportConfig, _redact_criteria
from .research_export_manifest import EXPORT_SCHEMA_ID, EXPORT_SCHEMA_VERSION, content_hash
from .research_longitudinal import (
    BOOTSTRAP_LEVEL,
    BOOTSTRAP_REPLICATES,
    BOOTSTRAP_SEED,
    CLUSTER_UNIT,
    STATUS_BOOTSTRAP,
    STATUS_UNSUPPORTED,
    HandRow,
    Uncertainty,
    Window,
    WindowReport,
    _check_comparison_windows,
    _report_from_rows,
    _stake_composition,
    _window_query,
    read_series,
)
from .research_longitudinal_export import _exported_report
from .session_analytics import SessionMetrics, build_sessions

#: The document kind, inside the #1061 schema family.
KIND_PAIRED_COMPARISON: Final = "paired_window_comparison"

#: The files :meth:`PairedExport.write` produces.
PAIRED_FILE: Final = "paired.json"

#: The generator name stamped into the document and the manifest.
PAIRED_GENERATOR_NAME: Final = "fpdb-3 research_longitudinal_paired"

#: The consent statement recorded when the caller grants consent without
#: writing one of their own.
DEFAULT_CONSENT_STATEMENT: Final = (
    "the caller consents to linking these two windows to one identity for this paired analysis"
)

#: The inference limits every paired export states.
PAIRED_LIMITS: Final[tuple[str, ...]] = (
    "Descriptive only: a paired bb/100 difference is not evidence of improvement, decline, skill, "
    "coaching or a recommendation to move up.",
    "The pairing links two windows to one identity under recorded consent; identity values themselves "
    "are redacted and never written.",
    "Aggregate window figures only: no hand ids, screen names, account identifiers or per-hand "
    "histories; observed timestamps are coarsened to dates.",
    "The delta interval resamples sessions within each window, the named unit; pairing cancels "
    "identity-level effects in the difference, and cross-window session dependence is not modeled.",
    "All-in adjusted EV covers priced hands only; rewards/rakeback are not recorded and are never derived from profit.",
    "A withheld section or a suppressed cell is withheld by rule, not a zero; a window below the "
    "small-cell threshold withholds its results and the delta.",
    "Offline research only: this export performs no network access, includes no tracking, and is not "
    "an automatic upload.",
)

#: The sections every paired document carries.
_REQUIRED_SECTIONS: Final[tuple[str, ...]] = (
    "generator",
    "consent",
    "population",
    "sample",
    "reports",
    "comparison",
    "suppression",
    "redactions",
    "notes",
    "limits",
    "disclosure_review",
)


# ---------------------------------------------------------------------------
# Consent and the comparison.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PairedConsent:
    """Explicit consent to link two windows to one identity.

    The linkage is the sensitive act: #1061 redacts identity by default, and
    a paired analysis asserts that two windows belong to the same person. It
    is therefore opt-in -- every entry point refuses without it -- and the
    grant is recorded in every export, with the caller's statement when they
    wrote one.
    """

    granted: bool = False
    statement: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "granted": self.granted,
            "statement": self.statement or DEFAULT_CONSENT_STATEMENT,
        }


@dataclass(frozen=True)
class PairedComparison:  # pylint: disable=too-many-instance-attributes  # one recorded field per compared dimension, read together
    """Two windows of one identity, compared under recorded consent.

    Local object: the reports carry their source hand ids, as every local
    report does. The export strips them -- see :func:`export_paired`.
    """

    before: WindowReport
    after: WindowReport
    delta_bb_per_100: float | None
    delta_hands: int
    delta_sessions: int
    composition_changed: bool
    interval: Uncertainty
    consent: PairedConsent
    notes: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "before": self.before.as_dict(),
            "after": self.after.as_dict(),
            "delta_bb_per_100": self.delta_bb_per_100,
            "delta_hands": self.delta_hands,
            "delta_sessions": self.delta_sessions,
            "composition_changed": self.composition_changed,
            "interval": self.interval.as_dict(),
            "consent": self.consent.as_dict(),
            "notes": list(self.notes),
        }


def _rate(sessions: Sequence[SessionMetrics]) -> float | None:
    """One resample's bb/100, with #1061's own arithmetic."""
    profit_bb = sum(session.profit_bb or 0.0 for session in sessions)
    bb_hands = sum(session.bb_hands for session in sessions)
    return profit_bb / bb_hands * 100 if bb_hands else None


def _paired_interval(
    before_rows: Sequence[Any],
    after_rows: Sequence[Any],
    replicates: int = BOOTSTRAP_REPLICATES,
) -> Uncertainty:
    """The percentile bootstrap of the bb/100 delta over sessions, deterministically.

    Each replicate resamples the sessions within each window -- the documented
    unit, as in the window reports -- and differences the two rates. Pairing
    by identity means player-level effects cancel in the difference and are
    not part of the interval; cross-window session dependence is not modeled,
    and the limits say so. Either side with fewer than two usable sessions
    cannot establish the unit, and the answer says ``unsupported`` with the
    reason rather than quoting an interval that would make a rumour measured.
    """
    before_usable = [
        session
        for session in build_sessions([row.session_row() for row in before_rows])
        if session.profit_bb is not None and session.bb_hands > 0
    ]
    after_usable = [
        session
        for session in build_sessions([row.session_row() for row in after_rows])
        if session.profit_bb is not None and session.bb_hands > 0
    ]
    if len(before_usable) < 2 or len(after_usable) < 2:
        return Uncertainty(
            status=STATUS_UNSUPPORTED,
            unit=CLUSTER_UNIT,
            reason=(
                f"fewer than two sessions with a usable big blind on one side "
                f"(before {len(before_usable)}, after {len(after_usable)}): "
                "the session unit cannot be established for the delta"
            ),
        )
    rng = random.Random(BOOTSTRAP_SEED)  # nosec B311  # seeded statistical resampling for reproducibility, not a security use
    estimates: list[float] = []
    for _ in range(replicates):
        before_sample = [before_usable[rng.randrange(len(before_usable))] for _ in range(len(before_usable))]
        after_sample = [after_usable[rng.randrange(len(after_usable))] for _ in range(len(after_usable))]
        before_rate = _rate(before_sample)
        after_rate = _rate(after_sample)
        if before_rate is not None and after_rate is not None:
            estimates.append(after_rate - before_rate)
    if not estimates:
        return Uncertainty(
            status=STATUS_UNSUPPORTED,
            unit=CLUSTER_UNIT,
            reason="no replicate produced a usable big-blind denominator on both sides",
        )
    estimates.sort()
    alpha = (1.0 - BOOTSTRAP_LEVEL) / 2.0
    low = estimates[int(alpha * len(estimates))]
    high = estimates[min(int((1.0 - alpha) * len(estimates)), len(estimates) - 1)]
    return Uncertainty(
        status=STATUS_BOOTSTRAP,
        unit=CLUSTER_UNIT,
        low=round(low, 4),
        high=round(high, 4),
        level=BOOTSTRAP_LEVEL,
        replicates=replicates,
    )


def compare_paired(
    db: Any,
    filters: Mapping[str, Any],
    before: Window,
    after: Window,
    *,
    consent: PairedConsent,
) -> PairedComparison:
    """The consented paired comparison of two windows of one identity.

    Refused without explicit consent: the pairing asserts the two windows
    belong to the same person, and #1061 redacts identity by default. The
    windows must be ordered, disjoint and bounded -- the same checks
    :func:`compare_windows` enforces, shared through
    ``_check_comparison_windows`` -- and the series stays per player, so the
    pairing is by construction one identity. That per-window check is not
    enough on its own: each window may individually hold one player while
    the two hold *different* players, so the union of player ids across both
    series is verified before the comparison is constructed. An empty side
    carries no identity evidence and does not breach the pairing; a side
    with hands must be the same player on both sides. Local and unsuppressed,
    like every local report; suppression is the export's job.
    """
    return _paired_study(db, filters, before, after, consent=consent)[0]


def _paired_study(
    db: Any, filters: Mapping[str, Any], before: Window, after: Window, *, consent: PairedConsent,
) -> tuple[PairedComparison, list[HandRow], list[HandRow]]:
    if not consent.granted:
        raise ValueError(
            "a paired analysis links two windows to one identity; "
            "pass explicit PairedConsent(granted=True) with the caller's statement"
        )
    before_rows = read_series(db, filters, before)
    after_rows = read_series(db, filters, after)
    players = {row.player_id for row in before_rows} | {row.player_id for row in after_rows}
    if len(players) > 1:
        raise ValueError(
            f"a paired analysis links two windows to one identity, but these windows span "
            f"{len(players)} different players: narrow the filters so both windows contain "
            "the same single player"
        )
    before_report = _report_from_rows(before_rows, before)
    after_report = _report_from_rows(after_rows, after)
    _check_comparison_windows(before, after, before_report, after_report)
    delta_bb: float | None = None
    if before_report.bb_per_100 is not None and after_report.bb_per_100 is not None:
        delta_bb = round(after_report.bb_per_100 - before_report.bb_per_100, 4)
    composition = stake_mix(before_rows, after_rows)
    composition_changed = (
        before_report.games != after_report.games
        or _stake_composition(before_report) != _stake_composition(after_report)
        or before_report.formats != after_report.formats
        or any((item.before.share if item.before else 0) != (item.after.share if item.after else 0)
               for item in composition)
    )
    notes: list[str] = [
        "Paired analysis: both windows verified to contain the same single player, linked under "
        "recorded consent; identity-level effects cancel in the difference.",
        "Descriptive comparison only: a paired bb/100 difference between fixed windows is not evidence "
        "of improvement, decline or a coaching effect.",
    ]
    if before_report.hands != after_report.hands:
        notes.append(
            f"Unequal volume: {before_report.hands} hands before vs {after_report.hands} after; "
            "rate differences over unequal volumes are not strength differences."
        )
    if composition_changed:
        notes.append(
            "Game or stake composition changed between the windows; part of any bb/100 difference is "
            "composition, not performance."
        )
    if before_report.sessions != after_report.sessions:
        notes.append(
            f"Session count changed ({before_report.sessions} vs {after_report.sessions}); the uncertainty "
            "unit differs between the two sides."
        )
    comparison = PairedComparison(
        before=before_report,
        after=after_report,
        delta_bb_per_100=delta_bb,
        delta_hands=after_report.hands - before_report.hands,
        delta_sessions=after_report.sessions - before_report.sessions,
        composition_changed=composition_changed,
        interval=_paired_interval(before_rows, after_rows),
        consent=consent,
        notes=tuple(notes),
    )
    return comparison, before_rows, after_rows


def compare_paired_with_series(
    db: Any, filters: Mapping[str, Any], before: Window, after: Window, *, consent: PairedConsent,
) -> tuple[PairedComparison, PairedCurves]:
    """Return the comparison and session samples from the same authorized reads."""
    comparison, before_rows, after_rows = _paired_study(db, filters, before, after, consent=consent)
    curves = PairedCurves(
        session_samples("A", before_rows), session_samples("B", after_rows),
        drawdown_trace(before_rows), drawdown_trace(after_rows),
        stake_mix(before_rows, after_rows),
    )
    return comparison, curves


# ---------------------------------------------------------------------------
# The versioned export of the comparison.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PairedExport:
    """One paired export: the document and its manifest."""

    document: dict[str, Any]
    manifest: dict[str, Any]

    @property
    def hash(self) -> str:
        """The content hash the manifest stamps."""
        return str(self.manifest["content_hash"])

    def write(self, directory: str | Path) -> dict[str, Path]:
        """Write the two files to a local directory, and nothing else.

        No network, no upload, no telemetry: the directory the caller chose is
        the only place these bytes go. A paired export writes no quote file,
        so it never touches one either.
        """
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        paths = {
            "document": target / PAIRED_FILE,
            "manifest": target / MANIFEST_FILE,
        }
        paths["document"].write_text(
            json.dumps(self.document, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n",
            encoding="utf-8",
        )
        paths["manifest"].write_text(
            json.dumps(self.manifest, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n",
            encoding="utf-8",
        )
        return paths


def _window_dict(window: Window, cutoff: Mapping[str, Any] | None) -> dict[str, Any]:
    """One window as export data: the caller's bounds keep their precision."""
    return {
        "description": window.describe(),
        "start": bound_value(window.start) if window.start is not None else None,
        "end": bound_value(window.end) if window.end is not None else None,
        "hand_count": window.hand_count,
        "cutoff": cutoff,
    }


def _cutoff_dict(query: Any) -> dict[str, Any] | None:
    if query.cutoff is None:
        return None
    return {
        "start_time": bound_value(query.cutoff.start_time),
        "provenance": query.cutoff.provenance,
    }


def _describe_paired(
    criteria: Mapping[str, Any],
    before: Window,
    after: Window,
) -> str:
    """A readable rendering of the question, built from the *redacted* criteria."""
    lines = [
        f"kind: {KIND_PAIRED_COMPARISON}",
        f"before: {before.describe()}",
        f"after: {after.describe()}",
    ]
    if criteria:
        rendered = ", ".join(f"{name}={value!r}" for name, value in sorted(criteria.items()))
        lines.append(f"filters: {rendered}")
    return "\n".join(lines)


def export_paired(
    db: Any,
    filters: Mapping[str, Any],
    before: Window,
    after: Window,
    *,
    consent: PairedConsent,
    config: ExportConfig | None = None,
    study_id: str = "",
) -> PairedExport:
    """The versioned, permission-filtered, deterministic export of a paired comparison.

    Inherits the consent gate and the window checks from :func:`compare_paired`.
    Each window's report goes through the third tranche's ``_exported_report``
    -- hand ids and exact hand timestamps stripped, permissions applied, small
    windows withheld -- under a per-side prefix so the two sides never
    confuse. The delta and its interval are withheld when either window is a
    small cell: a delta over withheld results would re-derive them. The
    manifest carries #1061's ``content_hash`` over the canonical document, so
    #1061's own ``verify_manifest`` verifies it unchanged. Local only,
    deterministic: the same rows, windows and config always produce the same
    bytes.
    """
    comparison = compare_paired(db, filters, before, after, consent=consent)
    config = config or ExportConfig()
    before_query = _window_query(filters, before)
    after_query = _window_query(filters, after)
    redactions: list[dict[str, str]] = []
    criteria = _redact_criteria(filters, "filters", config, redactions)
    withheld: list[str] = []
    before_dict, before_cells, before_small = _exported_report(
        comparison.before, config, redactions, withheld, prefix="reports.before"
    )
    after_dict, after_cells, after_small = _exported_report(
        comparison.after, config, redactions, withheld, prefix="reports.after"
    )
    suppressed_cells = before_cells + after_cells
    small = before_small or after_small
    interval_dict: dict[str, Any] | None = comparison.interval.as_dict()
    delta = comparison.delta_bb_per_100
    if small:
        redactions.append(
            {
                "field": "comparison.delta",
                "reason": "one window holds fewer hands than the small-cell threshold; "
                "the delta and its interval are withheld",
            }
        )
        withheld.append("comparison")
        delta = None
        interval_dict = None
    elif not config.include_intervals and interval_dict is not None:
        redactions.append(
            {
                "field": "comparison.interval",
                "reason": "interval bounds travel only when permitted (include_intervals)",
            }
        )
        interval_dict["low"] = None
        interval_dict["high"] = None
    notes = list(comparison.notes)
    notes.append("Source hand ids and the exact timestamps of individual hands are never written to this export.")
    notes.append(f"Paired under recorded consent: {comparison.consent.as_dict()['statement']}")
    if withheld:
        notes.append(f"Withheld sections: {', '.join(withheld)}; see the suppression counts and redactions.")
    document: dict[str, Any] = {
        "schema": EXPORT_SCHEMA_ID,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "kind": KIND_PAIRED_COMPARISON,
        "study_id": study_id or None,
        "generator": {"name": PAIRED_GENERATOR_NAME, "version": FPDB_VERSION},
        "consent": comparison.consent.as_dict(),
        "population": {
            "criteria": criteria,
            "windows": {
                "before": _window_dict(before, _cutoff_dict(before_query)),
                "after": _window_dict(after, _cutoff_dict(after_query)),
            },
        },
        "sample": {
            "before": {
                "hands": before_dict["hands"],
                "sessions": before_dict["sessions"],
                "distinct_days": before_dict["distinct_days"],
                "players": before_dict["players"],
            },
            "after": {
                "hands": after_dict["hands"],
                "sessions": after_dict["sessions"],
                "distinct_days": after_dict["distinct_days"],
                "players": after_dict["players"],
            },
        },
        "reports": {"before": before_dict, "after": after_dict},
        "comparison": {
            "delta_bb_per_100": delta,
            "delta_hands": comparison.delta_hands,
            "delta_sessions": comparison.delta_sessions,
            "composition_changed": comparison.composition_changed,
            "interval": interval_dict,
        },
        "suppression": {
            "small_cell_threshold": config.small_cell_threshold,
            "suppressed_cells": suppressed_cells,
            "withheld_sections": withheld,
        },
        "redactions": redactions,
        "notes": notes,
        "limits": list(PAIRED_LIMITS),
    }
    document["disclosure_review"] = {
        "small_cell_threshold": config.small_cell_threshold,
        "suppressed_cells": suppressed_cells,
        "redactions": len(redactions),
        "room_disclosed": config.include_room,
        "stakes_disclosed": config.include_stakes,
        "rake_included": config.include_rake,
        "pairing_consented": comparison.consent.granted,
        "reviewed": False,
        "note": (
            "A human should review this manifest before the export leaves the local machine: "
            "suppression and redaction are defaults, not a guarantee against every re-identification, "
            "and the pairing linkage travels only under the recorded consent."
        ),
    }
    manifest: dict[str, Any] = {
        "schema": EXPORT_SCHEMA_ID,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "kind": "export_manifest",
        "generator": {"name": PAIRED_GENERATOR_NAME, "version": FPDB_VERSION},
        "content_hash": content_hash(document),
        "hash_algorithm": "sha256",
        "canonicalization": "json sort_keys, compact separators, ensure_ascii",
        "query_description": _describe_paired(criteria, before, after),
        "counts": {
            "reports": 2,
            "suppressed_cells": suppressed_cells,
            "redactions": len(redactions),
        },
        "config": config.as_dict(),
        "files": {"document": PAIRED_FILE},
        "disclosure_review": document["disclosure_review"],
    }
    return PairedExport(document=document, manifest=manifest)


# ---------------------------------------------------------------------------
# Reading an export back: the version gate and the structural self-check.
# ---------------------------------------------------------------------------


#: The JSON Schema of the paired document, as data, for the independent
#: validator in the tests (which shares no code with this writer).
PAIRED_JSON_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": [
        "schema",
        "schema_version",
        "kind",
        "generator",
        "consent",
        "population",
        "sample",
        "reports",
        "comparison",
        "suppression",
        "redactions",
        "notes",
        "limits",
        "disclosure_review",
    ],
    "properties": {
        "schema": {"type": "string", "enum": [EXPORT_SCHEMA_ID]},
        "schema_version": {"type": "integer", "minimum": 1},
        "kind": {"type": "string", "enum": [KIND_PAIRED_COMPARISON]},
        "study_id": {"type": ["string", "null"]},
        "generator": {
            "type": "object",
            "required": ["name", "version"],
            "properties": {"name": {"type": "string"}, "version": {"type": "string"}},
        },
        "consent": {
            "type": "object",
            "required": ["granted", "statement"],
            "properties": {
                "granted": {"type": "boolean"},
                "statement": {"type": "string"},
            },
        },
        "population": {
            "type": "object",
            "required": ["criteria", "windows"],
            "properties": {
                "criteria": {"type": "object"},
                "windows": {
                    "type": "object",
                    "required": ["before", "after"],
                    "properties": {
                        "before": {"type": "object"},
                        "after": {"type": "object"},
                    },
                },
            },
        },
        "sample": {
            "type": "object",
            "required": ["before", "after"],
            "properties": {
                "before": {
                    "type": "object",
                    "required": ["hands", "sessions", "distinct_days", "players"],
                    "properties": {
                        "hands": {"type": "integer", "minimum": 0},
                        "sessions": {"type": "integer", "minimum": 0},
                        "distinct_days": {"type": "integer", "minimum": 0},
                        "players": {"type": "integer", "minimum": 0},
                    },
                },
                "after": {
                    "type": "object",
                    "required": ["hands", "sessions", "distinct_days", "players"],
                    "properties": {
                        "hands": {"type": "integer", "minimum": 0},
                        "sessions": {"type": "integer", "minimum": 0},
                        "distinct_days": {"type": "integer", "minimum": 0},
                        "players": {"type": "integer", "minimum": 0},
                    },
                },
            },
        },
        "reports": {
            "type": "object",
            "required": ["before", "after"],
            "properties": {
                "before": {"type": "object"},
                "after": {"type": "object"},
            },
        },
        "comparison": {"type": "object"},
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
    if document.get("kind") != KIND_PAIRED_COMPARISON:
        fail(f"unknown export kind {document.get('kind')!r}; expected {KIND_PAIRED_COMPARISON!r}")


def _check_sample_units(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """Both sides' sample units are non-negative integers."""
    sample = document["sample"]
    if not isinstance(sample, Mapping):
        fail("sample must be an object")
    for side in ("before", "after"):
        side_sample = sample.get(side)
        if not isinstance(side_sample, Mapping):
            fail(f"sample.{side} must be an object")
        for key in ("hands", "sessions", "distinct_days", "players"):
            value = side_sample.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                fail(f"sample.{side}.{key} must be a non-negative integer")


def validate_paired_document(document: Any, *, source: str = "") -> None:
    """The structural self-check of a paired document.

    Refuses a document this module did not write or cannot read: the wrong
    schema id, a version newer than this module understands, the wrong kind, a
    missing section. The independent validator in the tests checks the same
    document against :data:`PAIRED_JSON_SCHEMA` with separate code, so the
    schema and the writer cannot drift without a test noticing.
    """

    def fail(message: str) -> NoReturn:
        raise ValueError(f"{message} [{source}]" if source else message)

    if not isinstance(document, Mapping):
        fail(f"an export must be an object, got {type(document).__name__}")
    _check_version_gate(document, fail)
    for key in _REQUIRED_SECTIONS:
        if key not in document:
            fail(f"the export is missing {key!r}")
    consent = document["consent"]
    if not isinstance(consent, Mapping) or consent.get("granted") is not True:
        fail("a paired document must record a granted consent")
    _check_sample_units(document, fail)


def load_paired_export(path: str | Path) -> dict[str, Any]:
    """Read a paired document back, refusing anything newer, unknown or unconsented."""
    source = Path(path)
    document: dict[str, Any] = json.loads(source.read_text(encoding="utf-8"))
    validate_paired_document(document, source=str(source))
    return document


__all__ = [
    "DEFAULT_CONSENT_STATEMENT",
    "KIND_PAIRED_COMPARISON",
    "PAIRED_FILE",
    "PAIRED_JSON_SCHEMA",
    "PAIRED_LIMITS",
    "PAIRED_GENERATOR_NAME",
    "PairedComparison",
    "PairedConsent",
    "PairedExport",
    "compare_paired",
    "export_paired",
    "load_paired_export",
    "validate_paired_document",
]
