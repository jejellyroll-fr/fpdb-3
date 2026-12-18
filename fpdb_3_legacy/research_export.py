"""Opt-in, privacy-preserving, versioned export of population observations (#1061).

The Research/Study Explorer answers population questions over the analytics
rows (#297): how often a spot folds, what the sample behind the rate is, which
games and stakes it spans. This module writes those answers *out* -- as data a
researcher can re-analyse offline -- without writing out the people behind
them.

The contract, and what this module refuses to be:

* **Aggregate only.** An export holds counts, rates, intervals and the
  population criteria that produced them. Never hand ids, never screen names,
  never account identifiers, never row-level histories. Identity-bearing
  filters (``player``, ``identity``, ``hand_id`` ...) are redacted from the
  exported criteria rather than copied, and identity-bearing groupings are
  refused outright: a breakdown keyed by player name is a row-level export
  with extra steps.
* **Small-cell suppression by default.** A cell -- one outcome tally or one
  breakdown row -- below the configured opportunity threshold is withheld
  entirely and counted in the manifest, because a cell of three decisions can
  name a person even when no name is written down. A suppressed cell is not a
  zero, and the manifest says so.
* **Observed vs model-derived, labeled.** Observed action frequencies are
  counts over the population; EV figures come from the equity model and are
  labeled ``model_derived``. The two are never mixed into one number, and no
  per-combo probability is derived from these aggregates -- a unique range
  reconstruction from aggregate observations is explicitly not supported.
* **Deterministic and verifiable.** The document carries no wall-clock
  timestamp; the same database, query and config produce byte-identical
  output. The manifest holds the SHA-256 of the canonical document, so a
  consumer can verify an export it was handed without trusting the tool that
  made it.
* **Local-only.** Nothing here opens a socket. The export is written to a
  directory the caller chooses, for offline research, and includes no
  tracking of any kind.

Every number comes from the existing contracts -- :mod:`analytics_query` for
the filters, denominators and drill-down, :mod:`research_evidence` for the
sample, missingness and intervals, :mod:`research_browser` for the population
scope -- so an export cannot disagree with the dashboard it was exported
from. Cohorts compose through :meth:`analytics_cohorts.Cohort.apply` before
the query is handed here.

Out of scope for this version (#1062 and later): paired/dependent-sample
export with authorized linkage, and any automatic upload.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, NoReturn

from fpdb_3_legacy import __version__ as FPDB_VERSION

from . import research_browser as rb
from .analytics_query import (
    DIMENSIONS,
    FILTERS,
    IMPLIED_NUMERATORS,
    METRICS,
    Query,
    bound_value,
    run_query,
)
from .research_evidence import DEFAULT_RESPONSES, RESPONSE_METRICS, evidence_for_query
from .research_uncertainty import DEFAULT_ICC

#: The schema identifier and version this module writes and reads. A document
#: written for a newer version is refused rather than half-read.
EXPORT_SCHEMA_ID: Final = "fpdb-3.research-export"
EXPORT_SCHEMA_VERSION: Final = 1

#: The provenance string the manifest stamps on every export.
GENERATOR_NAME: Final = "fpdb-3 research_export"

#: The marker a redacted value is replaced with. The fact that a filter was
#: applied survives; its value does not.
REDACTED: Final = "[redacted]"

#: Filters whose value names a person, an account or a single hand. They are
#: redacted from the exported criteria by default: a population defined by
#: "the regulars Alice and Bob" must not write their names into a file meant
#: for sharing.
IDENTITY_FILTERS: Final[frozenset[str]] = frozenset(
    {"player", "players", "identity", "hand_id", "hand_id_from", "hand_id_to", "session", "tournament_id"},
)

#: Groupings whose rows would be keyed by an identity. Refused, not redacted:
#: there is no aggregate left once the key itself is a person.
IDENTITY_DIMENSIONS: Final[frozenset[str]] = frozenset({"player", "session"})

#: Room names are not account identifiers, but they are not needed to read a
#: rate either: they are exported only when the caller explicitly permits it.
ROOM_FILTERS: Final[frozenset[str]] = frozenset({"site"})
ROOM_DIMENSIONS: Final[frozenset[str]] = frozenset({"site"})

#: The observation kinds, and what each one claims.
KIND_OBSERVED_COUNT: Final = "observed_count"
KIND_OBSERVED_FREQUENCY: Final = "observed_frequency"
KIND_OBSERVED_VALUE: Final = "observed_value"
KIND_MODEL_DERIVED: Final = "model_derived"

#: Metrics whose number comes from the equity model rather than from what
#: was observed: all-in EV and its per-opportunity form. They are exported
#: labeled ``model_derived`` so a consumer never reads them as frequencies.
MODEL_DERIVED_METRICS: Final[frozenset[str]] = frozenset({"all_in_ev", "ev_per_opportunity"})

#: Count metrics: the sample units themselves.
COUNT_METRICS: Final[frozenset[str]] = frozenset(
    {"opportunities", "hands", "players", "sessions", "action_count", "window_start", "window_end"},
)

#: The default small-cell threshold: a cell with fewer opportunities than
#: this is withheld. Five is the conventional minimum for a rate to be read
#: as a rate rather than as one person's afternoon.
DEFAULT_SMALL_CELL_THRESHOLD: Final = 5

#: The inference limits every export states, so a consumer who reads only the
#: data file still reads them.
EXPORT_LIMITS: Final[tuple[str, ...]] = (
    "Aggregate counts only: no hand ids, screen names, account identifiers or row-level histories are included.",
    "Observed action frequencies are counts over this population; model-derived values (all-in EV) are labeled "
    "model_derived and are never mixed into an observed frequency.",
    "No per-combo probabilities are derived from these aggregates, and no unique range reconstruction from "
    "aggregate observations is supported.",
    "The population is conditioned on the betting that created it; decisions whose cards were never shown remain "
    "unknown, not a category of their own.",
    "A suppressed cell is withheld by the small-cell rule, not a zero: read the suppression counts in the manifest.",
    "Offline research only: this export performs no network access, includes no tracking, and is not an "
    "automatic upload.",
)

#: The files :meth:`ResearchExport.write` produces.
OBSERVATIONS_FILE: Final = "observations.json"
MANIFEST_FILE: Final = "manifest.json"
CSV_FILE: Final = "observations.csv"


def observation_kind(metric: str) -> str:
    """What an exported number claims to be, by metric name.

    The distinction the issue asks for, in one function: a frequency is
    counted from observed actions, a money average is an observed value, an
    all-in EV is model-derived, and a sample size is a count. An unknown
    metric is refused rather than guessed.
    """
    if metric in MODEL_DERIVED_METRICS:
        return KIND_MODEL_DERIVED
    if metric in COUNT_METRICS:
        return KIND_OBSERVED_COUNT
    if metric in IMPLIED_NUMERATORS:
        return KIND_OBSERVED_FREQUENCY
    spec = METRICS.get(metric)
    if spec is None:
        raise ValueError(f"Unknown metric {metric!r}; known metrics: {sorted(set(METRICS) | set(IMPLIED_NUMERATORS))}")
    if spec.frequency:
        return KIND_OBSERVED_FREQUENCY
    return KIND_OBSERVED_VALUE


@dataclass(frozen=True)
class ExportConfig:
    """What an export may disclose, and how small a cell may be.

    Every disclosure is opt-in and every suppression is on by default: the
    safe configuration is the default configuration.
    """

    #: Cells with fewer opportunities than this are withheld; 0 disables
    #: suppression (a caller accepting the disclosure risk explicitly).
    small_cell_threshold: int = DEFAULT_SMALL_CELL_THRESHOLD
    #: Cluster-adjusted intervals travel with the rates they qualify.
    include_intervals: bool = True
    #: Room (site) names stay out of the export unless explicitly permitted.
    include_room: bool = False
    #: The big-blind levels the population spans, in cents: aggregate game
    #: metadata, not an identifier.
    include_stakes: bool = True
    #: The rake attributed to the population's hand-player pairs: an observed
    #: money aggregate, off unless permitted.
    include_rake: bool = False
    #: The outcomes tallied over the population.
    responses: tuple[str, ...] = DEFAULT_RESPONSES
    #: The intra-cluster correlation the intervals assume.
    icc: float = DEFAULT_ICC

    def __post_init__(self) -> None:
        if not isinstance(self.small_cell_threshold, int) or isinstance(self.small_cell_threshold, bool):
            raise ValueError("small_cell_threshold must be an integer")
        if self.small_cell_threshold < 0:
            raise ValueError("small_cell_threshold must not be negative")
        unknown = sorted(set(self.responses) - set(RESPONSE_METRICS))
        if unknown:
            raise ValueError(f"Unknown responses {unknown}; known: {sorted(RESPONSE_METRICS)}")
        if not 0.0 <= self.icc < 1.0:
            raise ValueError(f"an intra-cluster correlation is in [0, 1), not {self.icc!r}")

    def as_dict(self) -> dict[str, Any]:
        """The config as data, echoed in the manifest so a run is reproducible."""
        return {
            "small_cell_threshold": self.small_cell_threshold,
            "include_intervals": self.include_intervals,
            "include_room": self.include_room,
            "include_stakes": self.include_stakes,
            "include_rake": self.include_rake,
            "responses": list(self.responses),
            "icc": self.icc,
        }


def _number(value: Any) -> Any:
    """A database number as a JSON number.

    psycopg hands back ``Decimal`` for NUMERIC columns where SQLite hands back
    a float; left alone, the same export would render ``60`` on one backend and
    ``"60"`` on the other. The export writes numbers, so the type is normalized
    here, once, for every value that reaches the document.
    """
    if isinstance(value, Decimal):
        return float(value)
    return value


def _jsonable(value: Any) -> Any:
    """A filter value as deterministic JSON data.

    Filter values are caller-composed Python (datetimes from a cohort window,
    tuples, sets); the export writes data, so everything becomes plain JSON
    with a stable rendering -- a set is sorted, a datetime becomes the stored
    UTC form, so two runs over the same query produce the same bytes.
    """
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return bound_value(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (set, frozenset)):
        return [_jsonable(item) for item in sorted(value, key=str)]
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return str(value)


def _redact_criteria(
    filters: Mapping[str, Any],
    prefix: str,
    config: ExportConfig,
    redactions: list[dict[str, str]],
) -> dict[str, Any]:
    """The exported criteria: every filter kept, every identity value withheld.

    The shape of the question survives -- which filters were applied, in what
    combination -- because a reproducible export has to say what population it
    describes. The values that name people do not.
    """
    out: dict[str, Any] = {}
    for name, value in sorted(filters.items(), key=lambda pair: pair[0]):
        if name not in FILTERS:
            raise ValueError(f"Unknown filter {name!r}; known filters: {sorted(FILTERS)}")
        if name in IDENTITY_FILTERS:
            redactions.append(
                {
                    "field": f"{prefix}.{name}",
                    "reason": "screen names, account identifiers and hand ids are never exported",
                },
            )
            out[name] = REDACTED
            continue
        if name in ROOM_FILTERS and not config.include_room:
            redactions.append(
                {
                    "field": f"{prefix}.{name}",
                    "reason": "room names are exported only when explicitly permitted (include_room)",
                },
            )
            out[name] = REDACTED
            continue
        out[name] = _jsonable(value)
    return out


def _check_grouping(query: Query, config: ExportConfig) -> None:
    """Refuse a grouping that would key rows by an identity or a room."""
    for dimension in query.group_by:
        if dimension not in DIMENSIONS:
            raise ValueError(f"Unknown group_by dimension {dimension!r}; known: {sorted(DIMENSIONS)}")
        if dimension in IDENTITY_DIMENSIONS:
            raise ValueError(
                f"An export cannot be grouped by {dimension!r}: its rows would be keyed by an identity. "
                "Aggregate over a category instead.",
            )
        if dimension in ROOM_DIMENSIONS and not config.include_room:
            raise ValueError(
                f"An export cannot be grouped by {dimension!r} unless include_room is permitted: "
                "its rows would name rooms.",
            )
    if query.limit is not None or query.offset:
        raise ValueError("An export is a whole population, not a page: limit/offset are refused")


#: The filter and dimension names each semantic family of the manifest reads.
_SEMANTIC_FAMILIES: Final[dict[str, tuple[str, ...]]] = {
    "actor": (
        "position",
        "opponent_position",
        "relative_position",
        "in_position",
        "role",
        "multiway",
        "players_in_hand",
        "hero",
        "is_aggressor",
        "is_preflop_aggressor",
        "is_previous_aggressor",
    ),
    "line": ("action_line", "first_action_on_street", "action_taken", "action_faced", "response", "raises_before"),
    "board": (
        "board_rank",
        "board_suit",
        "board_pairing",
        "board_connectivity",
        "board_present",
        "board_texture",
        "board_texture_all",
        "board_runout",
        "board_street",
    ),
    "pot": ("pot_type", "pot_before", "to_call", "pot_odds_bp", "spr", "spr_bucket"),
    "stack": ("effective_stack", "effective_stack_bb", "effective_stack_bucket", "stack_bucket", "spr", "spr_bucket"),
    "sizing": (
        "sizing_bp",
        "facing_sizing_bp",
        "sizing_bucket",
        "facing_sizing_bucket",
        "bet_sizing_pct",
        "facing_sizing_pct",
    ),
}


def _semantics(filters: Mapping[str, Any], numerator: Mapping[str, Any], group_by: Sequence[str]) -> dict[str, Any]:
    """The poker semantics of the question, named for a reader of the manifest.

    Which families of the event model the population criteria and the grouping
    actually touch -- actor, ordered line, board/texture, pot, stack, sizing --
    so a consumer can see what the numbers condition on without reading SQL.
    """
    names = set(filters) | set(numerator) | set(group_by)
    semantics: dict[str, Any] = {"group_by": list(group_by)}
    for family, vocabulary in _SEMANTIC_FAMILIES.items():
        present = sorted(name for name in names if name in vocabulary)
        if present:
            semantics[family] = present
    if "action_line" in names:
        semantics["action_lines"] = _jsonable({**filters, **numerator}.get("action_line"))
    return semantics


def _suppressed(opportunities: int, threshold: int) -> bool:
    """Whether a cell is withheld: small and non-zero.

    Zero is reported as zero -- an absent outcome is a fact about the
    population, not a disclosure -- while a cell of one to four decisions is
    exactly the shape that names a person.
    """
    return 0 < opportunities < threshold


def _interval_dict(interval: Any) -> dict[str, Any] | None:
    """An interval as data, rounded so two runs render the same bytes."""
    if interval is None:
        return None
    return {
        "low": round(interval.low, 6),
        "high": round(interval.high, 6),
        "level": interval.level,
        "method": interval.method,
    }


def _observation(
    metric: str,
    kind: str,
    opportunities: int,
    actions: int,
    *,
    response: str = "",
    value: float | None = None,
    unit: str = "",
    interval: Any = None,
    config: ExportConfig,
) -> dict[str, Any]:
    """One exported number, with the small-cell rule applied."""
    observation: dict[str, Any] = {"metric": metric, "kind": kind, "unit": unit}
    if response:
        observation["response"] = response
    if _suppressed(opportunities, config.small_cell_threshold):
        observation.update(
            {
                "opportunities": None,
                "actions": None,
                "value": None,
                "rate": None,
                "frequency_bp": None,
                "interval": None,
                "suppressed": True,
            },
        )
        return observation
    rate = round(actions / opportunities, 6) if opportunities and kind == KIND_OBSERVED_FREQUENCY else None
    numeric_value = _number(value)
    observation.update(
        {
            "opportunities": opportunities,
            "actions": actions,
            "value": round(numeric_value, 6) if isinstance(numeric_value, float) else numeric_value,
            "rate": rate,
            "frequency_bp": actions * 10000 // opportunities if rate is not None and opportunities else None,
            "interval": _interval_dict(interval) if config.include_intervals else None,
            "suppressed": False,
        },
    )
    return observation


def canonical_json(document: Mapping[str, Any]) -> str:
    """The one canonical rendering a hash is computed over.

    Sorted keys, compact separators, ASCII escapes: the same document always
    produces the same bytes on any machine, which is what makes the manifest's
    hash checkable by a consumer who never ran the tool.
    """
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def content_hash(document: Mapping[str, Any]) -> str:
    """The SHA-256 of a document's canonical form, as ``sha256:<hex>``."""
    digest = hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


@dataclass(frozen=True)
class ResearchExport:
    """One export: the observations document, its manifest and its CSV."""

    document: dict[str, Any]
    manifest: dict[str, Any]
    csv_text: str

    @property
    def hash(self) -> str:
        """The content hash the manifest stamps."""
        return str(self.manifest["content_hash"])

    def write(self, directory: str | Path) -> dict[str, Path]:
        """Write the three files to a local directory, and nothing else.

        No network, no upload, no telemetry: the directory the caller chose is
        the only place these bytes go.
        """
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        paths = {
            "observations": target / OBSERVATIONS_FILE,
            "manifest": target / MANIFEST_FILE,
            "csv": target / CSV_FILE,
        }
        paths["observations"].write_text(
            json.dumps(self.document, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n",
            encoding="utf-8",
        )
        paths["manifest"].write_text(
            json.dumps(self.manifest, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n",
            encoding="utf-8",
        )
        paths["csv"].write_text(self.csv_text, encoding="utf-8")
        return paths


def _csv_scalar(value: Any) -> str:
    """One CSV cell, deterministically rendered; ``None`` stays empty."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _csv_cell(value: Any) -> str:
    """One CSV cell, deterministically rendered and quoted when it must be.

    A group label or a room name can contain a comma or a quote; an unquoted
    cell would shift every column after it, so the minimal RFC-4180 quoting is
    applied -- deterministically, since the rendering is a pure function of
    the value.
    """
    text = _csv_scalar(value)
    if any(character in text for character in (",", '"', "\n", "\r")):
        return '"' + text.replace('"', '""') + '"'
    return text


def _csv_text(document: Mapping[str, Any]) -> str:
    """The export as a flat table: one row per observation and breakdown row."""
    header = [
        "section",
        "metric",
        "kind",
        "response",
        "group",
        "opportunities",
        "actions",
        "value",
        "unit",
        "rate",
        "frequency_bp",
        "interval_low",
        "interval_high",
        "interval_method",
        "suppressed",
    ]
    lines = [",".join(header)]

    def emit(section: str, observation: Mapping[str, Any], group: str) -> None:
        interval = observation.get("interval") or {}
        row = [
            section,
            str(observation.get("metric", "")),
            str(observation.get("kind", "")),
            str(observation.get("response", "")),
            group,
            _csv_scalar(observation.get("opportunities")),
            _csv_scalar(observation.get("actions")),
            _csv_scalar(observation.get("value")),
            str(observation.get("unit", "")),
            _csv_scalar(observation.get("rate")),
            _csv_scalar(observation.get("frequency_bp")),
            _csv_scalar(interval.get("low")),
            _csv_scalar(interval.get("high")),
            str(interval.get("method", "")),
            _csv_scalar(observation.get("suppressed")),
        ]
        lines.append(",".join(_csv_cell(cell) for cell in row))

    for observation in document.get("observations", []):
        emit("observation", observation, "")
    breakdown = document.get("breakdown")
    if breakdown:
        dimensions = breakdown.get("dimensions", [])
        for row in breakdown.get("rows", []):
            group = ";".join(f"{name}={row['group'].get(name)}" for name in dimensions)
            enriched = {
                "metric": breakdown.get("metric", ""),
                "kind": breakdown.get("kind", ""),
                "unit": breakdown.get("unit", ""),
                **row,
            }
            emit("breakdown", enriched, group)
    return "\n".join(lines) + "\n"


def _grouped_values(db: Any, query: Query, dimension: str) -> list[Any]:
    """The distinct values one dimension takes over the population, sorted.

    A NULL group (a gametype with no big blind recorded, say) is skipped: it
    is an unknown, not a value, and the missingness section already says how
    much of the population is unknown.
    """
    result = run_query(
        db,
        Query(metric="opportunities", filters=dict(query.filters), group_by=(dimension,), cutoff=query.cutoff),
    )
    values = {row.group[dimension] for row in result.rows if row.opportunities and row.group[dimension] is not None}
    return sorted(values, key=str)


def _describe_population(
    criteria: Mapping[str, Any],
    numerator: Mapping[str, Any],
    group_by: Sequence[str],
    cutoff: Mapping[str, Any] | None,
) -> str:
    """A readable rendering of the question, built from the *redacted* criteria.

    The engine's own description renders raw filter values, which is right for
    a log and wrong for a file meant to leave the machine: this one is
    generated from the same redacted dict the document carries, so a screen
    name cannot reach the manifest through the description side door.
    """
    lines = ["metric: opportunities"]
    if criteria:
        rendered = ", ".join(f"{name}={value!r}" for name, value in sorted(criteria.items()))
        lines.append(f"filters: {rendered}")
    if numerator:
        rendered = ", ".join(f"{name}={value!r}" for name, value in sorted(numerator.items()))
        lines.append(f"numerator: {rendered}")
    lines.append(f"group_by: {', '.join(group_by) if group_by else '(none)'}")
    if cutoff is not None:
        lines.append(f"cutoff: strictly before {cutoff['start_time']} ({cutoff['provenance']})")
    return "\n".join(lines)


def _collect_observations(
    db: Any,
    query: Query,
    evidence: Any,
    config: ExportConfig,
) -> tuple[list[dict[str, Any]], int]:
    """The exported numbers: one tally per outcome, plus the query's own metric.

    Returns the observations and how many were withheld by the small-cell
    rule. An EV export says ``model_derived`` next to its number, which is the
    whole point of the label; the rake travels only when permitted.
    """
    observations: list[dict[str, Any]] = []
    suppressed = 0
    for tally in evidence.responses:
        observation = _observation(
            RESPONSE_METRICS[tally.response],
            KIND_OBSERVED_FREQUENCY,
            tally.opportunities,
            tally.actions,
            response=tally.response,
            unit="bp",
            interval=tally.interval,
            config=config,
        )
        suppressed += int(bool(observation["suppressed"]))
        observations.append(observation)

    if query.metric not in set(RESPONSE_METRICS.values()) and query.metric not in COUNT_METRICS:
        result = run_query(
            db,
            Query(
                metric=query.metric,
                filters=dict(query.filters),
                numerator=dict(query.numerator),
                cutoff=query.cutoff,
            ),
        )
        row = result.rows[0] if result.rows else None
        observation = _observation(
            query.metric,
            observation_kind(query.metric),
            int(row.opportunities) if row else 0,
            int(row.actions) if row else 0,
            value=(row.value if row else None),
            unit=(row.unit if row else ""),
            config=config,
        )
        suppressed += int(bool(observation["suppressed"]))
        observations.append(observation)

    if config.include_rake and query.metric != "total_rake":
        rake_result = run_query(
            db,
            Query(metric="total_rake", filters=dict(query.filters), cutoff=query.cutoff),
        )
        rake_row = rake_result.rows[0] if rake_result.rows else None
        observation = _observation(
            "total_rake",
            KIND_OBSERVED_VALUE,
            int(rake_row.opportunities) if rake_row else 0,
            int(rake_row.actions) if rake_row else 0,
            value=(rake_row.value if rake_row else None),
            unit="cents",
            config=config,
        )
        suppressed += int(bool(observation["suppressed"]))
        observations.append(observation)
    return observations, suppressed


def _breakdown_row(row: Any, query: Query, spec: Any, config: ExportConfig) -> dict[str, Any]:
    """One breakdown row, with the small-cell rule applied to its counts."""
    group = {name: _jsonable(row.group[name]) for name in query.group_by}
    if _suppressed(row.opportunities, config.small_cell_threshold):
        return {"group": group, "suppressed": True}
    entry: dict[str, Any] = {
        "group": group,
        "opportunities": row.opportunities,
        "actions": row.actions,
        "unit": row.unit,
        "suppressed": False,
    }
    if spec.frequency:
        # A frequency row carries its rate, not a duplicate of its numerator:
        # the value column of a frequency metric *is* the action count, and
        # writing it twice would read as two facts.
        entry["rate"] = round(row.actions / row.opportunities, 6) if row.opportunities else None
        entry["frequency_bp"] = row.frequency_bp
    else:
        numeric_value = _number(row.value)
        entry["value"] = round(numeric_value, 6) if isinstance(numeric_value, float) else numeric_value
    return entry


def _collect_breakdown(db: Any, query: Query, config: ExportConfig) -> tuple[dict[str, Any] | None, int]:
    """The query's own grouping as export rows; small cells withheld."""
    if not query.group_by:
        return None, 0
    spec, _filters, _numerator = query.resolved()
    result = run_query(db, query)
    rows = [_breakdown_row(row, query, spec, config) for row in result.rows]
    suppressed_cells = sum(1 for row in rows if row["suppressed"])
    rows.sort(key=lambda item: canonical_json(item["group"]))
    breakdown = {
        "dimensions": list(query.group_by),
        "metric": query.metric,
        "kind": observation_kind(query.metric),
        "unit": spec.unit,
        "rows": rows,
        "suppressed_cells": suppressed_cells,
    }
    return breakdown, suppressed_cells


def _collect_scope(
    db: Any,
    population_query: Query,
    scope: Any,
    config: ExportConfig,
    redactions: list[dict[str, str]],
) -> dict[str, Any]:
    """What the population spans: variant, format, stake, room when permitted."""
    scope_dict: dict[str, Any] = {
        "games": list(scope.games),
        "limits": list(scope.limits),
        "formats": [str(value) for value in _grouped_values(db, population_query, "format")],
    }
    if config.include_stakes:
        scope_dict["stakes_bb_cents"] = [int(value) for value in _grouped_values(db, population_query, "big_blind")]
    else:
        redactions.append(
            {
                "field": "population.scope.stakes_bb_cents",
                "reason": "stake levels are exported only when permitted (include_stakes)",
            },
        )
    if config.include_room:
        scope_dict["rooms"] = list(scope.sites)
    else:
        redactions.append(
            {
                "field": "population.scope.rooms",
                "reason": "room names are exported only when explicitly permitted (include_room)",
            },
        )
    return scope_dict


def build_export(
    db: Any,
    query: Query,
    *,
    config: ExportConfig | None = None,
    study_id: str = "",
) -> ResearchExport:
    """Build the versioned, suppressed, deterministic export of one query.

    ``query`` is the canonical engine query -- the same object the Study
    Explorer runs -- so the export's denominators are the dashboard's
    denominators by construction. Cohort filters compose beforehand through
    :meth:`analytics_cohorts.Cohort.apply`.
    """
    config = config or ExportConfig()
    _check_grouping(query, config)
    # The metric must be known before anything runs: an export of a question
    # the engine cannot answer is refused, not written half-empty.
    query.resolved()
    observation_kind(query.metric)

    population_query = Query(metric="opportunities", filters=dict(query.filters), cutoff=query.cutoff)
    redactions: list[dict[str, str]] = []
    criteria = _redact_criteria(query.filters, "filters", config, redactions)
    numerator = _redact_criteria(query.numerator, "numerator", config, redactions)

    evidence = evidence_for_query(
        db,
        population_query,
        study_id=study_id,
        responses=config.responses,
        icc=config.icc,
    )
    scope = rb.population_scope(db, population_query)
    observations, suppressed_observations = _collect_observations(db, query, evidence, config)
    breakdown, suppressed_cells = _collect_breakdown(db, query, config)
    scope_dict = _collect_scope(db, population_query, scope, config, redactions)

    sample = evidence.sample
    document: dict[str, Any] = {
        "schema": EXPORT_SCHEMA_ID,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "kind": "aggregate_population_observations",
        "study_id": study_id or None,
        "generator": {"name": GENERATOR_NAME, "version": FPDB_VERSION},
        "population": {
            "criteria": criteria,
            "numerator": numerator,
            "cutoff": (
                {
                    "start_time": bound_value(query.cutoff.start_time),
                    "provenance": query.cutoff.provenance,
                }
                if query.cutoff is not None
                else None
            ),
            "group_by": list(query.group_by),
            "semantics": _semantics(query.filters, query.numerator, query.group_by),
            "scope": scope_dict,
            "window": {"start": evidence.window_start, "end": evidence.window_end},
        },
        "sample": {
            "decisions": sample.decisions,
            "hands": sample.hands,
            "players": sample.players,
            "sessions": sample.sessions,
        },
        "missingness": {
            "decisions": sample.decisions,
            "actor_states_known": evidence.actor_states_known,
            "facing_states_known": evidence.facing_states_known,
        },
        "observations": observations,
        "breakdown": breakdown,
        "suppression": {
            "small_cell_threshold": config.small_cell_threshold,
            "suppressed_observations": suppressed_observations,
            "suppressed_cells": suppressed_cells,
        },
        "redactions": redactions,
        "notes": list(evidence.notes),
        "limits": list(EXPORT_LIMITS),
    }

    disclosure_review = {
        "small_cell_threshold": config.small_cell_threshold,
        "suppressed_observations": suppressed_observations,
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
    document["disclosure_review"] = disclosure_review

    cutoff_dict = document["population"]["cutoff"]
    manifest: dict[str, Any] = {
        "schema": EXPORT_SCHEMA_ID,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "kind": "export_manifest",
        "generator": {"name": GENERATOR_NAME, "version": FPDB_VERSION},
        "content_hash": content_hash(document),
        "hash_algorithm": "sha256",
        "canonicalization": "json sort_keys, compact separators, ensure_ascii",
        "query_description": _describe_population(criteria, numerator, query.group_by, cutoff_dict),
        "counts": {
            "observations": len(observations),
            "breakdown_rows": len(breakdown["rows"]) if breakdown else 0,
            "suppressed_observations": suppressed_observations,
            "suppressed_cells": suppressed_cells,
            "redactions": len(redactions),
        },
        "config": config.as_dict(),
        "files": {"observations": OBSERVATIONS_FILE, "csv": CSV_FILE},
        "disclosure_review": disclosure_review,
    }
    return ResearchExport(document=document, manifest=manifest, csv_text=_csv_text(document))


# ---------------------------------------------------------------------------
# Reading an export back: the version gate and the structural self-check.
# ---------------------------------------------------------------------------


#: The JSON Schema of the observations document, as data. It states the
#: contract a consumer validates against; the tests round-trip every export
#: through an independent validator built on it, so the schema and the writer
#: cannot drift without a test noticing.
EXPORT_JSON_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": [
        "schema",
        "schema_version",
        "kind",
        "generator",
        "population",
        "sample",
        "missingness",
        "observations",
        "suppression",
        "redactions",
        "notes",
        "limits",
        "disclosure_review",
    ],
    "properties": {
        "schema": {"type": "string", "enum": [EXPORT_SCHEMA_ID]},
        "schema_version": {"type": "integer", "minimum": 1},
        "kind": {"type": "string", "enum": ["aggregate_population_observations"]},
        "study_id": {"type": ["string", "null"]},
        "generator": {
            "type": "object",
            "required": ["name", "version"],
            "properties": {"name": {"type": "string"}, "version": {"type": "string"}},
        },
        "population": {
            "type": "object",
            "required": ["criteria", "numerator", "cutoff", "group_by", "semantics", "scope", "window"],
            "properties": {
                "criteria": {"type": "object"},
                "numerator": {"type": "object"},
                "cutoff": {"type": ["object", "null"]},
                "group_by": {"type": "array", "items": {"type": "string"}},
                "semantics": {"type": "object"},
                "scope": {"type": "object"},
                "window": {
                    "type": "object",
                    "required": ["start", "end"],
                    "properties": {"start": {"type": ["string", "null"]}, "end": {"type": ["string", "null"]}},
                },
            },
        },
        "sample": {
            "type": "object",
            "required": ["decisions", "hands", "players", "sessions"],
            "properties": {
                "decisions": {"type": "integer", "minimum": 0},
                "hands": {"type": "integer", "minimum": 0},
                "players": {"type": "integer", "minimum": 0},
                "sessions": {"type": "integer", "minimum": 0},
            },
        },
        "missingness": {
            "type": "object",
            "required": ["decisions", "actor_states_known", "facing_states_known"],
            "properties": {
                "decisions": {"type": "integer", "minimum": 0},
                "actor_states_known": {"type": "integer", "minimum": 0},
                "facing_states_known": {"type": "integer", "minimum": 0},
            },
        },
        "observations": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["metric", "kind", "unit", "opportunities", "actions", "suppressed"],
                "properties": {
                    "metric": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": [
                            KIND_OBSERVED_COUNT,
                            KIND_OBSERVED_FREQUENCY,
                            KIND_OBSERVED_VALUE,
                            KIND_MODEL_DERIVED,
                        ],
                    },
                    "unit": {"type": "string"},
                    "response": {"type": "string"},
                    "opportunities": {"type": ["integer", "null"], "minimum": 0},
                    "actions": {"type": ["integer", "null"], "minimum": 0},
                    "value": {"type": ["number", "null"]},
                    "rate": {"type": ["number", "null"]},
                    "frequency_bp": {"type": ["integer", "null"]},
                    "interval": {"type": ["object", "null"]},
                    "suppressed": {"type": "boolean"},
                },
            },
        },
        "breakdown": {"type": ["object", "null"]},
        "suppression": {
            "type": "object",
            "required": ["small_cell_threshold", "suppressed_observations", "suppressed_cells"],
            "properties": {
                "small_cell_threshold": {"type": "integer", "minimum": 0},
                "suppressed_observations": {"type": "integer", "minimum": 0},
                "suppressed_cells": {"type": "integer", "minimum": 0},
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


_OBSERVATION_KINDS: Final[frozenset[str]] = frozenset(
    {KIND_OBSERVED_COUNT, KIND_OBSERVED_FREQUENCY, KIND_OBSERVED_VALUE, KIND_MODEL_DERIVED},
)

#: The sections every observations document carries.
_REQUIRED_SECTIONS: Final[tuple[str, ...]] = (
    "generator",
    "population",
    "sample",
    "missingness",
    "observations",
    "suppression",
    "redactions",
    "notes",
    "limits",
    "disclosure_review",
)


def _check_version(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The schema id and version gate, refusals included."""
    if document.get("schema") != EXPORT_SCHEMA_ID:
        fail(f"unknown export schema {document.get('schema')!r}; expected {EXPORT_SCHEMA_ID!r}")
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        fail("schema_version must be an integer")
    if version > EXPORT_SCHEMA_VERSION:
        fail(
            f"export schema {version} is newer than {EXPORT_SCHEMA_VERSION}; "
            "upgrade fpdb-3 rather than reading it half-way",
        )
    if version < 1:
        fail(f"schema_version must be positive, not {version}")
    if document.get("kind") != "aggregate_population_observations":
        fail(f"unknown export kind {document.get('kind')!r}")


def _check_observations(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """Every observation carries a known metric kind."""
    observations = document["observations"]
    if not isinstance(observations, list):
        fail("observations must be a list")
    for observation in observations:
        if not isinstance(observation, Mapping) or "metric" not in observation or "kind" not in observation:
            fail("every observation needs a metric and a kind")
        if observation["kind"] not in _OBSERVATION_KINDS:
            fail(f"unknown observation kind {observation['kind']!r}")


def _check_sample(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The sample units are non-negative integers."""
    sample = document["sample"]
    if not isinstance(sample, Mapping):
        fail("sample must be an object")
    for key in ("decisions", "hands", "players", "sessions"):
        value = sample.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            fail(f"sample.{key} must be a non-negative integer")


def validate_export_document(document: Any, *, source: str = "") -> None:
    """The structural self-check of an observations document.

    Refuses a document this module did not write or cannot read: the wrong
    schema id, a version newer than this module understands, a missing
    section. The independent validator in the tests checks the same document
    against :data:`EXPORT_JSON_SCHEMA` with separate code, so the two cannot
    drift silently.
    """

    def fail(message: str) -> NoReturn:
        raise ValueError(f"{message} [{source}]" if source else message)

    if not isinstance(document, Mapping):
        fail(f"an export must be an object, got {type(document).__name__}")
    _check_version(document, fail)
    for key in _REQUIRED_SECTIONS:
        if key not in document:
            fail(f"the export is missing {key!r}")
    _check_observations(document, fail)
    _check_sample(document, fail)


def load_export(path: str | Path) -> dict[str, Any]:
    """Read an observations document back, refusing anything newer or unknown."""
    source = Path(path)
    document: dict[str, Any] = json.loads(source.read_text(encoding="utf-8"))
    validate_export_document(document, source=str(source))
    return document


def verify_manifest(manifest: Mapping[str, Any], document: Mapping[str, Any]) -> bool:
    """Whether a manifest's content hash matches the document it was handed with.

    The check a consumer runs before trusting an export: recompute the hash
    over the canonical document and compare. No secret, no network -- just the
    two files and this function.
    """
    claimed = manifest.get("content_hash")
    if not isinstance(claimed, str):
        return False
    return claimed == content_hash(document)


__all__ = [
    "COUNT_METRICS",
    "CSV_FILE",
    "DEFAULT_SMALL_CELL_THRESHOLD",
    "EXPORT_JSON_SCHEMA",
    "EXPORT_LIMITS",
    "EXPORT_SCHEMA_ID",
    "EXPORT_SCHEMA_VERSION",
    "ExportConfig",
    "GENERATOR_NAME",
    "IDENTITY_DIMENSIONS",
    "IDENTITY_FILTERS",
    "KIND_MODEL_DERIVED",
    "KIND_OBSERVED_COUNT",
    "KIND_OBSERVED_FREQUENCY",
    "KIND_OBSERVED_VALUE",
    "MANIFEST_FILE",
    "MODEL_DERIVED_METRICS",
    "OBSERVATIONS_FILE",
    "REDACTED",
    "ROOM_DIMENSIONS",
    "ROOM_FILTERS",
    "ResearchExport",
    "build_export",
    "canonical_json",
    "content_hash",
    "load_export",
    "observation_kind",
    "validate_export_document",
    "verify_manifest",
]
