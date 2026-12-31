"""Capability-checked navigation to a locally prepared matched comparison.

Preparation belongs to the reference and population providers. This adapter
never broadens a study selection or creates a strategy from field observations.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import replace
from typing import Any

from fpdb_3_legacy.research_matched_frequency import DecisionContext
from fpdb_3_legacy.research_scoped_frequency import ScopedFrequency
from fpdb_3_legacy.study_navigation import Destination, NavigationUnavailable, RouteTarget, Side, StudyRoute


class PreparedMatchedProvider:
    """Bind one verified result to the study and public filters that produced it.

    The owner must replace this provider when its data or reference changes.
    The replay callback must verify the source decision before seeking.
    """

    def __init__(
        self, result: ScopedFrequency, *, study_id: str, panel_id: str, profile: str,
        version: str, replay: Callable[[DecisionContext], bool],
    ) -> None:
        if not all((study_id, panel_id, profile, version)) or not callable(replay):
            raise ValueError("a study, panel, profile, version and verified replay are required")
        if set(result.scope.filters) & {"hero", "player", "favorite", "review_status", "hand_tag_any", "hand_tag_all"}:
            raise ValueError("matched comparisons require public population filters")
        self.result = result
        self.study_id = study_id
        self.panel_id = panel_id
        self.profile = profile
        self.version = version
        self._replay = replay

    def route(self, study_id: str, panel_id: str, filters: Mapping[str, Any], generation: int) -> StudyRoute:
        return StudyRoute(Destination.MATCHED, study_id, panel_id, Side.BOTH, filters,
                          self.profile, generation, self.result.scope.token, self.version)

    def __call__(self, route: StudyRoute) -> Iterable[RouteTarget]:
        if (route.destination is not Destination.MATCHED or route.study_id != self.study_id
                or route.panel_id != self.panel_id or route.profile != self.profile
                or route.target_id != self.result.scope.token or route.target_version != self.version
                or dict(route.context) != dict(self.result.scope.filters)):
            return ()
        return (RouteTarget(self.result.scope.token, self.version, self.profile,
                            frozenset(self.result.scope.filters), frozenset({Side.BOTH})),)

    def open(self, route: StudyRoute, return_context: Any) -> ScopedFrequency:
        if not tuple(self(route)):
            raise NavigationUnavailable("The matched comparison has changed. Select it again.")
        return replace(self.result, return_context=deepcopy(return_context))

    def replay(self, context: DecisionContext) -> bool:
        if not any(row.observed.context == context for row in self.result.comparison.rows):
            return False
        return self._replay(context)
