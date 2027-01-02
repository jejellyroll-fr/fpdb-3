"""Observed, actor-specific draw transitions for #1504.

A transition is supported by two consecutive actual draw events. Betting pressure
is derived from ordered actions between those events, never from a later draw
or a guessed hand. These observations do not establish a room's legal rules.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from .draw_evidence import MAX_DRAW_BY_VARIANT

_DRAW_ROUNDS = {
    "27_td": 3,
    "a5_td": 3,
    "27_3draw": 3,
    "a5_3draw": 3,
    "badugi": 3,
    "badacey": 3,
    "badeucey": 3,
    "27_1draw": 1,
    "a5_1draw": 1,
    "fivedraw": 1,
}
_DRAW_ACTIONS = frozenset({"stands pat", "discards"})
_BETTING_ACTIONS = frozenset({"checks", "bets", "raises", "calls", "folds"})
RAISE_PRESSURES = frozenset({"raise", "check_raise", "reraise"})


@dataclass(frozen=True)
class DrawTransitionEvent:
    """One normalized source action. Street is the draw number (zero before draws)."""

    action_no: int
    street: int
    player_id: str
    action_type: str
    num_discarded: Any = None
    to_call: Any = None
    all_in: bool = False


@dataclass(frozen=True)
class DrawPressure:
    """An observed response to the actual last aggressor on this street."""

    kind: str
    aggressor: str
    aggression_action_no: int
    response_action_no: int
    intervening: bool
    response: str


@dataclass(frozen=True)
class DrawTransitionSpan:
    """Source and next draw observations for one actor."""

    source_action_no: int
    next_action_no: int | None
    previous_count: int | None
    next_count: int | None


@dataclass(frozen=True)
class DrawTransitionEvidence:
    """Pressure, counterpart and exclusions accompanying the observations."""

    pressure_exposures: tuple[DrawPressure, ...] = ()
    bettor: str | None = None
    bettor_next_count: int | None = None
    facing_kind: str | None = None
    all_in: bool = False
    reason: str | None = None
    bettor_final_action_no: int | None = None
    bettor_final_action: str | None = None


@dataclass(frozen=True)
class DrawTransition:
    kind: str
    player_id: str
    draw_number: int
    span: DrawTransitionSpan
    outcome: str
    evidence: DrawTransitionEvidence = DrawTransitionEvidence()

    def as_dict(self) -> dict[str, Any]:
        """Keep the public Research ledger flat and versioned."""
        return {
            "kind": self.kind,
            "player_id": self.player_id,
            "draw_number": self.draw_number,
            **asdict(self.span),
            "outcome": self.outcome,
            **asdict(self.evidence),
        }

    @property
    def source_action_no(self) -> int:
        return self.span.source_action_no

    @property
    def next_action_no(self) -> int | None:
        return self.span.next_action_no

    @property
    def previous_count(self) -> int | None:
        return self.span.previous_count

    @property
    def next_count(self) -> int | None:
        return self.span.next_count

    @property
    def pressure_exposures(self) -> tuple[DrawPressure, ...]:
        return self.evidence.pressure_exposures

    @property
    def bettor(self) -> str | None:
        return self.evidence.bettor

    @property
    def bettor_next_count(self) -> int | None:
        return self.evidence.bettor_next_count

    @property
    def facing_kind(self) -> str | None:
        return self.evidence.facing_kind

    @property
    def all_in(self) -> bool:
        return self.evidence.all_in

    @property
    def reason(self) -> str | None:
        return self.evidence.reason


def _integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _count(event: DrawTransitionEvent, maximum: int) -> int | None:
    if event.action_type == "stands pat":
        return (
            0 if event.num_discarded is None or (_integer(event.num_discarded) and event.num_discarded == 0) else None
        )
    if event.action_type == "discards" and _integer(event.num_discarded) and 0 < event.num_discarded <= maximum:
        return int(event.num_discarded)
    return None


def _positive_price(value: object) -> bool:
    # An absent price is common in old exports. The actual preceding
    # aggression still establishes an observed response, not legal rights.
    if value is None:
        return True
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) and value > 0


def _response_pressure(
    event: DrawTransitionEvent,
    aggressor: DrawTransitionEvent | None,
    kind: str,
    intervening: bool,
    valid: bool,
) -> DrawPressure | None:
    if (
        valid
        and aggressor is not None
        and aggressor.player_id != event.player_id
        and event.action_type in {"calls", "folds", "raises"}
        and _positive_price(event.to_call)
    ):
        return DrawPressure(
            kind, aggressor.player_id, aggressor.action_no, event.action_no, intervening, event.action_type
        )
    return None


def _raise_kind(aggression_count: int, player: str, checked: set[str]) -> str:
    if aggression_count != 2:
        return "reraise"
    return "check_raise" if player in checked else "raise"


def _pressure_by_action(events: Sequence[DrawTransitionEvent]) -> dict[int, DrawPressure]:  # noqa: C901, PLR0912 - existing cohesive routine
    """Track actual aggression and checks, including intervening multiway actions."""
    result: dict[int, DrawPressure] = {}
    street = -1
    aggressor: DrawTransitionEvent | None = None
    aggression_count = 0
    kind = ""
    checked: set[str] = set()
    folded: set[str] = set()
    intervening = False
    valid = True
    for event in events:
        if event.street != street:
            street, aggressor, aggression_count, kind = event.street, None, 0, ""
            checked, intervening, valid = set(), False, True
        action = event.action_type
        if action not in _BETTING_ACTIONS:
            continue
        if event.player_id in folded:
            valid = False
            continue
        if action == "calls" and (
            aggressor is None or aggressor.player_id == event.player_id or not _positive_price(event.to_call)
        ):
            valid = False
        pressure = _response_pressure(event, aggressor, kind, intervening, valid)
        if pressure is not None:
            result[event.action_no] = pressure
        if action == "checks":
            if aggressor is None:
                checked.add(event.player_id)
            else:
                valid = False
        elif action == "bets":
            valid = valid and aggressor is None
            aggression_count, aggressor, kind, intervening = 1, event, "bet", False
        elif action == "raises":
            valid = (
                valid
                and aggressor is not None
                and aggressor.player_id != event.player_id
                and _positive_price(event.to_call)
            )
            aggression_count += 1
            kind = _raise_kind(aggression_count, event.player_id, checked)
            aggressor, intervening = event, False
        elif aggressor is not None:
            intervening = True
        if action == "folds":
            folded.add(event.player_id)
    return result


class _DrawHistory:
    """Index source actions once and keep ambiguous observations explicit."""

    def __init__(self, events: Sequence[DrawTransitionEvent], maximum: int):
        if any(not _integer(event.action_no) or event.action_no <= 0 or not event.player_id for event in events):
            raise ValueError("invalid action identity")
        self.events = sorted(events, key=lambda event: event.action_no)
        if len({event.action_no for event in self.events}) != len(self.events):
            raise ValueError("duplicate action identity")
        if any(not _integer(event.street) or not 0 <= event.street <= 3 for event in self.events):
            raise ValueError("invalid street chronology")
        if any(left.street > right.street for left, right in zip(self.events, self.events[1:], strict=False)):
            raise ValueError("invalid street chronology")
        self.maximum = maximum
        self.draws: dict[tuple[str, int], list[DrawTransitionEvent]] = defaultdict(list)
        for event in self.events:
            if event.action_type in _DRAW_ACTIONS:
                self.draws[event.player_id, event.street].append(event)
        self.pressures = _pressure_by_action(self.events)

    def folded_before(self, player: str, action_no: int) -> bool:
        return any(
            row.player_id == player and row.action_type == "folds" and row.action_no < action_no for row in self.events
        )

    def draw_precedes_betting(self, source: DrawTransitionEvent) -> bool:
        return not any(
            row.street == source.street and row.action_type in _BETTING_ACTIONS and row.action_no < source.action_no
            for row in self.events
        )

    def next_draw(self, player: str, street: int, after: int) -> tuple[DrawTransitionEvent | None, int | None, str]:
        candidates = self.draws.get((player, street), [])
        if len(candidates) != 1 or candidates[0].action_no <= after:
            folded = any(
                row.player_id == player
                and row.action_type == "folds"
                and row.street == street - 1
                and row.action_no > after
                for row in self.events
            )
            return None, None, "fold" if folded else "unknown"
        next_event = candidates[0]
        if any(
            row.player_id == player and row.action_type == "folds" and after < row.action_no < next_event.action_no
            for row in self.events
        ):
            return None, None, "fold"
        if any(
            row.street == street
            and row.action_type in _BETTING_ACTIONS
            and after < row.action_no < next_event.action_no
            for row in self.events
        ):
            return None, None, "unknown"
        count = _count(next_event, self.maximum)
        return next_event, count, "unknown" if count is None else ("pat" if count == 0 else "break")

    def pat_transition(
        self, player: str, street: int, sources: list[DrawTransitionEvent], rounds: int
    ) -> DrawTransition | None:
        pats = [event for event in sources if event.action_type == "stands pat"]
        if not pats or not 1 <= street <= rounds:
            return None
        source = pats[0]
        if self.folded_before(player, source.action_no):
            return DrawTransition(
                "break_pat",
                player,
                street,
                DrawTransitionSpan(source.action_no, None, None, None),
                "unknown",
                DrawTransitionEvidence(reason="player_already_folded"),
            )
        if not self.draw_precedes_betting(source):
            return DrawTransition(
                "break_pat",
                player,
                street,
                DrawTransitionSpan(source.action_no, None, None, None),
                "unknown",
                DrawTransitionEvidence(reason="source_draw_after_betting"),
            )
        if len(sources) != 1 or _count(source, self.maximum) != 0:
            return DrawTransition(
                "break_pat",
                player,
                street,
                DrawTransitionSpan(source.action_no, None, None, None),
                "unknown",
                DrawTransitionEvidence(reason="ambiguous_source"),
            )
        if street == rounds:
            return DrawTransition(
                "break_pat",
                player,
                street,
                DrawTransitionSpan(source.action_no, None, 0, None),
                "terminal",
                DrawTransitionEvidence(
                    all_in=any(
                        row.player_id == player and row.all_in and row.action_no <= source.action_no
                        for row in self.events
                    ),
                    reason="no_next_draw",
                ),
            )
        next_event, next_count, outcome = self.next_draw(player, street + 1, source.action_no)
        boundary = (
            next_event.action_no
            if next_event is not None
            else next((event.action_no for event in self.events if event.street > street), float("inf"))
        )
        interval = [
            event for event in self.events if source.action_no < event.action_no < boundary and event.street == street
        ]
        exposures: list[DrawPressure] = []
        for event in interval:
            pressure = self.pressures.get(event.action_no)
            if pressure is not None and pressure.kind in RAISE_PRESSURES:
                if event.player_id == player:
                    exposures.append(pressure)
        return DrawTransition(
            "break_pat",
            player,
            street,
            DrawTransitionSpan(source.action_no, next_event.action_no if next_event else None, 0, next_count),
            outcome,
            DrawTransitionEvidence(
                pressure_exposures=tuple(exposures),
                all_in=any(
                    event.player_id == player and event.all_in and event.action_no < boundary for event in self.events
                ),
                reason="missing_or_ambiguous_next_draw" if outcome == "unknown" else None,
            ),
        )

    def call_transition(self, event: DrawTransitionEvent, position: bool | None) -> DrawTransition | None:
        if event.street != 2 or event.action_type != "calls":
            return None
        pressure = self.pressures.get(event.action_no)
        source_draws = self.draws.get((event.player_id, 2), [])
        if self.folded_before(event.player_id, event.action_no):
            return None
        if pressure is None or len(source_draws) != 1 or source_draws[0].action_no >= event.action_no:
            return None
        prior_count = _count(source_draws[0], self.maximum)
        if prior_count is None or not self.draw_precedes_betting(source_draws[0]):
            return None
        next_event, next_count, outcome = self.next_draw(event.player_id, 3, event.action_no)
        if position is False:
            outcome = "not_in_position"
        elif position is not True:
            outcome = "unknown_position"
        bettor_draws = self.draws.get((pressure.aggressor, 3), [])
        bettor_count = (
            _count(bettor_draws[0], self.maximum)
            if len(bettor_draws) == 1
            and bettor_draws[0].action_no > event.action_no
            and not self.folded_before(pressure.aggressor, bettor_draws[0].action_no)
            and self.draw_precedes_betting(bettor_draws[0])
            else None
        )
        final_action = self.bettor_final_action(pressure.aggressor, bettor_draws[0]) if bettor_count is not None else None
        return DrawTransition(
            "call_then_pat",
            event.player_id,
            2,
            DrawTransitionSpan(event.action_no, next_event.action_no if next_event else None, prior_count, next_count),
            outcome,
            DrawTransitionEvidence(
                bettor=pressure.aggressor,
                bettor_next_count=bettor_count,
                facing_kind=pressure.kind,
                all_in=event.all_in,
                reason=None if outcome in {"pat", "break"} else outcome,
                bettor_final_action_no=final_action.action_no if final_action else None,
                bettor_final_action=final_action.action_type if final_action else None,
            ),
        )

    def bettor_final_action(self, player: str, draw: DrawTransitionEvent) -> DrawTransitionEvent | None:
        """Return the last observed final-round action after this bettor's draw."""
        actions = [event for event in self.events if event.player_id == player and event.street == 3
                   and event.action_no > draw.action_no and event.action_type in _BETTING_ACTIONS]
        if not actions or any(event.action_type == "folds" for event in actions[:-1]):
            return None
        return actions[-1]


def classify_draw_transitions(
    variant: str,
    events: Sequence[DrawTransitionEvent],
    positions: Mapping[int, bool | None],
) -> tuple[DrawTransition, ...]:
    """Link PAT or an in-position second-draw call to the same player's next draw.

    Positions are keyed by the call's source action number and must be proved
    independently. A missing position, draw, or identity is never a negative.
    """
    rounds = _DRAW_ROUNDS.get(variant)
    maximum = MAX_DRAW_BY_VARIANT.get(variant)
    if rounds is None or maximum is None:
        return ()
    history = _DrawHistory(events, maximum)
    rows: list[DrawTransition] = []
    for (player, street), sources in history.draws.items():
        row = history.pat_transition(player, street, sources, rounds)
        if row is not None:
            rows.append(row)
    if rounds >= 3:
        # A player may call twice after intervening aggression. The final
        # qualifying call identifies the pressure immediately preceding the
        # draw, which contributes only once for that actor and round.
        calls: dict[tuple[str, int], DrawTransition] = {}
        for event in history.events:
            row = history.call_transition(event, positions.get(event.action_no))
            if row is not None:
                calls[row.player_id, row.draw_number] = row
        rows.extend(calls.values())
    return tuple(sorted(rows, key=lambda row: (row.source_action_no, row.kind)))


def summarize_draw_transitions(transitions: Sequence[DrawTransition]) -> list[dict[str, Any]]:
    """Summarize one contribution per transition, keeping pressure exposures separate."""
    buckets: dict[tuple[str, int, str], Counter[str]] = {}

    def record(metric: str, row: DrawTransition, group: str = "all") -> None:
        counts = buckets.setdefault((metric, row.draw_number, group), Counter())
        counts["decisions"] += 1
        counts["numerator"] += int(row.outcome == ("pat" if metric == "call_then_pat" else "break"))
        counts["denominator"] += int(row.outcome in {"pat", "break"})
        counts["unknown"] += int(row.outcome in {"unknown", "unknown_position"})
        counts["folds"] += int(row.outcome == "fold")
        counts["terminal"] += int(row.outcome == "terminal")
        counts["excluded"] += int(row.outcome == "not_in_position")
        counts["pat"] += int(row.outcome == "pat")
        counts["breaks"] += int(row.outcome == "break")
        counts["all_in"] += int(row.all_in)
        counts["exposures"] += len(row.pressure_exposures)
        for exposure in row.pressure_exposures:
            counts["exposure_" + exposure.kind] += 1

    for row in transitions:
        if row.kind == "break_pat":
            record("break_pat", row)
            buckets.setdefault(("break_pat_vs_raise", row.draw_number, "all"), Counter())
            if row.pressure_exposures:
                record("break_pat_vs_raise", row)
        elif row.kind == "call_then_pat":
            # Keep opening bets and raises separate in the freeze-line report.
            record("call_then_pat", row, row.facing_kind or "unknown")
    keys = (
        "decisions",
        "numerator",
        "denominator",
        "unknown",
        "folds",
        "terminal",
        "excluded",
        "pat",
        "breaks",
        "all_in",
        "exposures",
        "exposure_raise",
        "exposure_check_raise",
        "exposure_reraise",
    )
    return [
        {"metric": metric, "draw_number": street, "facing_kind": group, **{key: counts[key] for key in keys}}
        for (metric, street, group), counts in sorted(buckets.items())
    ]
