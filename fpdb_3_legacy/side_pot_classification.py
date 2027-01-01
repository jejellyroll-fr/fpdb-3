"""Read-only comparison of room-labelled awards and independently proven returns."""

from collections.abc import Mapping
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class UnmatchedEvidence:
    """A return established from source actions and seat attribution."""

    seat: str
    amount: int
    source: str


@dataclass(frozen=True)
class SidePotComparison:  # pylint: disable=too-many-instance-attributes  # one field per ledger fact
    """Amounts use the caller's integer units. No stored ledger is changed."""

    status: str
    refund_seat: str | None = None
    proposed_refund: int = 0
    recorded_awards: int = 0
    proposed_awards: int = 0
    recorded_pot: int = 0
    proposed_pot: int = 0
    residual: int | None = None
    reason: str = ""
    convention: str = "preserve_room_awards"
    source: str = ""

    @property
    def verdict(self) -> str:
        """Translate detailed statuses to the reconciliation vocabulary."""
        return {
            "unchanged": "balanced", "candidate": "balanced", "unbalanced": "conflicting",
            "insufficient": "insufficient",
        }.get(self.status, "unsupported")


def _invalid_amounts(committed, awards, side_awards, returned, rake) -> SidePotComparison | None:
    values = [*committed.values(), *awards.values(), *side_awards.values(), *returned.values(), rake]
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values):
        return SidePotComparison("invalid_amount", reason="Amounts must be nonnegative integers.")
    if (set(awards) | set(side_awards) | set(returned)) - set(committed):
        return SidePotComparison("unknown_seat", reason="An award or return has no matching commitment.")
    if any(amount > awards.get(seat, 0) for seat, amount in side_awards.items()):
        return SidePotComparison("invalid_side_award", reason="Side awards exceed total awards.")
    return None


def compare_side_pot_self_money(
    committed: Mapping[str, int],
    awards: Mapping[str, int],
    side_awards: Mapping[str, int],
    returned: Mapping[str, int],
    rake: int,
    *,
    evidence: UnmatchedEvidence | None = None,
) -> SidePotComparison:
    """Compare gross debits and awards. A side label alone cannot prove a return."""
    invalid = _invalid_amounts(committed, awards, side_awards, returned, rake)
    if invalid is not None:
        return invalid
    gross, paid, refunds = sum(committed.values()), sum(awards.values()), sum(returned.values())
    residual = gross - paid - refunds - rake
    totals = SidePotComparison("unchanged", recorded_awards=paid, proposed_awards=paid,
                              recorded_pot=gross - refunds, proposed_pot=gross - refunds, residual=residual)
    if residual:
        return replace(totals, status="unbalanced", reason="Gross debits do not reconcile.")
    if refunds or len(committed) < 2:
        return replace(totals, reason="Returns already recorded or no comparison possible.")
    ranked = sorted(committed.items(), key=lambda item: item[1], reverse=True)
    (seat, largest), (_, second) = ranked[:2]
    excess = largest - second
    if not excess or side_awards.get(seat, 0) < excess:
        return replace(totals, reason="No matching excess in the labelled side award.")
    if evidence is None or evidence.seat != seat or evidence.amount != excess or not evidence.source.strip():
        return replace(totals, status="insufficient", reason="Source actions must establish the unmatched return.")
    return SidePotComparison("candidate", seat, excess, paid, paid - excess, gross, gross - excess,
                             residual, "Source actions establish the unmatched return.",
                             "reclassify_verified_return", evidence.source)
