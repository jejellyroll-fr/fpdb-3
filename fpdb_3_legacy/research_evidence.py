"""What a study's population can and cannot support (#1060).

A study answers one poker question several times over: how often the button
bets, how often the big blind folds, what happens at each size. Every one of
those numbers is a numerator over a denominator, and every denominator was
created by somebody's earlier decision. This module collects the population
once and states, next to the rates:

* the counts behind every outcome, so fold and call and raise add up to the same
  denominator the drill-down opens;
* how many hands, players and sessions the decisions came from, and the window
  of hands they actually cover;
* which games, limits and rooms the population spans, so two of them are never
  averaged without the reader being told;
* how many decisions carry a classified hand state -- for the actor and for the
  bettor it faces -- because a feature-conditioned view that silently dropped
  nine tenths of the population would report a rate about the tenth;
* the uncertainty of each rate, adjusted for the players and sessions the
  decisions came from, or an explicit statement that it cannot be computed;
* the caveats that follow: the population is conditioned on the betting that
  created it, showdowns are censored, and a small clustered sample is a hint.

It runs only the query engine's own metrics, so a study's evidence and its panels
cannot disagree about what the population is: the filters are the study's.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from . import research_browser as rb
from .analytics_query import Cutoff, Query, binary_frequency, run_query
from .research_studies import StudySpec
from .research_uncertainty import (
    DEFAULT_ICC,
    ClusterSample,
    Interval,
    unavailable_note,
)
from .river_breakeven import REFERENCE_LABEL

#: The outcome tokens a study reports, and the engine metric that carries each
#: one's numerator. The denominator is the same population for all of them,
#: which is what makes them comparable.
RESPONSE_METRICS: Final[dict[str, str]] = {
    "fold": "fold_frequency",
    "call": "call_frequency",
    "raise": "raise_frequency",
    "bet": "bet_frequency",
    "check": "check_frequency",
}

#: The defaults a study reports when it does not name its own outcomes: the
#: three answers to a bet, which is the family the river pack is built around.
DEFAULT_RESPONSES: Final[tuple[str, ...]] = ("fold", "call", "raise")

#: Below this many decisions a rate is a hint rather than a reading, which is
#: the same threshold the shipped studies declare as their minimum sample.
SPARSE_DECISIONS: Final = 30


@dataclass(frozen=True)
class ResponseTally:
    """One outcome of a population: its numerator, its denominator, its interval."""

    response: str
    actions: int | None
    opportunities: int | None
    interval: Interval | None = None

    @property
    def rate(self) -> float | None:
        """The share of the opportunities that took this outcome, or ``None``."""
        _, reason = binary_frequency(self.actions, self.opportunities)
        return None if reason else self.actions / self.opportunities

    @property
    def frequency_reason(self) -> str | None:
        return binary_frequency(self.actions, self.opportunities)[1]

    def as_text(self) -> str:
        """The outcome in one line: numerator, denominator and its interval."""
        if self.frequency_reason == "no_opportunity":
            return f"{self.response}: no opportunity in this population"
        if self.frequency_reason is not None:
            return f"{self.response}: rate unavailable ({self.frequency_reason})"
        text = f"{self.response}: {self.actions}/{self.opportunities}"
        if self.rate is not None:
            text += f" ({self.rate * 100:.1f}%)"
        if self.interval is not None:
            text += f" {self.interval.as_text()}"
        return text


@dataclass(frozen=True)
class StudyEvidence:  # pylint: disable=too-many-instance-attributes  # one population, read as a record
    """The population of one study, and everything needed to read its rates.

    Nine fields rather than a nesting of small ones: this is what a study has to
    say about its population before a rate is worth reading, and every reader --
    the evidence block, the dashboard, a report -- reads most of them at once. The
    two windows and the two coverage counts are not a ``Window`` or a
    ``StateCoverage`` in disguise: they are answered by one query and consumed
    side by side, and grouping them would only move the attributes one level
    down.
    """

    study_id: str
    sample: ClusterSample
    window_start: str | None
    window_end: str | None
    responses: tuple[ResponseTally, ...]
    actor_states_known: int
    facing_states_known: int
    scope_note: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)
    assumed_icc: float = DEFAULT_ICC

    def tally(self, response: str) -> ResponseTally:
        """One outcome by name, refusing a name the evidence does not hold."""
        for tally in self.responses:
            if tally.response == response:
                return tally
        raise KeyError(f"no {response!r} tally; known: {[item.response for item in self.responses]}")

    @property
    def feature_coverage_note(self) -> str:
        """What share of the population has a classified bettor hand state."""
        if not self.sample.decisions:
            return ""
        covered = self.facing_states_known
        return (
            f"Bettor hand state known for {covered} of {self.sample.decisions} decisions "
            f"({covered / self.sample.decisions * 100:.0f}%): feature-conditioned views cover "
            "that part only, and the rest is a showdown-censored remainder, not a category."
        )

    def as_dict(self) -> dict[str, Any]:
        """The evidence as a JSON-shaped mapping, for a report or a log."""
        return {
            "study_id": self.study_id,
            "decisions": self.sample.decisions,
            "hands": self.sample.hands,
            "players": self.sample.players,
            "sessions": self.sample.sessions,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "responses": [
                {
                    "response": tally.response,
                    "actions": tally.actions,
                    "opportunities": tally.opportunities,
                    "rate": tally.rate,
                    "frequency_reason": tally.frequency_reason,
                }
                for tally in self.responses
            ],
            "actor_states_known": self.actor_states_known,
            "facing_states_known": self.facing_states_known,
            "uncertainty": {
                "assumed_icc": self.assumed_icc,
                "icc_source": "declared_assumption",
                "cluster_count_proxy": self.sample.clusters,
            },
            "scope_note": self.scope_note,
            "notes": list(self.notes),
        }


def _metric_total(db: Any, metric: str, filters: Mapping[str, Any], cutoff: Cutoff | None = None) -> int:
    """One count metric over a population, summed over its rows."""
    result = run_query(db, Query(metric=metric, filters=dict(filters), cutoff=cutoff))
    return sum(int(row.value or 0) for row in result.rows)


def _window(
    db: Any,
    filters: Mapping[str, Any],
    cutoff: Cutoff | None = None,
) -> tuple[str | None, str | None]:
    """The first and last hand time the population actually covers."""
    start = run_query(db, Query(metric="window_start", filters=dict(filters), cutoff=cutoff))
    end = run_query(db, Query(metric="window_end", filters=dict(filters), cutoff=cutoff))
    first = start.rows[0].value if start.rows else None
    last = end.rows[0].value if end.rows else None
    return (
        None if first is None else str(first),
        None if last is None else str(last),
    )


def _tally(
    db: Any,
    filters: Mapping[str, Any],
    response: str,
    sample: ClusterSample,
    icc: float,
    cutoff: Cutoff | None = None,
) -> ResponseTally:
    """One outcome of the population, with its cluster-adjusted interval."""
    metric = RESPONSE_METRICS.get(response)
    if metric is None:
        raise KeyError(f"unknown response {response!r}; known: {sorted(RESPONSE_METRICS)}")
    result = run_query(db, Query(metric=metric, filters=dict(filters), cutoff=cutoff))
    opportunities = None if any(row.frequency_reason == "missing_denominator" for row in result.rows) else sum(
        row.opportunities for row in result.rows
    )
    actions = None if any(row.frequency_reason == "missing_numerator" for row in result.rows) else sum(
        row.actions for row in result.rows
    )
    _, reason = binary_frequency(actions, opportunities)
    return ResponseTally(
        response=response,
        actions=actions,
        opportunities=opportunities,
        interval=sample.interval(actions, icc=icc) if reason is None and sample.uncertainty_available else None,
    )


def _notes(
    sample: ClusterSample,
    responses: Sequence[ResponseTally],
    facing_known: int,
    actor_known: int,
    scope_note: str,
) -> tuple[str, ...]:
    """The caveats a reader needs, in the order they change the answer."""
    notes: list[str] = []
    if scope_note:
        notes.append(scope_note)
    notes.append(
        "The population is conditioned on the betting that created the opportunity, the hero's "
        "own bets included when the hero is the bettor. These are observed responses to those "
        "bets, never the responses a different betting policy would have produced.",
    )
    if not sample.uncertainty_available:
        notes.append(unavailable_note(sample))
    if sample.decisions and facing_known < sample.decisions:
        notes.append(
            f"Showdown censoring: {sample.decisions - facing_known} of {sample.decisions} "
            "decisions have no known bettor hand state, so no feature-conditioned cut covers them.",
        )
    if sample.decisions and actor_known < sample.decisions:
        notes.append(
            f"Actor cards unknown for {sample.decisions - actor_known} of {sample.decisions} "
            "decisions: the actor folded without showing, or the hand was never classified.",
        )
    if any(tally.frequency_reason == "no_opportunity" for tally in responses):
        empty = ", ".join(tally.response for tally in responses if tally.frequency_reason == "no_opportunity")
        notes.append(
            f"No opportunity for {empty} in this population: an absent outcome is not a 0% rate.",
        )
    for reason in ("missing_denominator", "missing_numerator"):
        missing = ", ".join(tally.response for tally in responses if tally.frequency_reason == reason)
        if missing:
            notes.append(f"Rate unavailable for {missing} ({reason}).")
    if 0 < sample.decisions < SPARSE_DECISIONS or (0 < sample.clusters < 3):  # noqa: PLR2004 - two clusters is the floor
        notes.append(
            f"Sparse sample: {sample.decisions} decisions from {sample.clusters} independent "
            "clusters. Read the counts, not the percentages.",
        )
    notes.append(f"The breakeven of a pure bluff is a {REFERENCE_LABEL}.")
    return tuple(notes)


def evidence_for_query(
    db: Any,
    query: Query,
    *,
    study_id: str = "",
    responses: Sequence[str] = DEFAULT_RESPONSES,
    icc: float = DEFAULT_ICC,
) -> StudyEvidence:
    """Collect the population of one query into rates, counts and caveats.

    The query's cutoff is threaded into every sub-query: an evidence block
    computed behind a point-in-time bound that forgot the bound would describe
    a population the reader cannot reproduce (#985, #1061).
    """
    filters = dict(query.filters)
    cutoff = query.cutoff
    sample = ClusterSample(
        decisions=_metric_total(db, "opportunities", filters, cutoff),
        hands=_metric_total(db, "hands", filters, cutoff),
        players=_metric_total(db, "players", filters, cutoff),
        sessions=_metric_total(db, "sessions", filters, cutoff),
    )
    window_start, window_end = _window(db, filters, cutoff)
    tallies = tuple(_tally(db, filters, response, sample, icc, cutoff) for response in responses)
    facing_known = sum(
        row.opportunities
        for row in run_query(
            db,
            Query(
                metric="opportunities",
                filters={**filters, "facing_hand_state_known": True},
                cutoff=cutoff,
            ),
        ).rows
    )
    actor_known = sum(
        row.opportunities
        for row in run_query(
            db,
            Query(metric="opportunities", filters={**filters, "hand_state_known": True}, cutoff=cutoff),
        ).rows
    )
    scope = rb.population_scope(db, query)
    scope_note = scope.describe()
    return StudyEvidence(
        study_id=study_id,
        sample=sample,
        window_start=window_start,
        window_end=window_end,
        responses=tallies,
        actor_states_known=actor_known,
        facing_states_known=facing_known,
        scope_note=scope_note,
        notes=_notes(sample, tallies, facing_known, actor_known, scope_note),
        assumed_icc=icc,
    )


def study_evidence(
    db: Any,
    study: StudySpec,
    *,
    responses: Sequence[str] = DEFAULT_RESPONSES,
    icc: float = DEFAULT_ICC,
) -> StudyEvidence:
    """The evidence of a study's canonical population."""
    return evidence_for_query(
        db,
        study.population_query(),
        study_id=study.id,
        responses=responses,
        icc=icc,
    )


def format_evidence(evidence: StudyEvidence) -> str:
    """The evidence as the lines a reader sees above a study's panels."""
    lines = [
        f"{evidence.study_id or 'population'}: {evidence.sample.describe()}",
    ]
    if evidence.window_start or evidence.window_end:
        lines.append(f"window: {evidence.window_start or '?'} to {evidence.window_end or '?'}")
    lines.extend(tally.as_text() for tally in evidence.responses)
    lines.extend(f"- {note}" for note in evidence.notes)
    return "\n".join(lines)


__all__ = [
    "DEFAULT_RESPONSES",
    "RESPONSE_METRICS",
    "SPARSE_DECISIONS",
    "ResponseTally",
    "StudyEvidence",
    "evidence_for_query",
    "format_evidence",
    "study_evidence",
]
