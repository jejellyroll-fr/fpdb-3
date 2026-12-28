"""Local, capability-checked routes from a study (#1730).

Providers own resolution and workflow rules. Routes may contain private local
context and must never be serialized as portable study definitions.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from fpdb_3_legacy.decision_identity import SourceDecisionId


class Destination(Enum):
    SAVED_DASHBOARD = "saved_dashboard"
    MANUAL_COHORT = "manual_cohort"
    AUTO_COLLECTION = "auto_collection"
    EXPLANATION = "explanation"
    HISTORICAL = "historical"
    MATCHED = "matched"


class Side(Enum):
    HERO = "hero"
    FIELD = "field"
    BOTH = "both"


class NavigationUnavailable(ValueError):
    """The caller can keep the current study and explain how to recover."""


class LocalContext(Mapping[str, Any]):
    """Snapshot local values and return copies of nested mutable objects."""

    def __init__(self, values: Mapping[str, Any]) -> None:
        self._values = deepcopy(dict(values))

    def __getitem__(self, key: str) -> Any:
        return deepcopy(self._values[key])

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


@dataclass(frozen=True)
class StudyRoute:  # pylint: disable=too-many-instance-attributes
    """A local request. Generation belongs to the originating window."""

    destination: Destination
    study_id: str
    panel_id: str
    side: Side
    context: Mapping[str, Any]
    profile: str
    generation: int
    target_id: str
    target_version: str
    decision: SourceDecisionId | None = None
    cutoff: str | None = None

    def __post_init__(self) -> None:
        # A later edit to a filter widget must not mutate a pending route.
        object.__setattr__(self, "context", LocalContext(self.context))

    @property
    def cohort_warning(self) -> str | None:
        """A label for the caller to translate and show before opening a cohort."""
        if self.destination is Destination.MANUAL_COHORT:
            return "The selected cohort may be biased by how it was chosen."
        if self.destination is Destination.AUTO_COLLECTION:
            return "Automatic candidates require review and are never promoted by opening them."
        return None


@dataclass(frozen=True)
class RouteTarget:  # pylint: disable=too-many-instance-attributes
    """A provider's current, resolved capability, including accepted filters."""

    id: str
    version: str
    profile: str
    accepted_context: frozenset[str] = field(default_factory=frozenset)
    sides: frozenset[Side] = field(default_factory=frozenset)
    private_context: frozenset[str] = field(default_factory=frozenset)
    decision: SourceDecisionId | None = None
    cutoff: str | None = None


Provider = Callable[[StudyRoute], Iterable[RouteTarget]]


def resolve_route(
    route: StudyRoute,
    providers: Mapping[Destination, Provider],
    *,
    profile: str,
    generation: int,
) -> RouteTarget:
    """Resolve exactly one current target without broadening the request.

    A provider must return all matching identities, including duplicates, and
    validate its own business prerequisites and context values before returning
    a target. ``accepted_context`` checks keys only. A provider may raise
    NavigationUnavailable with a more specific recovery message.
    """
    _validate_request(route, profile=profile, generation=generation)
    provider = providers.get(route.destination)
    if provider is None:
        raise NavigationUnavailable("This destination is unavailable. Return to the study.")
    matches = tuple(provider(route))
    if len(matches) != 1:
        raise NavigationUnavailable("The destination is missing or ambiguous. Select it again.")
    target = matches[0]
    _validate_target(route, target, profile=profile)
    return target


def _validate_request(route: StudyRoute, *, profile: str, generation: int) -> None:
    if not profile or route.profile != profile:
        raise NavigationUnavailable("This study belongs to another profile. Reopen it in the current profile.")
    if route.generation != generation:
        raise NavigationUnavailable("This study has changed. Select the destination again.")
    if not all((route.study_id, route.panel_id, route.target_id, route.target_version)):
        raise NavigationUnavailable("The destination is incomplete. Select it again.")
    if "hero" in route.context:
        raise NavigationUnavailable("Choose the population with the side selector.")
    if route.decision is not None and route.decision.source_action < 0:
        raise NavigationUnavailable("The source action is invalid. Select the decision again.")


def _validate_target(route: StudyRoute, target: RouteTarget, *, profile: str) -> None:
    if target.id != route.target_id or target.version != route.target_version:
        raise NavigationUnavailable("The destination has changed. Select it again.")
    if target.profile != profile:
        raise NavigationUnavailable("This destination belongs to another profile.")
    if route.side not in target.sides or not set(route.context) <= target.accepted_context:
        raise NavigationUnavailable("The destination cannot use this population. Choose a supported destination.")
    if route.side in (Side.FIELD, Side.BOTH) and set(route.context) & target.private_context:
        raise NavigationUnavailable("Private Hero filters cannot be applied to the field. Adjust the selection.")
    if route.decision != target.decision:
        raise NavigationUnavailable("The selected decision is unavailable. Select it again.")
    if route.cutoff != target.cutoff:
        raise NavigationUnavailable("The historical cutoff has changed. Select it again.")
