"""Per-window, in-memory study return state (#1730).

This state is intentionally separate from persisted study preferences and
portable definitions. The Qt owner supplies and restores the actual widget
state, and validates filters against the current registry before restoration.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import UUID, uuid4

from fpdb_3_legacy.decision_identity import SourceDecisionId
from fpdb_3_legacy.study_navigation import LocalContext, NavigationUnavailable, Side


@dataclass(frozen=True)
class StudyViewState:  # pylint: disable=too-many-instance-attributes
    """The local state needed to return to the same visible study."""

    profile: str
    generation: int
    mode: str
    question_id: str | None
    search: str
    category_id: str | None
    collection_id: str | None
    sort_key: str
    scroll_anchor: str | None
    scroll_offset: int
    focus_id: str | None
    study_id: str | None
    panel_id: str | None
    side: Side
    comparison: str
    filters: Mapping[str, Any] = field(default_factory=dict)
    decision: SourceDecisionId | None = None
    cutoff: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "filters", LocalContext(self.filters))


@dataclass(frozen=True)
class NavigationTicket:
    """A response is valid only for the window and request that issued it."""

    window: UUID
    generation: int
    serial: int


class StudyReturnHistory:
    """One instance per window. No persisted state or process-global stack."""

    def __init__(self, profile: str) -> None:
        self.profile = profile
        self.generation = 0
        self._window = uuid4()
        self._serial = 0
        self._closed = False
        self._pending: tuple[NavigationTicket, StudyViewState] | None = None
        self._stack: list[StudyViewState] = []

    def _check(self, profile: str, generation: int) -> None:
        if self._closed or profile != self.profile or generation != self.generation:
            raise NavigationUnavailable("This window has closed or changed profile. Reopen the study.")

    def begin(self, state: StudyViewState) -> NavigationTicket:
        """Stage a return state before starting an asynchronous navigation."""
        self._check(state.profile, state.generation)
        self._serial += 1
        ticket = NavigationTicket(self._window, self.generation, self._serial)
        self._pending = (ticket, replace(state))
        return ticket

    def complete(self, ticket: NavigationTicket, *, success: bool, profile: str, generation: int) -> bool:
        """Accept only the latest live response. Failed navigation adds no entry."""
        if self._closed or profile != self.profile or generation != self.generation:
            return False
        if self._pending is None or self._pending[0] != ticket:
            return False
        if success:
            self._stack.append(self._pending[1])
        self._pending = None
        return True

    def back(
        self,
        *,
        profile: str,
        generation: int,
        validate: Callable[[StudyViewState], None],
    ) -> StudyViewState:
        """Validate the stored context before popping it for the Qt owner.

        The validator must reject removed studies/panels and invalid filters.
        If validation fails, the entry stays available for an explicit recovery.
        Any outstanding navigation response is invalidated on return.
        """
        self._check(profile, generation)
        self._pending = None
        if not self._stack:
            raise NavigationUnavailable("There is no previous study in this window.")
        entry = self._stack[-1]
        restored = replace(entry)
        validate(replace(restored))
        self._check(profile, generation)
        if not self._stack or self._stack[-1] is not entry:
            raise NavigationUnavailable("The return state changed. Select the study again.")
        self._stack.pop()
        return restored

    def change_profile(self, profile: str) -> None:
        """Invalidate all work and state from the previous profile."""
        if self._closed:
            raise NavigationUnavailable("This window has closed.")
        self.profile = profile
        self.generation += 1
        self._pending = None
        self._stack.clear()

    def close(self) -> None:
        """Invalidate queued responses before the Qt window is destroyed."""
        self._closed = True
        self._pending = None
        self._stack.clear()
