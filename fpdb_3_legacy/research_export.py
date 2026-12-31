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

The contract half -- schema id and version, observation kinds, canonical
hash, JSON Schema and the readers -- lives in the sibling module
:mod:`research_export_manifest`, so the writer cannot quietly change what a
consumer validates against. The permission flags govern every byte of the
export: room names, stake levels and rake appear only where the config
permits them, in the criteria, the scope, the breakdown rows, the notes and
the manifest description alike.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal, overload

from fpdb_3_legacy import __version__ as FPDB_VERSION

from . import research_browser as rb
from .analytics_query import (
    DIMENSIONS,
    FILTERS,
    IMPLIED_NUMERATORS,
    Query,
    bound_value,
    run_query,
)
from .research_evidence import DEFAULT_RESPONSES, RESPONSE_METRICS, evidence_for_query
from .research_export_manifest import (
    CHECKTHROUGH_EXPORT_SCHEMA,
    COUNT_METRICS,
    EXPORT_JSON_SCHEMA,
    EXPORT_SCHEMA_ID,
    EXPORT_SCHEMA_VERSION,
    GENERATOR_NAME,
    KIND_MODEL_DERIVED,
    KIND_OBSERVED_COUNT,
    KIND_OBSERVED_FREQUENCY,
    KIND_OBSERVED_VALUE,
    MODEL_DERIVED_METRICS,
    canonical_json,
    content_hash,
    load_export,
    observation_kind,
    validate_export_document,
    verify_manifest,
)
from .research_uncertainty import DEFAULT_ICC, DEFAULT_LEVEL, ClusterSample

#: The marker a redacted value is replaced with. The fact that a filter was
#: applied survives; its value does not.
REDACTED: Final = "[redacted]"

#: Filters whose value names a person, an account or a single hand. They are
#: redacted from the exported criteria by default: a population defined by
#: "the regulars Alice and Bob" must not write their names into a file meant
#: for sharing.
IDENTITY_FILTERS: Final[frozenset[str]] = frozenset(
    {"player", "players", "player_id", "identity", "hand_id", "hand_id_from", "hand_id_to", "session", "tournament_id"},
)

#: Groupings whose rows would be keyed by an identity. Refused, not redacted:
#: there is no aggregate left once the key itself is a person.
IDENTITY_DIMENSIONS: Final[frozenset[str]] = frozenset({"player", "session"})

#: Room names are not account identifiers, but they are not needed to read a
#: rate either: they are exported only when the caller explicitly permits it.
ROOM_FILTERS: Final[frozenset[str]] = frozenset({"site", "site_id"})
ROOM_DIMENSIONS: Final[frozenset[str]] = frozenset({"site"})

#: Stake levels are aggregate game metadata, but a breakdown row or a criteria
#: entry that names the exact big blind says more than a scope list does: they
#: follow the same permission as the scope (include_stakes).
STAKE_FILTERS: Final[frozenset[str]] = frozenset({"big_blind", "stake_bb", "stakes"})
STAKE_DIMENSIONS: Final[frozenset[str]] = frozenset({"big_blind"})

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
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        # A datetime is a date too: the stored UTC form wins for it.
        return bound_value(value) if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (set, frozenset, list, tuple)):
        items = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return [_jsonable(item) for item in items]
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
        if name in STAKE_FILTERS and not config.include_stakes:
            redactions.append(
                {
                    "field": f"{prefix}.{name}",
                    "reason": "stake levels are exported only when permitted (include_stakes)",
                },
            )
            out[name] = REDACTED
            continue
        out[name] = _jsonable(value)
    return out


def _check_grouping(query: Query, config: ExportConfig) -> None:
    """Refuse a grouping that would key rows by an identity, a room or a stake."""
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
        if dimension in STAKE_DIMENSIONS and not config.include_stakes:
            raise ValueError(
                f"An export cannot be grouped by {dimension!r} unless include_stakes is permitted: "
                "its rows would name stakes.",
            )
    if query.limit is not None or query.offset:
        raise ValueError("An export is a whole population, not a page: limit/offset are refused")


def _check_metric_permissions(query: Query, config: ExportConfig) -> None:
    """A metric the config does not permit is refused, not quietly exported.

    The permission flags govern every byte of the export, so a rake query is
    refused without include_rake -- grouped or not -- rather than exporting
    the value while the manifest declares rake_included: false.
    """
    if query.metric == "total_rake" and not config.include_rake:
        raise ValueError(
            "Metric 'total_rake' is exported only when include_rake is permitted: "
            "pass ExportConfig(include_rake=True) or choose another metric.",
        )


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


def _checkthrough_query(query: Query) -> bool:
    value = query.filters.get("action_line")
    lines = (value,) if isinstance(value, str) else value if isinstance(value, (tuple, list, set)) else ()
    return any(line in ("srp_btn_checks_through_bb_checked_btn_bet", "srp_btn_checks_through_bb_bet") for line in lines)


def _sensitive_response(opportunities: int, actions: int, threshold: int) -> bool:
    return (
        _suppressed(opportunities, threshold)
        or _suppressed(actions, threshold)
        or _suppressed(opportunities - actions, threshold)
    )


def _checkthrough_evidence(evidence: Any, threshold: int) -> bool:
    """Refuse exposed sample metadata, and identify jointly sensitive responses."""
    sample = evidence.sample
    if sample.decisions and (not sample.hands or not sample.players):
        raise ValueError("Check-through export requires known hand and player counts")
    counts = (sample.hands, sample.players, sample.sessions, evidence.actor_states_known, evidence.facing_states_known)
    if any(_suppressed(count, threshold) for count in counts):
        raise ValueError("Check-through sample metadata is below the small-cell threshold")
    if any(
        _suppressed(sample.decisions - count, threshold)
        for count in (evidence.actor_states_known, evidence.facing_states_known)
    ):
        raise ValueError("Check-through missingness is below the small-cell threshold")
    return any(_sensitive_response(t.opportunities, t.actions, threshold) for t in evidence.responses)


_CHECKTHROUGH_FILTERS: Final = frozenset(
    {
        "action_line",
        "game",
        "limit",
        "tournament",
        "single_board",
        "bomb_pot",
        "splash_pot",
        "street",
        "pot_type",
        "players_in_hand",
        "position",
        "seat_role",
        "in_position",
        "max_seats",
        "site",
        "stakes",
        "big_blind",
        "stake_bb",
        "effective_stack_bb",
        "effective_stack_bucket",
        "date_from",
        "date_to",
        "board_pairing",
        "board_suit",
        "board_connectivity",
    }
)
_CHECKTHROUGH_DIMENSIONS: Final = frozenset(
    {
        "position",
        "response",
        "max_seats",
        "big_blind",
        "currency",
        "effective_stack_bucket",
        "site",
        "board_pairing",
        "board_suit",
        "board_connectivity",
    }
)


def _checkthrough_permissions(query: Query, config: ExportConfig) -> None:
    line = query.filters.get("action_line")
    if not isinstance(line, str) and not (isinstance(line, (tuple, list)) and len(line) == 1):
        raise ValueError("Check-through exports require one exact river line")
    valid_config = (
        config.small_cell_threshold >= DEFAULT_SMALL_CELL_THRESHOLD
        and config.responses == DEFAULT_RESPONSES
        and not config.include_rake
    )
    valid_query = (
        not query.numerator
        and query.metric in {"opportunities", *(RESPONSE_METRICS[name] for name in DEFAULT_RESPONSES)}
        and set(query.filters).issubset(_CHECKTHROUGH_FILTERS)
        and set(query.group_by).issubset(_CHECKTHROUGH_DIMENSIONS)
    )
    if not valid_config or not valid_query:
        raise ValueError("Check-through exports require public response metrics and a threshold of at least five")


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
    force_suppressed: bool = False,
) -> dict[str, Any]:
    """One exported number, with the small-cell rule applied."""
    observation: dict[str, Any] = {"metric": metric, "kind": kind, "unit": unit}
    if response:
        observation["response"] = response
    if force_suppressed or _suppressed(opportunities, config.small_cell_threshold):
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


def _covered_response(query: Query, config: ExportConfig) -> str | None:
    """The collected tally that already answers this query, if one exists.

    A tally is collected per configured response, with the metric's implied
    numerator and no caller numerator. The query is covered only when its
    resolved numerator is exactly that: a custom numerator asks a different
    question, and substituting the default tally would export an answer to a
    question nobody asked while the criteria record the real one.
    """
    for response in config.responses:
        metric = RESPONSE_METRICS[response]
        if query.metric != metric:
            continue
        _spec, _filters, numerator = query.resolved()
        if numerator == dict(IMPLIED_NUMERATORS.get(metric, {})):
            return response
    return None


def _collect_observations(
    db: Any,
    query: Query,
    evidence: Any,
    config: ExportConfig,
    redacted_numerator: Mapping[str, Any],
    *,
    withhold_responses: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """The exported numbers: one tally per outcome, plus the query's own metric.

    Returns the observations and how many were withheld by the small-cell
    rule. The query's own metric is exported unless a collected tally already
    answers it with equivalent numerator semantics -- an EV export says
    ``model_derived`` next to its number, which is the whole point of the
    label; the rake travels only when permitted.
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
            force_suppressed=withhold_responses,
        )
        suppressed += int(bool(observation["suppressed"]))
        observations.append(observation)

    if query.metric not in COUNT_METRICS and _covered_response(query, config) is None:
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
            force_suppressed=withhold_responses,
        )
        if query.numerator:
            # The observation carries the numerator it was computed with
            # (redacted like the criteria), so it cannot be mistaken for the
            # default tally of the same metric.
            observation["numerator"] = dict(redacted_numerator)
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


def _collect_breakdown(
    db: Any, query: Query, config: ExportConfig, *, checkthrough: bool = False, withhold_responses: bool = False
) -> tuple[dict[str, Any] | None, int]:
    """The query's own grouping as export rows; small cells withheld."""
    if not query.group_by:
        return None, 0
    spec, _filters, _numerator = query.resolved()
    result = run_query(db, query)
    rows = [_breakdown_row(row, query, spec, config) for row in result.rows]
    # Totals are also present in observations and sample. Publishing even one
    # sibling alongside a withheld cell can disclose it by subtraction.
    # Suppress the entire joint breakdown when any of its cells is small.
    sensitive = (
        checkthrough
        and spec.frequency
        and any(_sensitive_response(row.opportunities, row.actions, config.small_cell_threshold) for row in result.rows)
    )
    if withhold_responses and checkthrough:
        rows = []
    elif checkthrough and (sensitive or any(row["suppressed"] for row in rows)):
        rows = [{"group": row["group"], "suppressed": True} for row in rows]
        if checkthrough:
            rows = []
    withheld_count = len(result.rows) if checkthrough and not rows else sum(1 for row in rows if row["suppressed"])
    suppressed_cells = withheld_count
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


def _export_notes(evidence: Any, scope_dict: Mapping[str, Any], config: ExportConfig) -> list[str]:
    """The evidence notes, with the scope annotation rebuilt privacy-aware.

    ``evidence.notes`` opens with ``PopulationScope.describe()``, which names
    every room when the population spans several. Copying the notes verbatim
    would bypass the room permission the criteria and the scope obey, so the
    annotation is dropped and rebuilt from the already permission-filtered
    scope dict: rooms appear only when include_room permits them.
    """
    notes = [note for note in evidence.notes if note != evidence.scope_note]
    scope_note = _scope_note(scope_dict, config)
    if scope_note:
        notes.insert(0, scope_note)
    return notes


def _scope_note(scope_dict: Mapping[str, Any], config: ExportConfig) -> str:
    """The mixture warning, built only from what the config permits."""
    parts: list[str] = []
    games = [str(value) for value in scope_dict.get("games", [])]
    if len(games) > 1:
        parts.append("games (" + ", ".join(games) + ")")
    limits = [str(value) for value in scope_dict.get("limits", [])]
    if len(limits) > 1:
        parts.append("limits (" + ", ".join(limits) + ")")
    if config.include_room:
        rooms = [str(value) for value in scope_dict.get("rooms", [])]
        if len(rooms) > 1:
            parts.append("rooms (" + ", ".join(rooms) + ")")
    if not parts:
        return ""
    return (
        "This population spans " + " and ".join(parts) + "; read each split separately rather than the pooled average."
    )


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
    _check_metric_permissions(query, config)
    checkthrough = _checkthrough_query(query)
    if checkthrough:
        _checkthrough_permissions(query, config)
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
    if checkthrough and _suppressed(evidence.sample.decisions, config.small_cell_threshold):
        raise ValueError("A population below the small-cell threshold cannot be exported with its totals")
    withhold_responses = _checkthrough_evidence(evidence, config.small_cell_threshold) if checkthrough else False
    scope = rb.population_scope(db, population_query)
    observations, suppressed_observations = _collect_observations(
        db, query, evidence, config, numerator, withhold_responses=withhold_responses
    )
    breakdown, suppressed_cells = _collect_breakdown(
        db, query, config, checkthrough=checkthrough, withhold_responses=withhold_responses
    )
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
        "notes": _export_notes(evidence, scope_dict, config),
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


_DEPTH_LABELS: Final = frozenset({"under_25", "25_to_50", "50_to_100", "100_to_200", "over_200", "unknown"})
_GROUP_FIELDS: Final = ("line", "texture", "seats", "stake_cents", "depth", "month", "sizing", "currency")
_COUNT_FIELDS: Final = ("decisions", "hands", "players", "sessions", "folds", "calls", "raises", "censored")


@overload
def _count(value: Any, name: str, *, nullable: Literal[False] = False) -> int: ...


@overload
def _count(value: Any, name: str, *, nullable: Literal[True]) -> int | None: ...


@overload
def _count(value: Any, name: str, *, nullable: bool) -> int | None: ...


def _count(value: Any, name: str, *, nullable: bool = False) -> int | None:
    if nullable and value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _public_date(value: Any, *, month: bool = False) -> str | None:
    if value is None:
        return None
    if month:
        if not isinstance(value, str) or len(value) != 7:
            raise ValueError("month must be YYYY-MM or null")
        try:
            date.fromisoformat(value + "-01")
        except ValueError as exc:
            raise ValueError("month must be YYYY-MM or null") from exc
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if not isinstance(value, str):
        raise ValueError("window bounds must be ISO dates or timestamps")
    try:
        return (
            datetime.fromisoformat(value).isoformat()
            if "T" in value or " " in value
            else date.fromisoformat(value).isoformat()
        )
    except ValueError as exc:
        raise ValueError("window bounds must be ISO dates or timestamps") from exc


def _checkthrough_counts(row: Mapping[str, Any]) -> dict[str, Any]:
    counts: dict[str, Any] = {
        name: _count(row[name], name, nullable=name in ("hands", "players", "sessions")) for name in _COUNT_FIELDS
    }
    if counts["folds"] + counts["calls"] + counts["raises"] != counts["decisions"]:
        raise ValueError("responses do not reconcile to decisions")
    for name in ("hands", "players", "sessions"):
        if counts[name] is not None and counts[name] > counts["decisions"]:
            raise ValueError(f"{name} cannot exceed valid decisions")
    return counts


def _checkthrough_group(row: Mapping[str, Any]) -> dict[str, Any]:
    """Copy only typed public fields and aggregate counts from a local summary."""
    group = {name: row.get(name) for name in _GROUP_FIELDS}
    currency = group["currency"]
    if currency is not None and not (
        isinstance(currency, str) and len(currency) == 3 and currency.isascii()
        and currency.isalpha() and currency.isupper()
    ):
        raise ValueError("currency must be an uppercase three-letter code")
    if group["line"] not in ("R1", "R2") or group["depth"] not in _DEPTH_LABELS:
        raise ValueError("unknown line or depth")
    if group["sizing"] not in ("pot", "pot_no_raise_rights"):
        raise ValueError("unknown pot sizing stratum")
    texture = _count(group["texture"], "texture", nullable=True)
    if texture is not None and texture >= 2**63:
        raise ValueError("texture is outside the public mask range")
    seats = _count(group["seats"], "seats", nullable=True)
    if seats is not None and not 2 <= seats <= 10:
        raise ValueError("seats must be between 2 and 10")
    stake = _count(group["stake_cents"], "stake_cents", nullable=True)
    if stake == 0:
        raise ValueError("stake must be positive when known")
    group["month"] = _public_date(group["month"], month=True)
    counts = _checkthrough_counts(row)
    if group["sizing"] == "pot_no_raise_rights" and counts["raises"]:
        raise ValueError("raise is impossible in the no-raise-rights stratum")
    return {**group, **counts}


def _private_group(row: Mapping[str, Any], threshold: int) -> bool:
    """A conservative rule for the entire partition, including rare outcomes."""
    if not row["decisions"] and not row["censored"]:
        return False
    # Unknown player or hand counts cannot establish a minimum population.
    if not row["decisions"] or not row["hands"] or not row["players"]:
        return True
    counts = [row[name] for name in _COUNT_FIELDS if row[name] is not None]
    return any(0 < count < threshold for count in counts)


def _checkthrough_rates(row: Mapping[str, Any], icc: float) -> dict[str, Any]:
    sample = ClusterSample(row["decisions"], row["hands"] or 0, row["players"] or 0, row["sessions"] or 0)
    result = dict(row)
    result["responses"] = {}
    for action in ("folds", "calls", "raises"):
        count = row[action]
        result["responses"][action[:-1]] = {
            "count": count,
            "opportunities": sample.decisions,
            "rate": round(count / sample.decisions, 6) if sample.decisions else None,
            "interval": _interval_dict(sample.interval(count, icc=icc)) if sample.uncertainty_available else None,
        }
    return result


def _checkthrough_totals(summary: Mapping[str, Any], groups: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate totals and distinct cluster unions against the public partition."""
    provided_totals = summary.get("line_totals")
    if not isinstance(provided_totals, Mapping):
        raise ValueError("check-through line totals are required")
    line_counts = {}
    for line in ("R1", "R2"):
        selected = [row for row in groups if row["line"] == line]
        counts = _checkthrough_counts(provided_totals[line])
        for key in ("decisions", "folds", "calls", "raises", "censored"):
            if counts[key] != sum(row[key] for row in selected):
                raise ValueError(f"{line} total does not reconcile for {key}")
        for key in ("hands", "players", "sessions"):
            known = [row[key] for row in selected if row[key] is not None]
            if counts[key] is not None and (
                len(known) != len(selected) or counts[key] < max(known, default=0) or counts[key] > sum(known)
            ):
                raise ValueError(f"{line} distinct {key} cannot be reconciled")
        line_counts[line] = counts
    return line_counts


def _checkthrough_flow(summary: Mapping[str, Any], totals: Mapping[str, Any], threshold: int) -> dict[str, Any] | None:
    """Release the opportunity funnel only when its nested differences are safe."""
    if "denominators" not in summary or "lines" not in summary:
        return None
    raw = summary["denominators"]
    stages = {f"D{i:02}": _count(raw[f"D{i:02}"], f"D{i:02}") for i in range(1, 9)}
    differences = [
        stages["D01"] - stages["D02"],
        stages["D02"] - stages["D03"],
        stages["D03"] - stages["D04"],
        stages["D06"] - stages["D07"],
        stages["D07"] - stages["D08"],
    ]
    if stages["D04"] != stages["D05"] or stages["D05"] != stages["D06"] or min(differences) < 0:
        raise ValueError("opportunity funnel does not reconcile")
    lines = {}
    for line in ("R1", "R2"):
        source = summary["lines"][line]
        counts: dict[str, Any] = {f"D{i:02}": _count(source[f"D{i:02}"], f"D{i:02}") for i in range(9, 14)}
        expected = totals[line]
        if [counts[f"D{i:02}"] for i in range(10, 14)] != [
            expected[key] for key in ("decisions", "folds", "calls", "raises")
        ] or counts["D09"] != expected["decisions"] + expected["censored"]:
            raise ValueError(f"{line} funnel does not reconcile to responses")
        sizing = {
            key: _count(value, "sizing count")
            for key, value in source["sizing"].items()
            if key in ("pot", "pot_no_raise_rights", "short_all_in", "other_size", "unknown", "over_pot")
        }
        remainder = (stages["D08"] if line == "R1" else stages["D06"] - stages["D07"]) - sum(sizing.values())
        if remainder < 0:
            raise ValueError("sizing counts exceed river opportunities")
        differences.append(remainder)
        counts["censored"] = expected["censored"]
        counts["sizing"] = sizing
        lines[line] = counts
    differences.extend(
        (
            stages["D08"] - lines["R1"]["D09"],
            stages["D06"] - stages["D07"] - lines["R2"]["D09"],
        )
    )
    if min(differences) < 0:
        raise ValueError("pot exposures exceed their opportunities")
    exposed_counts = [*stages.values(), *differences]
    for counts in lines.values():
        exposed_counts.extend(value for key, value in counts.items() if key != "sizing")
        exposed_counts.extend(counts["sizing"].values())
    if any(0 < value < threshold for value in exposed_counts):
        return None
    return {"stages": stages, "lines": lines}


def build_checkthrough_export(
    summary: Mapping[str, Any], *, small_cell_threshold: int = DEFAULT_SMALL_CELL_THRESHOLD, icc: float = DEFAULT_ICC
) -> dict[str, Any]:
    """Export a disjoint local R1/R2 partition without identifiers or policy inference.

    All groups and line totals are withheld together when any group is small.
    This prevents subtraction within this document, including across overlapping
    projections of the same joint grouping. Separate exports need independent
    disclosure review. Cluster unions cannot be recovered by adding group counts.
    """
    if summary.get("schema") != "fpdb-plo4-checkthrough-groups/v1":
        raise ValueError("unknown check-through summary schema")
    if not isinstance(small_cell_threshold, int) or isinstance(small_cell_threshold, bool) or small_cell_threshold < DEFAULT_SMALL_CELL_THRESHOLD:
        raise ValueError("check-through exports require a threshold of at least five")
    if not 0 <= icc < 1:
        raise ValueError("ICC must be in [0, 1)")
    window = summary["window"]
    public_window = {key: _public_date(window.get(key)) for key in ("from", "to")}
    groups = [_checkthrough_group(row) for row in summary["groups"]]
    keys = [canonical_json({key: row[key] for key in _GROUP_FIELDS}) for row in groups]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate public group")
    groups.sort(key=lambda row: canonical_json({key: row[key] for key in _GROUP_FIELDS}))
    withheld = any(_private_group(row, small_cell_threshold) for row in groups)
    totals = None
    line_counts = _checkthrough_totals(summary, groups)
    flow = None if withheld else _checkthrough_flow(summary, line_counts, small_cell_threshold)
    if not withheld:
        totals = {line: _checkthrough_rates(counts, icc) for line, counts in line_counts.items()}
    return {
        "schema": CHECKTHROUGH_EXPORT_SCHEMA,
        "kind": KIND_OBSERVED_FREQUENCY,
        "scope": {
            "variant": "plo4-high",
            "format": "cash",
            "pot": "single-raised",
            "postflop_players": 2,
            "board_count": 1,
            "flop_actions": ["BB check", "BTN check"],
            "turn_actions": ["BB check", "BTN check"],
            "size_convention": "amount added equals pot immediately before bet in integer units",
            "line_roles": {
                "R1": {"bettor": "BTN", "responder": "BB", "river_prefix": "BB check"},
                "R2": {"bettor": "BB", "responder": "BTN", "river_prefix": "BB lead"},
            },
            "line_totals_sizing": "all exact pot exposures, including no-raise-rights",
        },
        "window": public_window,
        "groups": [] if withheld else [_checkthrough_rates(row, icc) for row in groups],
        "line_totals": totals,
        "opportunity_flow": flow,
        "suppression": {"threshold": small_cell_threshold, "withheld": withheld},
        "uncertainty": {
            "level": DEFAULT_LEVEL,
            "assumed_icc": icc,
            "icc_source": "declared_assumption",
            "method": "Wilson with design-effect adjustment",
            "cluster_proxy": "minimum known player and session counts, capped at decisions",
            "line_total_intervals": "based on distinct local cluster unions when known",
        },
        "limits": [
            "Observed responses are conditional on the recorded betting line.",
            "No per-combination strategy or causal effect is inferred.",
            "Separate exports may permit differencing and require disclosure review.",
        ],
    }


# ---------------------------------------------------------------------------
# Reading an export back: the version gate and the structural self-check.
# ---------------------------------------------------------------------------


#: The JSON Schema of the observations document, as data. It states the
#: contract a consumer validates against; the tests round-trip every export
#: through an independent validator built on it, so the schema and the writer
#: cannot drift without a test noticing.


__all__ = [
    "build_checkthrough_export",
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
    "STAKE_DIMENSIONS",
    "STAKE_FILTERS",
    "ResearchExport",
    "build_export",
    "canonical_json",
    "content_hash",
    "load_export",
    "observation_kind",
    "validate_export_document",
    "verify_manifest",
]
