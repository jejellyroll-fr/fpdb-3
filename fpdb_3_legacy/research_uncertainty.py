"""How much a population's rate can be trusted (#1060).

A frequency over poker decisions is quoted as a number and read as a fact. Two
things decide whether it is one: how many decisions it was computed over, and
how many *independent* things those decisions came from. Decisions inside one
session, and hands played by one player, are not independent draws: a player who
folds too much does it over and over, so 400 decisions from four regulars are
closer to four observations than to four hundred.

This module is the arithmetic, and nothing else:

* :func:`wilson_interval` -- the ordinary binomial interval, which is what a
  sample of *independent* decisions would justify;
* :func:`design_effect` -- the inflation a clustered sample needs, from the
  average cluster size and an intra-cluster correlation the caller declares;
* :func:`clustered_interval` -- the two combined, over the cluster counts a
  study actually knows (players, sessions), and ``None`` when it knows none.

``None`` is a real answer here and callers must print it: an uncertainty that
cannot be computed is reported as unavailable, never as a narrow interval that
would make a rumour look measured. The correlation coefficient is an assumption,
so it is a required argument at the top -- :data:`DEFAULT_ICC` carries the one
this codebase uses, with its rationale, rather than hiding a default inside the
formula.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Final

#: The intra-cluster correlation the shipped intervals assume. It is a declared
#: assumption, not a measurement: decisions inside one session share a table, a
#: stack depth and a mood, and poker studies generally land in the 0.02-0.10
#: range for such clustering. 0.05 sits in the middle of it, so an interval is
#: widened by the clustering without being widened into uselessness.
DEFAULT_ICC: Final = 0.05

#: The confidence level every interval in this module is quoted at.
DEFAULT_LEVEL: Final = 0.95


@dataclass(frozen=True)
class Interval:
    """One interval over a rate, with the method that produced it."""

    low: float
    high: float
    level: float
    method: str

    def as_text(self) -> str:
        """The interval in percent, with its level and method."""
        return f"{self.low * 100:.1f}%-{self.high * 100:.1f}% ({self.level * 100:.0f}%, {self.method})"


def _z_for(level: float) -> float:
    if not 0.0 < level < 1.0:
        raise ValueError(f"a confidence level is strictly between 0 and 1, not {level!r}")
    return NormalDist().inv_cdf(0.5 + level / 2.0)


def wilson_interval(successes: int, trials: int, *, level: float = DEFAULT_LEVEL) -> Interval | None:
    """The binomial interval for ``successes`` out of ``trials``, or ``None``.

    Wilson rather than the textbook normal approximation because poker rates sit
    near 0% and 100% often enough that the normal approximation reports negative
    or above-certain bounds. Zero trials is no answer at all, and this says so.
    """
    if trials < 0 or successes < 0 or successes > trials:
        raise ValueError(f"impossible count: {successes} of {trials}")
    if trials == 0:
        return None
    return _wilson_proportion(successes / trials, trials, level, "Wilson")


def _wilson_proportion(proportion: float, trials: float, level: float, method: str) -> Interval:
    """Keep the observed proportion when the effective sample size is fractional."""
    z = _z_for(level)
    denominator = 1.0 + z * z / trials
    centre = (proportion + z * z / (2 * trials)) / denominator
    spread = z * math.sqrt(proportion * (1 - proportion) / trials + z * z / (4 * trials * trials)) / denominator
    return Interval(
        low=max(0.0, centre - spread),
        high=min(1.0, centre + spread),
        level=level,
        method=method,
    )


def design_effect(decisions: int, clusters: int, *, icc: float = DEFAULT_ICC) -> float | None:
    """How much a clustered sample inflates the variance of its rate.

    ``1 + (m - 1) * icc`` with ``m`` the average cluster size, which is the
    standard design effect for equal-sized clusters. Unequal cluster sizes would
    need the sizes themselves, and a caller that has them should use
    :func:`clustered_interval` with the count it trusts most.
    """
    if decisions < 0 or clusters < 0:
        raise ValueError(f"impossible cluster counts: {decisions} decisions, {clusters} clusters")
    if not 0.0 <= icc < 1.0:
        raise ValueError(f"an intra-cluster correlation is in [0, 1), not {icc!r}")
    if decisions == 0 or clusters == 0:
        return None
    if clusters > decisions:
        raise ValueError("the number of clusters cannot exceed the number of decisions")
    return 1.0 + (decisions / clusters - 1.0) * icc


def clustered_interval(
    successes: int,
    trials: int,
    clusters: int,
    *,
    icc: float = DEFAULT_ICC,
    level: float = DEFAULT_LEVEL,
) -> Interval | None:
    """The interval of a rate whose decisions are not independent, or ``None``.

    The proportion is kept and the *sample size* is divided by the design
    effect, which is what widens the interval for dependence. ``None`` means the
    caller cannot say how many clusters there were, which is a limit of the data
    rather than a narrow answer.
    """
    if successes < 0 or trials < 0 or successes > trials:
        raise ValueError(f"impossible count: {successes} of {trials}")
    effect = design_effect(trials, clusters, icc=icc)
    if effect is None:
        return None
    effective = trials / effect
    if effective <= 0:
        return None
    return _wilson_proportion(
        successes / trials,
        effective,
        level,
        f"Wilson, {clusters} clusters, assumed ICC {icc:.2f}",
    )


@dataclass(frozen=True)
class ClusterSample:
    """The sample a population's rate came from: decisions and what they came from.

    ``sessions`` may be zero: a database whose hands were never grouped into
    sessions has no session count, and a study must say so rather than assume
    one decision is one session.
    """

    decisions: int
    hands: int
    players: int
    sessions: int

    @property
    def clusters(self) -> int:
        """A conservative proxy for the cluster count used in the adjustment.

        The smaller of players and sessions: a session belongs to one player, so
        dependence is at least as strong along the player axis, and the smaller
        count is the conservative one.
        """
        available = [count for count in (self.players, self.sessions) if count > 0]
        return min(self.decisions, *available) if available else 0

    @property
    def uncertainty_available(self) -> bool:
        """Whether an interval can be computed at all from these counts."""
        return self.decisions > 0 and self.clusters > 0

    def interval(
        self,
        successes: int,
        *,
        icc: float = DEFAULT_ICC,
        level: float = DEFAULT_LEVEL,
    ) -> Interval | None:
        """The cluster-adjusted interval of one outcome in this sample."""
        return clustered_interval(successes, self.decisions, self.clusters, icc=icc, level=level)

    def describe(self) -> str:
        """One line naming the sample, or what is missing from it."""
        parts = [f"{self.decisions} decisions", f"{self.hands} hands", f"{self.players} players"]
        if self.sessions:
            parts.append(f"{self.sessions} sessions")
        else:
            parts.append("sessions not recorded")
        return ", ".join(parts)


def unavailable_note(sample: ClusterSample) -> str:
    """Why an interval cannot be quoted for this sample, in words."""
    if sample.decisions == 0:
        return "No uncertainty: the population is empty."
    if sample.clusters == 0:
        return (
            "Uncertainty unavailable: this database records neither the players nor the sessions "
            "behind these decisions, so they cannot be treated as independent draws."
        )
    return ""


__all__ = [
    "DEFAULT_ICC",
    "DEFAULT_LEVEL",
    "ClusterSample",
    "Interval",
    "clustered_interval",
    "design_effect",
    "unavailable_note",
    "wilson_interval",
]
