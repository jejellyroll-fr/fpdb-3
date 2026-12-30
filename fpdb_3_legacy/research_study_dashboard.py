"""Synchronized state and execution model for one Poker Study dashboard (#361)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from .analytics_query import FILTERS, IMPLIED_NUMERATORS, METRICS, Query, run_query
from .hand_state_composition import DIMENSIONS as COMPOSITION_DIMENSIONS
from .i18n import gettext as _
from .research_drilldown import DrillContext
from .research_evidence import DEFAULT_RESPONSES, StudyEvidence, evidence_for_query
from .research_studies import CompiledStudyPanel, StudySpec, StudyUnavailable, execute_panel
from .research_study_explorer import StudySelection
from .stack_depth_buckets import (
    STACK_DEPTH_BUCKETS,
    STACK_DEPTH_LABELS,
    UNKNOWN_STACK_BUCKET,
    mixes_stack_depths,
)

#: The dimension a tournament study breaks stack depth down by.
STACK_DEPTH_DIMENSION: Final = "effective_stack_bucket"

COMPARISON_HERO: Final = "hero"
COMPARISON_FIELD: Final = "field"
COMPARISON_HERO_VS_FIELD: Final = "hero_vs_field"
COMPARISON_MODES: Final[tuple[str, ...]] = (
    COMPARISON_HERO,
    COMPARISON_FIELD,
    COMPARISON_HERO_VS_FIELD,
)


@dataclass(frozen=True)
class CrossFilter:
    """One explicit, removable narrowing shared by every dashboard panel."""

    name: str
    value: Any
    label: str


@dataclass(frozen=True)
class DashboardState:
    """The complete navigable state of a Study page."""

    study_id: str
    base_filters: Mapping[str, Any]
    variable_values: Mapping[str, Any]
    comparison: str
    active_panel: str
    cross_filters: tuple[CrossFilter, ...] = ()
    focus_filters: Mapping[str, Any] = field(default_factory=dict)
    min_sample: int = 0
    dimension_overrides: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DashboardComparison:
    """The same panel result for Hero and Field, with no ambiguous merge."""

    hero: Any
    field: Any


@dataclass(frozen=True)
class SampleStatus:
    """Counts for one requested population, before any text is formatted."""

    opportunities: int | None
    actions: int | None = None
    classified: int | None = None
    minimum: int = 0

    @property
    def state(self) -> str:
        if self.opportunities is None:
            return "unknown"
        if self.opportunities == 0:
            return "empty"
        if self.opportunities < self.minimum:
            return "low"
        return "available"

    @property
    def zero_actions(self) -> bool:
        return self.opportunities is not None and self.opportunities > 0 and self.actions == 0

    @property
    def partial_coverage(self) -> bool:
        return (
            self.opportunities is not None
            and self.classified is not None
            and 0 <= self.classified < self.opportunities
        )


def sample_status(result: Any, minimum: int = 0) -> SampleStatus:
    """Read the population count, keeping classification and action counts separate."""
    def count(value: Any) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    if hasattr(result, "classified") and hasattr(result, "total"):
        return SampleStatus(count(result.total), classified=count(result.classified), minimum=minimum)
    if hasattr(result, "total_opportunities"):
        metric = getattr(getattr(result, "compiled", None), "metric", None)
        spec = METRICS.get("frequency" if metric in IMPLIED_NUMERATORS else str(metric))
        actions = count(getattr(result, "total_actions", None)) if spec and spec.frequency else None
        return SampleStatus(count(result.total_opportunities), actions=actions, minimum=minimum)
    if hasattr(result, "total") and hasattr(result.total, "opportunities"):
        return SampleStatus(count(result.total.opportunities), minimum=minimum)
    if hasattr(result, "total_matches"):
        return SampleStatus(count(result.total_matches), minimum=minimum)
    return SampleStatus(None, minimum=minimum)


class StudyDashboardModel:
    """Own one canonical population and derive every panel from it."""

    def __init__(
        self,
        selection: StudySelection,
        *,
        min_sample: int | None = None,
        initial_panel_id: str | None = None,
    ) -> None:
        if not selection.available:
            raise ValueError(selection.unavailable_reason or "study is unavailable")
        self.selection = selection
        self._minimum_override = min_sample
        self._review_population_locked = False
        filters = dict(selection.effective_filters)
        side = filters.pop("hero", None)
        self._study = replace(selection.study, base_filters=filters)
        default_panel = (
            initial_panel_id
            if initial_panel_id is not None
            else (self._study.default_panel or self._study.panels[0].id)
        )
        if default_panel not in self.panel_ids():
            raise KeyError(f"Unknown dashboard panel {default_panel!r}")
        if initial_panel_id is not None:
            self._require_available_panel(default_panel, with_cross_filters=False)
        elif not self._study.panel(default_panel).available:
            default_panel = next(
                (panel.id for panel in self._study.panels if self._study.panel(panel.id).available),
                default_panel,
            )
            self._require_available_panel(default_panel, with_cross_filters=False)
        if side is True:
            default_comparison = COMPARISON_HERO
        elif side is False:
            default_comparison = COMPARISON_FIELD
        else:
            default_comparison = COMPARISON_HERO_VS_FIELD if self._study.default_comparison else COMPARISON_HERO
        self._state = DashboardState(
            study_id=self._study.id,
            base_filters=dict(self._study.base_filters),
            variable_values=dict(selection.variable_values),
            comparison=default_comparison,
            active_panel=default_panel,
            min_sample=self._study.min_sample or 0 if min_sample is None else min_sample,
        )
        self._cache: dict[str, Any] = {}

    def population_note(self) -> str | None:
        """Explain the intersection of a named player and the Field population."""
        player = self._state.base_filters.get("player")
        if player and self._state.comparison != COMPARISON_HERO:
            return _(
                "Field includes only non-Hero decisions for {player}. "
                "If this name identifies Hero, the Field population is empty."
            ).format(player=player)
        return None

    @property
    def study(self) -> StudySpec:
        return self._study

    @property
    def state(self) -> DashboardState:
        return self._state

    @property
    def base_filters(self) -> Mapping[str, Any]:
        """The exact population every panel starts from."""
        return self._state.base_filters

    @property
    def minimum_override(self) -> int | None:
        """Return the explicit threshold, preserving per-panel defaults otherwise."""
        return self._minimum_override

    def panel_ids(self) -> tuple[str, ...]:
        return tuple(panel.id for panel in self._study.panels)

    def panel_titles(self) -> dict[str, str]:
        return {panel.id: panel.title for panel in self._study.panels}

    def panel(self, panel_id: str, *, with_cross_filters: bool = True) -> CompiledStudyPanel:
        """Compile a panel after applying the current explicit cross-filters."""
        compiled = self._study.panel(panel_id)
        if not with_cross_filters:
            return compiled
        filters = dict(compiled.query.filters)
        for cross_filter in self._state.cross_filters:
            if cross_filter.name in filters and filters[cross_filter.name] != cross_filter.value:
                raise ValueError(
                    f"cross-filter {cross_filter.name!r}={cross_filter.value!r} conflicts with "
                    f"the study population {cross_filter.name!r}={filters[cross_filter.name]!r}",
                )
            filters[cross_filter.name] = cross_filter.value
        query = replace(compiled.query, filters=filters)
        dimension = self._state.dimension_overrides.get(panel_id, compiled.dimension)
        return replace(
            compiled,
            query=query,
            dimension=dimension,
            base_filters=dict(self._state.base_filters),
        )

    def panel_query(self, panel_id: str) -> Query:
        """Return the query used by a panel, useful for drill-down and tests."""
        return self.panel(panel_id).query

    def population_fingerprint(self) -> str:
        """Identify the shared spot population independently of its panel."""
        return json.dumps(
            {"study_id": self._state.study_id, "base_filters": dict(self._state.base_filters)},
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )

    def evidence(self, db: Any, *, responses: Sequence[str] | None = None) -> StudyEvidence:
        """The population's counts, sample, window and caveats (#1060).

        The filters are the shared ones every panel starts from, plus the current
        cross-filters, so the evidence describes the population the reader is
        looking at rather than the study's default one.
        """
        filters = dict(self._state.base_filters)
        if self._state.comparison != COMPARISON_HERO_VS_FIELD:
            filters["hero"] = self._state.comparison == COMPARISON_HERO
        for cross_filter in self._state.cross_filters:
            filters[cross_filter.name] = cross_filter.value
        return evidence_for_query(
            db,
            Query(metric="opportunities", filters=filters),
            study_id=self._study.id,
            responses=responses or DEFAULT_RESPONSES,
        )

    def side_query(self, panel_id: str, hero: bool) -> Query:
        """The exact Hero or Field query used by a comparison panel."""
        query = self.panel_query(panel_id)
        return replace(query, filters={**query.filters, "hero": hero})

    def drill_context(self, panel_id: str | None = None) -> DrillContext:
        """The Hero and Field hands behind one panel, as one re-askable context.

        The panel query already carries the study population, the variables and
        every visible cross-filter, so a selection made on a chart reaches both
        sides of the drill by the same route the panel itself took -- and the
        sides then differ in ``hero`` alone (#366).
        """
        chosen = panel_id or self._state.active_panel
        compiled = self.panel(chosen)
        filters = dict(compiled.query.filters)
        for name, value in self._state.focus_filters.items():
            if name in filters and filters[name] != value:
                raise ValueError(
                    f"focus filter {name!r}={value!r} conflicts with the study population "
                    f"{name!r}={filters[name]!r}",
                )
            filters[name] = value
        query = replace(compiled.query, filters=filters)
        labels = [item.label for item in self._state.cross_filters]
        labels.extend(f"{name}={value}" for name, value in self._state.focus_filters.items())
        crosses = ", ".join(labels)
        title = self.panel_titles().get(chosen, chosen)
        return DrillContext(
            query=query,
            label=f"{self._study.title} · {title}" + (f" · {crosses}" if crosses else ""),
            allowed_sides=("hero",) if self._review_population_locked and any(
                item.name in {"hand_tag_any", "hand_tag_all", "favorite", "review_status"}
                for item in self._state.cross_filters
            ) else ("hero", "field"),
        )

    def set_focus_filters(self, filters: Mapping[str, Any] | None) -> None:
        """Set a drill-down focus without changing chart populations.

        A focused response bin must retain the distribution's original
        denominator on the dashboard while still narrowing the source hands
        pane to the bin that led the reader here.
        """
        self._state = replace(self._state, focus_filters=dict(filters or {}))

    def stack_depth_note(
        self,
        db: Any,
        panel_id: str | None = None,
        *,
        hero: bool | None = None,
    ) -> str | None:
        """Say when a headline averages depths that are different games (#369).

        A tournament answer that folds 12 big blinds in with 60 is not one
        answer, it is the mean of two: below 25bb a raise is a commitment
        decision and above it an opening range. The check costs one grouped
        count, and only for a study that declares itself a tournament one --
        a cash study's stacks are a distribution, not a regime change.

        ``None`` when there is nothing to warn about, including when stack
        depth *is* the breakdown axis: a panel that shows the bands separately
        is not averaging them.
        """
        chosen = panel_id or self._state.active_panel
        compiled = self.panel(chosen)
        if not compiled.base_filters.get("tournament"):
            return None
        if STACK_DEPTH_DIMENSION in compiled.query.group_by:
            return None
        counts = self.stack_depth_spread(db, chosen, hero=hero)
        if not mixes_stack_depths(counts):
            return None
        # The bands in depth order rather than by size, and without the
        # unrecorded ones: the point is the spread, not a leaderboard, and a
        # decision with no recorded depth is not one of the depths in it.
        ordered = [
            (band, counts[band])
            for band in STACK_DEPTH_BUCKETS
            if band in counts and band != UNKNOWN_STACK_BUCKET
        ]
        named = ", ".join(
            f"{STACK_DEPTH_LABELS.get(band, band)} ({count})" for band, count in ordered
        )
        return (
            "This answer averages stack depths that play differently: "
            f"{named}. Break down by stack depth, or narrow to one band, "
            "before reading the headline as one number."
        )

    def stack_depth_spread(
        self,
        db: Any,
        panel_id: str | None = None,
        *,
        hero: bool | None = None,
    ) -> dict[str, int]:
        """How the panel's population divides across the stack-depth bands."""
        compiled = self.panel(panel_id or self._state.active_panel)
        filters = dict(compiled.query.filters)
        if hero is not None:
            filters["hero"] = hero
        query = replace(
            compiled.query,
            filters=filters,
            metric="opportunities",
            numerator={},
            group_by=(STACK_DEPTH_DIMENSION,),
        )
        result = run_query(db, query)
        return {
            str(row.group[STACK_DEPTH_DIMENSION]): int(row.opportunities)
            for row in result.rows
            if row.opportunities
        }

    def set_active_panel(self, panel_id: str) -> None:
        if panel_id not in self.panel_ids():
            raise KeyError(f"Unknown dashboard panel {panel_id!r}; known: {list(self.panel_ids())}")
        self._require_available_panel(panel_id)
        self._state = replace(self._state, active_panel=panel_id)

    def _require_available_panel(self, panel_id: str, *, with_cross_filters: bool = True) -> None:
        """Reject an incompatible panel before changing state or starting a worker."""
        compiled = self.panel(panel_id, with_cross_filters=with_cross_filters)
        if not compiled.available:
            raise StudyUnavailable(compiled.unavailable_reason or "Panel unavailable")

    def set_comparison(self, comparison: str) -> None:
        if comparison not in COMPARISON_MODES:
            raise ValueError(f"Unknown comparison mode {comparison!r}; known: {list(COMPARISON_MODES)}")
        if self._review_population_locked and comparison != COMPARISON_HERO and any(
            item.name in {"hand_tag_any", "hand_tag_all", "favorite", "review_status"}
            for item in self._state.cross_filters
        ):
            raise ValueError("Clear the manual review filter before changing the population.")
        self._state = replace(self._state, comparison=comparison)

    def set_min_sample(self, min_sample: int) -> None:
        if min_sample < 0:
            raise ValueError("minimum sample must not be negative")
        self._minimum_override = min_sample
        self._state = replace(self._state, min_sample=min_sample)

    def panel_minimum(self, panel_id: str | None = None) -> int:
        """Use the declared panel threshold unless the caller overrides it."""
        if self._minimum_override is not None:
            return self._minimum_override
        return self.panel(panel_id or self._state.active_panel).min_sample

    def set_panel_dimension(self, panel_id: str, dimension: str) -> None:
        """Switch a hand-strength composition without rebuilding the study."""
        compiled = self._study.panel(panel_id)
        if compiled.kind != "hand_strength":
            raise ValueError(f"Panel {panel_id!r} does not expose hand-state dimensions")
        if dimension not in COMPOSITION_DIMENSIONS:
            raise ValueError(
                f"Unknown hand-state dimension {dimension!r}; known: {sorted(COMPOSITION_DIMENSIONS)}",
            )
        dimensions = dict(self._state.dimension_overrides)
        dimensions[panel_id] = dimension
        self._state = replace(self._state, dimension_overrides=dimensions)
        self._cache.clear()

    def set_variable(self, name: str, value: Any) -> None:
        """Change one declared variable and invalidate all derived panel work."""
        if name not in self._study.variables:
            raise ValueError(f"Values are not declared by {self._study.id}: {[name]}")
        variables = dict(self._state.variable_values)
        if value in (None, "", "any"):
            variables.pop(name, None)
        else:
            variables[name] = value
        base_filters = dict(self.selection.study.base_filters)
        for context_name, context_value in self.selection.context_filters.items():
            if context_name != "hero" and context_value not in (None, "", "any"):
                base_filters[context_name] = context_value
        base_filters.update(variables)
        base_filters.pop("hero", None)
        self._study = replace(self._study, base_filters=base_filters)
        self._state = replace(
            self._state,
            base_filters=base_filters,
            variable_values=variables,
        )

    def add_cross_filter(self, name: str, value: Any, label: str | None = None) -> CrossFilter:
        """Add a temporary, visible filter; adding the same key replaces it."""
        if name == "hero":
            raise ValueError("Choose Hero or Field with the population selector")
        if name not in FILTERS:
            raise ValueError(f"Unknown cross-filter {name!r}")
        # ``None`` means "no filter" to the query API. A chart's Unknown bin
        # means an explicit SQL NULL predicate, so preserve that distinction
        # in the dashboard state instead of displaying a filter that changes
        # nothing.
        if value is None:
            value = {"is_null": True}
        if name in self._state.base_filters and self._state.base_filters[name] != value:
            raise ValueError(
                f"cross-filter {name!r}={value!r} conflicts with the study population "
                f"{name!r}={self._state.base_filters[name]!r}",
            )
        cross_filter = CrossFilter(name, value, label or f"{name}={value}")
        filters = tuple(item for item in self._state.cross_filters if item.name != name)
        self._state = replace(self._state, cross_filters=(*filters, cross_filter))
        return cross_filter

    def remove_cross_filter(self, name: str) -> None:
        self._state = replace(
            self._state,
            cross_filters=tuple(item for item in self._state.cross_filters if item.name != name),
        )

    def clear_cross_filters(self) -> None:
        self._state = replace(self._state, cross_filters=())

    def fingerprint(self, panel_id: str | None = None) -> str:
        """Stable cache key for one panel and the full dashboard context."""
        payload = {
            "study_id": self._state.study_id,
            "panel_id": panel_id or self._state.active_panel,
            "base_filters": dict(self._state.base_filters),
            "variables": dict(self._state.variable_values),
            "comparison": self._state.comparison,
            "cross_filters": [item.__dict__ for item in self._state.cross_filters],
            "min_sample": self._state.min_sample,
            "minimum_override": self._minimum_override,
            "dimension_overrides": dict(self._state.dimension_overrides),
        }
        return json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))

    def evidence_fingerprint(self) -> str:
        """Stable key for the evidence of the population on screen (#1060).

        The evidence is about the population, not about one panel, so the panel
        id is deliberately absent. A comparison change can change the
        population, so it is included in the key.
        """
        payload = {
            "study_id": self._state.study_id,
            "base_filters": dict(self._state.base_filters),
            "comparison": self._state.comparison,
            "variables": dict(self._state.variable_values),
            "cross_filters": [item.__dict__ for item in self._state.cross_filters],
        }
        return json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))

    def execute_panel(self, db: Any, panel_id: str | None = None) -> Any:
        """Execute one panel, or both sides when the study is in comparison mode."""
        chosen = panel_id or self._state.active_panel
        compiled = self.panel(chosen)
        minimum = self.panel_minimum(chosen)
        if self._state.comparison == COMPARISON_HERO_VS_FIELD:
            return DashboardComparison(
                hero=self._execute_side(db, compiled, True, minimum),
                field=self._execute_side(db, compiled, False, minimum),
            )
        hero = self._state.comparison == COMPARISON_HERO
        return self._execute_side(db, compiled, hero, minimum)

    def execute_cached(self, db: Any, panel_id: str | None = None) -> Any:
        key = self.fingerprint(panel_id)
        if key not in self._cache:
            self._cache[key] = self.execute_panel(db, panel_id)
        return self._cache[key]

    def invalidate_cache(self) -> None:
        self._cache.clear()

    @staticmethod
    def _execute_side(db: Any, compiled: CompiledStudyPanel, hero: bool, min_sample: int) -> Any:
        filters = dict(compiled.query.filters)
        filters["hero"] = hero
        query = replace(compiled.query, filters=filters)
        return execute_panel(
            db,
            replace(compiled, query=query, base_filters=filters),
            min_sample=min_sample,
        )


__all__ = [
    "COMPARISON_FIELD",
    "COMPARISON_HERO",
    "COMPARISON_HERO_VS_FIELD",
    "COMPARISON_MODES",
    "STACK_DEPTH_DIMENSION",
    "CrossFilter",
    "DashboardComparison",
    "DashboardState",
    "DrillContext",
    "SampleStatus",
    "StudyDashboardModel",
    "sample_status",
]
