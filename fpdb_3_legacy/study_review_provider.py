"""Local, read-only navigation to explicitly selected manual review tags."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass
from hashlib import sha256

from fpdb_3_legacy.analytics_query import FILTERS
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.research_study_dashboard import COMPARISON_HERO, StudyDashboardModel
from fpdb_3_legacy.study_navigation import Destination, NavigationUnavailable, RouteTarget, Side, StudyRoute


@dataclass(frozen=True)
class ReviewTagChoice:
    id: str
    name: str
    version: str


def database_scope(db: object) -> str:
    """Identify the live database connection within this process."""
    return f"database:{id(db)}"


class ManualTagProvider:
    """Resolve existing tags through the bookmark repository on every request."""

    def __init__(self, repository: HandBookmarkRepository, profile: str) -> None:
        self.repository = repository
        self.profile = profile

    @classmethod
    def from_database(cls, db) -> ManualTagProvider:
        """Bind the provider's scope to the database it actually reads."""
        return cls(HandBookmarkRepository(db), database_scope(db))

    def choices(self) -> tuple[ReviewTagChoice, ...]:
        return tuple(
            ReviewTagChoice(str(tag.id), tag.name, sha256(repr((tag.id, tag.name)).encode()).hexdigest())
            for tag in self.repository.list_tags()
        )

    def __call__(self, route: StudyRoute) -> tuple[RouteTarget, ...]:
        if route.destination is not Destination.MANUAL_COHORT:
            return ()
        return tuple(
            RouteTarget(
                choice.id, choice.version, self.profile,
                frozenset(FILTERS) - {"hero"}, frozenset({Side.HERO}),
                frozenset({"player", "favorite", "review_status", "hand_tag_any", "hand_tag_all"}),
            )
            for choice in self.choices() if choice.id == route.target_id
        )


def review_dashboard(model: StudyDashboardModel, route: StudyRoute, target: RouteTarget, name: str) -> StudyDashboardModel:
    """Fork the exact local study context and narrow it to one manual tag.

    The caller must resolve the route immediately before calling this function.
    The fork has its own cache and never changes the originating dashboard.
    """
    if route.destination is not Destination.MANUAL_COHORT or route.side is not Side.HERO:
        raise NavigationUnavailable("Choose Hero only to open a manual review tag.")
    if model.state.comparison != COMPARISON_HERO or target.id != route.target_id or target.version != route.target_version:
        raise NavigationUnavailable("The selected population or tag has changed. Select it again.")
    if route.study_id != model.state.study_id or route.panel_id != model.state.active_panel:
        raise NavigationUnavailable("This study has changed. Select the destination again.")
    if dict(route.context) != dict(model.panel(route.panel_id).query.filters):
        raise NavigationUnavailable("The study filters have changed. Select the destination again.")
    if any(key in route.context for key in ("favorite", "review_status", "hand_tag_any", "hand_tag_all")):
        raise NavigationUnavailable("A review filter is already active. Clear it before choosing another tag.")
    fork = copy(model)
    fork._cache = {}  # noqa: SLF001 - the fork must not share cached results with its origin.
    fork.set_comparison(COMPARISON_HERO)
    fork._review_population_locked = True  # noqa: SLF001 - prevent applying a manual Hero cohort to Field.
    fork.add_cross_filter("hand_tag_any", [int(target.id)], label=name)
    return fork
