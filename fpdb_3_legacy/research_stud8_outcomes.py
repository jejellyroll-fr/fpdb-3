"""Join frozen Stud8 decisions to separately reconciled retrospective outcomes."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .pot_settlement_evidence import PotSlice
from .research_stud8_public import Stud8PublicDecision
from .stud8_showdown_outcomes import Stud8SeatOutcome, Stud8Showdown, stud8_hand_showdown


@dataclass(frozen=True)
class Stud8OutcomeEvidence:
    database_hand_id: int
    seats_by_player: Mapping[str, int]
    showdown: Stud8Showdown


@dataclass(frozen=True)
class Stud8DecisionOutcome:
    decision: Stud8PublicDecision
    status: str
    reason: str
    outcome: Stud8SeatOutcome | None = None


def stud8_outcome_evidence(hand, database_hand_id: int, *, scale: int, charges: int | None,
                           pots: Sequence[PotSlice]) -> Stud8OutcomeEvidence:
    """Build outcome evidence from the same verified database hand as the ledger."""
    selected = getattr(hand, "handid_selected", None)
    if type(database_hand_id) is not int or database_hand_id <= 0 or type(selected) is not int or selected != database_hand_id:
        raise ValueError("Stud8 outcome hand identity mismatch")
    seats = {}
    for seat, player, *_ in hand.players:
        if type(seat) is not int or seat < 0 or not isinstance(player, str) or not player or player in seats:
            raise ValueError("Stud8 outcome seat identity mismatch")
        seats[player] = seat
    if len(set(seats.values())) != len(seats):
        raise ValueError("Stud8 outcome seat identity mismatch")
    return Stud8OutcomeEvidence(database_hand_id, seats, stud8_hand_showdown(hand, scale=scale, charges=charges, pots=pots))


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
        seats = tuple(item.seats_by_player.values())
        if (item.database_hand_id != hand_id or any(type(seat) is not int or seat < 0 for seat in seats)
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
