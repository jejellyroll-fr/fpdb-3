"""Read-only comparison of room-labelled awards and proven unmatched excess (#1277)."""

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class SidePotComparison:
    """Amounts in the caller's integer units. No parser or stored ledger is changed."""

    status: str
    refund_seat: str | None = None
    proposed_refund: int = 0
    recorded_awards: int = 0
    proposed_awards: int = 0
    recorded_pot: int = 0
    proposed_pot: int = 0


def compare_side_pot_self_money(
    committed: Mapping[str, int],
    awards: Mapping[str, int],
    side_awards: Mapping[str, int],
    returned: Mapping[str, int],
    rake: int,
) -> SidePotComparison:
    """Compare a balanced, explicitly labelled ledger with unmatched excess.

    Commitments are gross debits, before returns. Side awards are a subset of
    awards. Ambiguous or already-refunded ledgers are never reclassified.
    """
    values = [*committed.values(), *awards.values(), *side_awards.values(), *returned.values(), rake]
    if any(type(value) is not int or value < 0 for value in values):
        return SidePotComparison("invalid_amount")
    if (set(awards) | set(side_awards) | set(returned)) - set(committed):
        return SidePotComparison("unknown_seat")
    if any(amount > awards.get(seat, 0) for seat, amount in side_awards.items()):
        return SidePotComparison("invalid_side_award")
    gross, paid, refunds = sum(committed.values()), sum(awards.values()), sum(returned.values())
    if gross != paid + refunds + rake:
        return SidePotComparison("unbalanced")
    unchanged = SidePotComparison(
        "unchanged",
        recorded_awards=paid,
        proposed_awards=paid,
        recorded_pot=gross - refunds,
        proposed_pot=gross - refunds,
    )
    if refunds or len(committed) < 2:
        return unchanged
    ranked = sorted(committed.items(), key=lambda item: item[1], reverse=True)
    (seat, largest), (_, second) = ranked[:2]
    excess = largest - second
    if not excess or side_awards.get(seat, 0) < excess:
        return unchanged
    return SidePotComparison("candidate", seat, excess, paid, paid - excess, gross, gross - excess)
