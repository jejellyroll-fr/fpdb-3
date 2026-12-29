"""Presentation evidence for Study Explorer panels, without issuing queries.

Readiness is determined from compiled metadata. Sample and classification
coverage are only known after the panel has executed. The dashboard owns
execution and rejects obsolete worker completions before rendering.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .research_studies import CompiledStudyPanel
from .research_study_dashboard import (
    COMPARISON_FIELD,
    COMPARISON_HERO,
    COMPARISON_HERO_VS_FIELD,
    DashboardComparison,
    SampleStatus,
    sample_status,
)


@dataclass(frozen=True)
class PanelReadiness:
    """What can be established before executing a panel."""

    state: Literal["incompatible", "unsupported", "pending"]
    minimum: int
    reason: str | None = None
    recovery: Literal["change_context", "choose_panel", "open_panel"] = "open_panel"


def panel_readiness(panel: CompiledStudyPanel, context_reason: str | None = None) -> PanelReadiness:
    """Explain metadata compatibility without measuring the population."""
    if context_reason:
        return PanelReadiness("incompatible", panel.min_sample, context_reason, "change_context")
    if not panel.available:
        return PanelReadiness("unsupported", panel.min_sample, panel.unavailable_reason, "choose_panel")
    return PanelReadiness("pending", panel.min_sample)


@dataclass(frozen=True)
class SideCoverage:
    """One population, with its sample and optional classified subset."""

    side: str
    sample: SampleStatus
    unit: Literal["decisions", "hands"]
    distinct_hands: int | None = None

    @property
    def classification(self) -> str:
        """Classification is independent of the population threshold."""
        if (
            self.sample.classified is None
            or self.sample.opportunities is None
            or self.sample.classified > self.sample.opportunities
        ):
            return "unknown"
        if not self.sample.opportunities:
            return "empty"
        if self.sample.classified == 0:
            return "none"
        return "partial" if self.sample.partial_coverage else "complete"

    @property
    def classified_state(self) -> str:
        """Threshold applied to known classifications, when supplied."""
        classified = self.sample.classified if self.classification != "unknown" else None
        return SampleStatus(classified, minimum=self.sample.minimum).state


@dataclass(frozen=True)
class PanelCoverage:
    """Evidence for the current request only. Non-ready states have no counts."""

    state: Literal["loading", "error", "unavailable", "stale", "ready"]
    sides: tuple[SideCoverage, ...] = ()
    reason: str | None = None


def _side_coverage(result: Any, minimum: int, side: str) -> SideCoverage:
    sample = sample_status(result, minimum)
    # DrillPage.total_matches counts decisions. Its separate total_hands is the
    # number of distinct hands displayed, and must never replace that count.
    distinct_hands = getattr(result, "total_hands", None)
    if not isinstance(distinct_hands, int) or isinstance(distinct_hands, bool) or distinct_hands < 0:
        distinct_hands = None
    unit: Literal["decisions", "hands"] = "decisions"
    if hasattr(result, "total_matches") and distinct_hands is None:
        unit = "hands"
        # A decision threshold cannot be applied to a hand-only count.
        sample = sample_status(result, 0)
    return SideCoverage(side, sample, unit, distinct_hands)


def panel_coverage(
    result: Any = None,
    minimum: int = 0,
    *,
    comparison: str | None = None,
    phase: Literal["loading", "error", "unavailable", "stale", "ready"] = "ready",
    generation: int | None = None,
    current_generation: int | None = None,
    reason: str | None = None,
) -> PanelCoverage:
    """Describe completed numeric results, rejecting late responses.

    ``comparison`` supplies the selected side for single-side results. A paired
    DashboardComparison carries its own sides. ``generation`` should be the
    worker serial and ``current_generation`` the current dashboard serial.
    """
    if minimum < 0:
        raise ValueError("minimum sample must not be negative")
    if phase not in ("loading", "error", "unavailable", "stale", "ready"):
        raise ValueError(f"unknown panel phase {phase!r}")
    if current_generation is not None and generation != current_generation:
        return PanelCoverage("stale")
    if phase != "ready":
        return PanelCoverage(phase, reason=reason)
    sides: tuple[SideCoverage, ...]
    if isinstance(result, DashboardComparison):
        sides = (
            _side_coverage(result.hero, minimum, COMPARISON_HERO),
            _side_coverage(result.field, minimum, COMPARISON_FIELD),
        )
    else:
        if comparison not in (None, COMPARISON_HERO, COMPARISON_FIELD, COMPARISON_HERO_VS_FIELD):
            raise ValueError(f"unknown comparison {comparison!r}")
        if comparison == COMPARISON_HERO_VS_FIELD:
            raise ValueError("paired comparison requires both results")
        sides = (_side_coverage(result, minimum, comparison or "selected"),)
    return PanelCoverage("ready", sides)


__all__ = ["PanelReadiness", "SideCoverage", "PanelCoverage", "panel_readiness", "panel_coverage"]
