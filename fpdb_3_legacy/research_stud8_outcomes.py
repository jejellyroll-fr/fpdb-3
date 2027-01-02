"""Join frozen Stud8 decisions to separately reconciled retrospective outcomes."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from .pot_settlement_evidence import PotSlice
from .research_stud8_public import Stud8PublicDecision
from .stud8_showdown_outcomes import Stud8SeatOutcome, Stud8Showdown, stud8_hand_showdown


@dataclass(frozen=True)
class Stud8OutcomeEvidence:
    database_hand_id: int
    seats_by_player: Mapping[str, int]
    showdown: Stud8Showdown
    site: str | None = None
    site_hand_id: int | str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "seats_by_player", MappingProxyType(dict(self.seats_by_player)))
        object.__setattr__(self, "showdown", replace(
            self.showdown, seats=MappingProxyType(dict(self.showdown.seats))
        ))


def _integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _site_hand_id(value: int | str | None) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value) if value > 0 else None
    if isinstance(value, str) and value.strip():
        value = value.strip()
        return str(int(value)) if value.isascii() and value.isdigit() else value
    return None


def _site(value: str | None) -> str | None:
    return value.strip().casefold() if isinstance(value, str) and value.strip() else None


@dataclass(frozen=True)
class Stud8DecisionOutcome:
    decision: Stud8PublicDecision
    status: str
    reason: str
    outcome: Stud8SeatOutcome | None = None


def stud8_outcome_evidence(hand: Any, database_hand_id: int, *, scale: int, charges: int | None,
                           pots: Sequence[PotSlice]) -> Stud8OutcomeEvidence:
    """Build outcome evidence from the same verified database hand as the ledger."""
    selected = getattr(hand, "handid_selected", None)
    if not _integer(database_hand_id) or database_hand_id <= 0 or not _integer(selected) or selected != database_hand_id:
        raise ValueError("Stud8 outcome hand identity mismatch")
    seats = {}
    for seat, player, *_ in hand.players:
        if not _integer(seat) or seat < 0 or not isinstance(player, str) or not player or player in seats:
            raise ValueError("Stud8 outcome seat identity mismatch")
        seats[player] = seat
    if len(set(seats.values())) != len(seats):
        raise ValueError("Stud8 outcome seat identity mismatch")
    return Stud8OutcomeEvidence(
        database_hand_id, seats, stud8_hand_showdown(hand, scale=scale, charges=charges, pots=pots),
        getattr(hand, "sitename", None), getattr(hand, "handid", None),
    )


def join_stud8_outcomes(
    decisions: Sequence[Stud8PublicDecision], evidence: Mapping[int, Stud8OutcomeEvidence],
) -> tuple[Stud8DecisionOutcome, ...]:
    """Attach outcomes without changing the original decision population or rights.

    Evidence must be keyed by the internal database hand ID and must include
    the independently verified player-to-seat mapping for that hand. Missing
    or conflicting evidence stays unavailable.
    """
    rows = []
    for decision in decisions:
        hand_id = decision.database_hand_id
        item = evidence.get(hand_id) if hand_id is not None else None
        if item is None:
            rows.append(Stud8DecisionOutcome(decision, "unknown", "hand_evidence_missing"))
            continue
        if (item.database_hand_id != hand_id or not _site(decision.site)
                or _site(item.site) != _site(decision.site)
                or not _site_hand_id(decision.hand_id)
                or _site_hand_id(item.site_hand_id) != _site_hand_id(decision.hand_id)):
            rows.append(Stud8DecisionOutcome(decision, "unknown", "hand_identity_conflict"))
            continue
        seats = tuple(item.seats_by_player.values())
        if (any(not _integer(seat) or seat < 0 for seat in seats)
                or len(set(seats)) != len(seats)):
            rows.append(Stud8DecisionOutcome(decision, "unknown", "seat_identity_conflict"))
            continue
        seat = item.seats_by_player.get(decision.player)
        outcome = item.showdown.seats.get(seat) if seat is not None else None
        if outcome is None:
            reason = item.showdown.settlement.reason if item.showdown.settlement.status != "balanced" else "seat_missing"
            rows.append(Stud8DecisionOutcome(decision, "unknown", reason))
        else:
            rows.append(Stud8DecisionOutcome(decision, outcome.status, outcome.reason, outcome))
    return tuple(rows)
