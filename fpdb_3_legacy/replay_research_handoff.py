"""The Replayer's decision, asked of Research before the hand was dealt (#987).

A frame of the Replayer stands before one action: one player to act, in one spot,
in a hand that started at one instant. The handoff asks Research about that
player in that spot **using only the hands that started strictly before** that
instant -- what the HUD on the replayed table counted -- and remembers where it
came from, so Research can send the reader back to the very same frame.

Nothing here queries a database or touches Qt. The pieces are the ones the HUD
already reads with:

* the population -- who, which game, which stakes, which table sizes, which
  window -- is :func:`hud_point_in_time.context_filters` over the seat's
  :func:`replay_population.spec_for_hand`, with the window and the table sizes the
  replay HUD's own question (:class:`replay_hud_stats.ReplayHudQuestion`) uses;
* the cutoff is the hand's start time, carried twice: as the query's
  ``Query.cutoff`` field, which no composition step can drop, and as the
  ``hand_before`` filter, which compiles to the same strict predicate on the
  paths that only take filters (the views, the drill-down, the exports);
* the spot is the street and the seat of the action the frame waits for: facts of
  the moment before it, never of what was then done.

The population is **locked**: a Research window that holds a handoff merges it
into every question it asks (:func:`bind_preset`), so loading a preset, changing
the view or editing the filters can narrow the question but never reach a hand
the replayed one could not have known. The spot is ordinary filters the reader
may change.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Final

from .analytics_query import PROVENANCE_START_TIME, Cutoff, bound_value
from .hud_day import as_utc
from .hud_point_in_time import context_filters
from .i18n import gettext as _
from .replay_context import KIND_DECISION, PHASE_PRE_ACTION, ReplayContext
from .replay_hud_stats import _BEGINNING, ReplayHudQuestion
from .replay_population import spec_for_hand
from .research_browser import cutoff_from_preset, cutoff_to_preset
from .research_labels import position_token

#: The filter that carries the cutoff on the paths that take filters only.
CUTOFF_FILTER: Final = "hand_before"

#: What a handoff asks first: what this player did in this spot, action by action.
HANDOFF_METRIC: Final = "opportunities"
HANDOFF_GROUP_BY: Final[tuple[str, ...]] = ("action_taken",)

#: Research answers that run outside the engine's compiled query, and so cannot
#: be shown to honour a cutoff: a bound window refuses them instead.
UNBOUNDED_METRICS: Final[frozenset[str]] = frozenset({"draw_advantage", "razz_public"})

#: The street names the action rows store (``HandsSituations.streetName``).
_STREETS: Final[dict[str, str]] = {
    "PREFLOP": "preflop",
    "FLOP": "flop",
    "TURN": "turn",
    "RIVER": "river",
    "THIRD": "third",
    "FOURTH": "fourth",
    "FIFTH": "fifth",
    "SIXTH": "sixth",
    "SEVENTH": "seventh",
}


class HandoffRefused(ValueError):
    """This frame cannot be handed to Research without guessing; the reason says why."""


@dataclass(frozen=True)
class ReplayOrigin:
    """Where a handoff came from: the window, the hand and the frame before one action.

    ``window`` is the Replayer's own token, so two Replayer windows open on the
    same hand never answer each other's return. ``action_no`` and ``actor`` are
    what :meth:`GuiReplayer.seek_before_action` verifies before it shows the
    frame.
    """

    window: str
    hand_id: int
    site_hand_no: str
    action_no: int
    actor: str
    street: str
    frame_index: int


@dataclass(frozen=True)
class ResearchHandoff:
    """One replayed decision, as a bounded Research question and a way back."""

    origin: ReplayOrigin
    cutoff: Cutoff
    site: str
    player: str
    #: The locked population: identity, game, stakes, table sizes, window.
    population: Mapping[str, Any] = field(default_factory=dict)
    #: The spot: filters the reader may change or remove.
    spot: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # The JSON form, so a question saved as a preset and read back still
        # compares equal to the handoff it came from (a tuple comes back a list).
        object.__setattr__(self, "population", json.loads(json.dumps(dict(self.population))))
        object.__setattr__(self, "spot", json.loads(json.dumps(dict(self.spot))))
        if self.cutoff.provenance != PROVENANCE_START_TIME:
            raise HandoffRefused(f"a handoff is bounded by a hand's start time, not {self.cutoff.provenance!r}")
        if CUTOFF_FILTER in self.population or CUTOFF_FILTER in self.spot:
            raise HandoffRefused("the cutoff is the handoff's own, never one of its filters")

    @property
    def cutoff_text(self) -> str:
        """The cutoff as the rows store it: naive UTC, seconds."""
        return bound_value(self.cutoff.start_time)

    def locked_filters(self) -> dict[str, Any]:
        """Every filter no Research question of this handoff may lose."""
        return {**self.population, CUTOFF_FILTER: self.cutoff_text}

    def preset(self) -> dict[str, Any]:
        """The question Research opens with, in the preset vocabulary."""
        return bind_preset(
            {"metric": HANDOFF_METRIC, "filters": dict(self.spot), "group_by": HANDOFF_GROUP_BY},
            self,
        )


def bind_preset(preset: Mapping[str, Any], handoff: ResearchHandoff) -> dict[str, Any]:
    """``preset`` asked of the handoff's population, before its cutoff.

    The locked filters replace any value the preset has for them, and the
    cutoff is the earlier of the preset's and the handoff's: a question can be
    narrowed to an earlier instant, never moved past the replayed hand.
    """
    filters = dict(preset.get("filters") or {})
    filters.update(handoff.population)
    bound = handoff.cutoff_text
    earlier = filters.get(CUTOFF_FILTER)
    stored = cutoff_from_preset(preset.get("cutoff"))
    bounds = [bound]
    if earlier:
        bounds.append(str(earlier))
    if stored is not None:
        bounds.append(bound_value(stored.start_time))
    filters[CUTOFF_FILTER] = min(bounds)
    cutoff = Cutoff(datetime.fromisoformat(filters[CUTOFF_FILTER]))
    return {**dict(preset), "filters": filters, "cutoff": cutoff_to_preset(cutoff)}


def missing_filters(preset: Mapping[str, Any], handoff: ResearchHandoff) -> list[str]:
    """The locked filters ``preset`` does not hold at their bound value.

    Empty for every preset :func:`bind_preset` returned. A screen that rebuilt a
    question from its controls asks this before running it, so a control that
    could not hold a value is caught instead of silently widening the population.
    """
    filters = preset.get("filters") or {}
    missing = [name for name, value in handoff.population.items() if filters.get(name) != value]
    bound = filters.get(CUTOFF_FILTER)
    if not bound or str(bound) > handoff.cutoff_text:
        missing.append(CUTOFF_FILTER)
    cutoff = preset.get("cutoff")
    if not isinstance(cutoff, Mapping) or str(cutoff.get("start_time", "")) > handoff.cutoff_text:
        missing.append("cutoff")
    return missing


def _seat_params(hud_params: Mapping[str, Any], *, hero: bool) -> dict[str, Any]:
    """The HUD parameters a seat is counted with: the hero has settings of their own."""
    params = dict(hud_params)
    if hero:
        for name in ("agg_bb_mult", "seats_style", "seats_cust_nums_low", "seats_cust_nums_high"):
            if f"h_{name}" in params:
                params[name] = params[f"h_{name}"]
    return params


def handoff_for_frame(  # pylint: disable=too-many-arguments  # one frame needs its whole setting
    *,
    hand: Any,
    question: ReplayHudQuestion,
    context: ReplayContext | None,
    window: str,
    hero: str = "",
    player_id: int | None = None,
    day_start: float = 0.0,
) -> ResearchHandoff:
    """The handoff of the frame ``context`` describes, or :class:`HandoffRefused`.

    Refused when the frame waits for no action (the deal, a run-out, the end),
    when it does not belong to the hand ``question`` was asked about, or when the
    player to act has no seat: each would make Research answer another question
    than the one on screen.
    """
    if context is None:
        raise HandoffRefused(_("this frame has no replay context"))
    action = context.next_action
    if context.phase != PHASE_PRE_ACTION or action is None:
        raise HandoffRefused(_("this frame waits for no decision: step to the action you want to study"))
    if action.kind != KIND_DECISION:
        # A posted blind or a draw is no choice among the actions Research counts.
        raise HandoffRefused(_("the next action is not a betting decision: step to the action you want to study"))
    if context.db_hand_id is not None and int(context.db_hand_id) != int(question.hand_id):
        raise HandoffRefused(_("this frame belongs to another hand than the one the HUD read"))
    seat = context.seat(action.actor)
    if seat is None:
        raise HandoffRefused(_("{player} has no seat at this table").format(player=action.actor))
    is_hero = bool(hero) and action.actor == hero
    cutoff = as_utc(question.cutoff)
    spec = spec_for_hand(
        hand,
        player=action.actor,
        player_id=player_id,
        hud_params=_seat_params(question.hud_params, hero=is_hero),
        cutoff=cutoff,
    )
    spec = replace(spec, hand=replace(spec.hand, db_hand_id=int(question.hand_id)))
    population = context_filters([spec])
    # The table sizes and the window the replay HUD's own read counted with.
    population["seats"] = list(question.seat_bounds(hero=is_hero))
    start = question.window_start(hero=is_hero, day_start=day_start)
    if start > _BEGINNING:
        population["date_from"] = bound_value(start)
    spot: dict[str, Any] = {}
    street = _STREETS.get(str(action.street).upper())
    if street:
        spot["street"] = street
    if seat.position is not None:
        spot["position"] = position_token(int(seat.position))
    return ResearchHandoff(
        origin=ReplayOrigin(
            window=window,
            hand_id=int(question.hand_id),
            site_hand_no=str(context.site_hand_no),
            action_no=int(action.action_no),
            actor=action.actor,
            street=str(action.street),
            frame_index=int(context.frame_index),
        ),
        cutoff=Cutoff(cutoff),
        site=spec.hand.site,
        player=action.actor,
        population=population,
        spot=spot,
    )


__all__ = [
    "CUTOFF_FILTER",
    "HANDOFF_GROUP_BY",
    "HANDOFF_METRIC",
    "UNBOUNDED_METRICS",
    "HandoffRefused",
    "ReplayOrigin",
    "ResearchHandoff",
    "bind_preset",
    "handoff_for_frame",
    "missing_filters",
]
