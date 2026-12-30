"""Read-only checks on explicitly evidenced pot allocations (#1505, #1612).

Amounts are integer units of the caller's currency scale or tournament chip.
This module never evaluates cards or constructs pots. In particular, legacy
HandsPots rows can be based on retrospective evaluation and are not, on their
own, proof of a recorded side award. Callers must establish provenance first.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fpdb_3_legacy.Hand import Hand


@dataclass(frozen=True)
class Payment:
    seat: int | None
    amount: int
    side: str | None = None


@dataclass(frozen=True)
class PotComponents:
    """Recorded high/low winners and low qualification for one pot slice."""

    high: frozenset[int] | None = None
    low: frozenset[int] | None = None
    # None means qualification is unknown. An empty low set means no low.
    low_qualified: bool | None = None


@dataclass(frozen=True)
class PotSlice:
    pot: int
    board: int
    net: int
    eligible: frozenset[int]
    payments: tuple[Payment, ...]
    components: PotComponents = PotComponents()
    source: str | None = None


@dataclass(frozen=True)
class SliceResult:
    pot: int
    board: int
    status: str
    reason: str
    outcomes: Mapping[int, str]
    quarters: frozenset[int]
    paid: Mapping[int, int]


def _amount(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _slice_error(pot: PotSlice) -> tuple[str, str] | None:
    if not _amount(pot.net) or not pot.eligible:
        return "conflicting", "invalid_pot"
    if any(not _amount(p.amount) for p in pot.payments):
        return "conflicting", "invalid_payment"
    if any(p.seat is not None and p.seat not in pot.eligible for p in pot.payments):
        return "conflicting", "ineligible_payment"
    if any(p.seat is None for p in pot.payments):
        return "insufficient", "unresolved_seat"
    if sum(p.amount for p in pot.payments) != pot.net:
        return "conflicting", "slice_not_conserved"
    return None


def _component_error(pot: PotSlice) -> str | None:
    if (
        not pot.components.high
        or pot.components.low is None
        or not pot.components.high <= pot.eligible
        or not pot.components.low <= pot.eligible
    ):
        return "invalid_winner_set"
    if bool(pot.components.low) != pot.components.low_qualified:
        return "low_qualification_mismatch"
    winners = {"hi": pot.components.high, "low": pot.components.low}
    by_side: Counter[tuple[str | None, int | None]] = Counter()
    for payment in pot.payments:
        if payment.side not in winners or payment.seat not in winners[payment.side]:
            return "payment_component_mismatch"
        by_side[payment.side, payment.seat] += payment.amount
    # The high side receives the odd chip in a split. Within a tied side,
    # either seat can receive the odd chip unless seat priority is evidenced.
    amounts = {"hi": (pot.net + 1) // 2, "low": pot.net // 2} if pot.components.low else {"hi": pot.net, "low": 0}
    for side, seats in winners.items():
        if not seats:
            continue
        base, odd = divmod(amounts[side], len(seats))
        values = [by_side[side, seat] for seat in seats]
        if sum(values) != amounts[side] or any(v not in {base, base + bool(odd)} for v in values):
            return "component_amount_mismatch"
    return None


def _slice_outcomes(pot: PotSlice, high: frozenset[int], low: frozenset[int]) -> tuple[dict[int, str], frozenset[int]]:
    outcomes = {}
    quarters = set()
    for seat in pot.eligible:
        hi, lo = seat in high, seat in low
        share = Fraction(1, (2 if low else 1) * len(high)) if hi else Fraction(0)
        if lo:
            share += Fraction(1, 2 * len(low))
        if share == 1:
            outcomes[seat] = "scoop" if low else "scoop_no_low"
        elif not low and hi:
            outcomes[seat] = "partial_no_low"
        elif hi and lo:
            outcomes[seat] = "partial_both"
        elif hi:
            outcomes[seat] = "high_only"
        elif lo:
            outcomes[seat] = "low_only"
        else:
            outcomes[seat] = "no_award"
        if share == Fraction(1, 4):
            quarters.add(seat)
    return outcomes, frozenset(quarters)


def classify_slice(pot: PotSlice) -> SliceResult:
    """Classify completely observed, conserved contested side awards.

    Winner sets must come from recorded evidence, including ties. Fractions
    describe entitlement before odd-chip distribution. Variant adapters must
    establish what high and low mean and whether a low qualifies.
    """

    def result(
        status: str, reason: str, outcomes: Mapping[int, str] | None = None,
        quarters: frozenset[int] = frozenset(), paid: Mapping[int, int] | None = None,
    ) -> SliceResult:
        return SliceResult(pot.pot, pot.board, status, reason, outcomes or {}, quarters, paid or {})

    error = _slice_error(pot)
    if error:
        return result(*error)
    paid: Counter[int] = Counter()
    for payment in pot.payments:
        if payment.seat is None:
            return result("insufficient", "unresolved_seat")
        paid[payment.seat] += payment.amount
    if len(pot.eligible) == 1:
        return result("uncontested", "single_eligible_seat", paid=paid)
    if (
        not pot.source
        or pot.components.high is None
        or pot.components.low is None
        or pot.components.low_qualified is None
    ):
        return result("insufficient", "missing_component_evidence", paid=paid)
    reason = _component_error(pot)
    if reason:
        return result("conflicting", reason, paid=paid)
    outcomes, quarters = _slice_outcomes(pot, pot.components.high, pot.components.low)
    return result("resolved", "recorded_components", outcomes, quarters, paid)


def classify_slices(pots: Sequence[PotSlice]) -> tuple[SliceResult, ...]:
    """Reject repeated identities rather than counting a slice twice."""
    keys = [(p.pot, p.board) for p in pots]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate pot/board identity")
    return tuple(classify_slice(p) for p in pots)


def hand_scoop(pots: Sequence[PotSlice], seat: int) -> bool | None:
    """Scoop across eligible contested slices, excluding refunds and solo pots."""
    results = classify_slices(pots)
    relevant = [r for p, r in zip(pots, results, strict=True) if seat in p.eligible and len(p.eligible) > 1]
    if not relevant or any(r.status != "resolved" for r in relevant):
        return None
    return all(r.outcomes[seat] in {"scoop", "scoop_no_low"} for r in relevant)


@dataclass(frozen=True)
class ReconciliationAmounts:
    """Amounts compared under the recorded ledger convention."""

    gross: int
    returned: int
    paid: int
    charges: int | None
    external: int
    residual: int | None


@dataclass(frozen=True)
class Reconciliation:
    status: str
    reason: str
    convention: str | None
    source: str | None
    amounts: ReconciliationAmounts
    seat_checked: bool = False


def _component_award_error(pots: Sequence[PotSlice], awards: Sequence[Payment]) -> tuple[str, str] | None:
    if not any(payment.side is not None for payment in awards):
        return None
    allocated: Counter[tuple[int | None, str | None]] = Counter()
    observed: Counter[tuple[int | None, str | None]] = Counter()
    for pot in pots:
        for payment in pot.payments:
            allocated[payment.seat, payment.side] += payment.amount
    for payment in awards:
        if payment.side is not None:
            observed[payment.seat, payment.side] += payment.amount
    for (seat, side), amount in observed.items():
        missing = amount - allocated[seat, side]
        if missing > 0:
            if missing <= allocated[seat, None]:
                return "insufficient", "unverified_component_allocation"
            return "conflicting", "component_award_mismatch"
    return _component_deficit_error(allocated, observed, awards)


def _component_deficit_error(
    allocated: Counter[tuple[int | None, str | None]], observed: Counter[tuple[int | None, str | None]],
    awards: Sequence[Payment],
) -> tuple[str, str] | None:
    untagged = Counter(payment.seat for payment in awards if payment.side is None and payment.amount > 0)
    for (seat, side), amount in allocated.items():
        if side is not None and observed[seat, side] < amount:
            if untagged[seat]:
                return "insufficient", "unverified_component_allocation"
            return "conflicting", "component_award_mismatch"
    return None


def _allocation_error(pots: Sequence[PotSlice], awards: Sequence[Payment]) -> tuple[str, str] | None:
    try:
        slices = classify_slices(pots)
    except ValueError:
        return "conflicting", "duplicate_pot_board"
    if any(s.status == "conflicting" for s in slices):
        return "conflicting", "invalid_pot_allocation"
    if any(s.status == "insufficient" and s.reason != "missing_component_evidence" for s in slices):
        return "insufficient", "unresolved_pot_allocation"
    expected_seats: Counter[int] = Counter()
    for item in slices:
        expected_seats.update(item.paid)
    actual_seats: Counter[int] = Counter()
    for payment in awards:
        if payment.seat is None:
            return "insufficient", "unresolved_seat"
        actual_seats[payment.seat] += payment.amount
    if expected_seats != actual_seats:
        return "conflicting", "seat_award_mismatch"
    return _component_award_error(pots, awards)


def _summary_error(
    declared: int | None, convention: str | None, source: str | None, gross: int, returned: int, external: int,
) -> tuple[str, str] | None:
    if convention not in {None, "gross", "net"}:
        return "unsupported", "unknown_summary_convention"
    if declared is None:
        return None
    if not source:
        return "insufficient", "missing_summary_source"
    if convention is None:
        return "insufficient", "unknown_summary_convention"
    expected = gross + external - (returned if convention == "net" else 0)
    if declared != expected:
        return "conflicting", "declared_total_mismatch"
    return None


def _refund_mismatch(contributions: Sequence[Payment], returns: Sequence[Payment]) -> bool:
    committed_by_seat: Counter[int] = Counter()
    returned_by_seat: Counter[int] = Counter()
    for payment in contributions:
        if payment.seat is None:
            raise ValueError("unresolved contribution seat")
        committed_by_seat[payment.seat] += payment.amount
    for payment in returns:
        if payment.seat is None:
            raise ValueError("unresolved return seat")
        returned_by_seat[payment.seat] += payment.amount
    return any(amount > committed_by_seat[seat] for seat, amount in returned_by_seat.items())


def _seat_error(
    entries: Sequence[Payment], contributions: Sequence[Payment], returns: Sequence[Payment],
) -> tuple[str, str] | None:
    if any(p.seat is None for p in entries):
        return "insufficient", "unresolved_seat"
    if _refund_mismatch(contributions, returns):
        return "conflicting", "seat_refund_mismatch"
    return None


def _valid_amounts(entries: Sequence[Payment], external: int, charges: int | None, declared: int | None) -> bool:
    return (
        all(_amount(p.amount) for p in entries)
        and _amount(external)
        and (charges is None or _amount(charges))
        and (declared is None or _amount(declared))
    )


def reconcile_ledger(
    contributions: Sequence[Payment],
    returns: Sequence[Payment],
    awards: Sequence[Payment],
    *,
    charges: int | None,
    external: int = 0,
    declared: int | None = None,
    convention: str | None = None,
    source: str | None = None,
    pots: Sequence[PotSlice] = (),
) -> Reconciliation:
    """Compare native ledger entries without modifying import decisions.

    Contributions are gross before returns. Charges must be independently
    documented, including an explicit zero. A declared net pot is after
    returns and before charges. Source identifies a convention, never a hand.
    """
    entries = (*contributions, *returns, *awards)
    valid = _valid_amounts(entries, external, charges, declared)
    gross = sum(p.amount for p in contributions) if valid else 0
    returned = sum(p.amount for p in returns) if valid else 0
    paid = sum(p.amount for p in awards) if valid else 0
    residual = None if charges is None or not valid else gross + external - returned - paid - charges

    def result(status: str, reason: str, seat_checked: bool = False) -> Reconciliation:
        return Reconciliation(
            status, reason, convention, source,
            ReconciliationAmounts(gross, returned, paid, charges, external, residual), seat_checked,
        )

    if not valid:
        return result("conflicting", "invalid_amount")
    error = _summary_error(declared, convention, source, gross, returned, external)
    if not error and residual is not None and residual != 0:
        error = "conflicting", "ledger_total_mismatch"
    if not error:
        error = _seat_error(entries, contributions, returns)
    if not error and pots:
        error = _allocation_error(pots, awards)
    if error:
        return result(*error)
    if charges is None:
        return result("insufficient", "undocumented_charges")
    return result("balanced", "ledger_balanced", True) if pots else result("totals_balanced", "seat_awards_unverified")


def reconcile_hand(
    hand: Hand,
    *,
    scale: int,
    charges: int | None,
    declared: int | None = None,
    convention: str | None = None,
    source: str | None = None,
    pots: Sequence[PotSlice] = (),
) -> Reconciliation:
    """Adapt a parsed Hand's existing ledger without changing it.

    Invoke before totalPot if source amounts are needed before adjustment.
    ``charges`` and ``declared`` must come from independently captured source
    fields. The Hand ledger already removes recorded returns from committed
    money, so add them back to gross exactly once. Cashouts mix insurance and
    awards in ``collected`` and require a separate source adapter.
    """
    if not isinstance(scale, int) or isinstance(scale, bool) or scale <= 0:
        raise ValueError("scale must be a positive integer")

    def units(value: Decimal | int | str) -> int:
        scaled = Decimal(str(value)) * scale
        if scaled != scaled.to_integral_value():
            raise ValueError("amount is not representable in the supplied scale")
        return int(scaled)

    names = {}
    for seat, name, *_ in hand.players:
        names[name] = seat if name not in names else None
    seat_for = names.get
    pot = hand.pot
    contributions = []
    for name in set(pot.committed) | set(pot.common) | set(pot.returned):
        amount = pot.committed.get(name, 0) + pot.common.get(name, 0) + pot.returned.get(name, 0)
        contributions.append(Payment(seat_for(name), units(amount)))
    returns = [Payment(seat_for(name), units(amount)) for name, amount in pot.returned.items()]
    awards = [Payment(seat_for(name), units(amount)) for name, amount in hand.collected]
    check = reconcile_ledger(
        contributions,
        returns,
        awards,
        charges=charges,
        external=units(pot.stp),
        declared=declared,
        convention=convention,
        source=source,
        pots=pots,
    )
    if getattr(hand, "cashOutAmounts", None):
        return replace(check, status="unsupported", reason="cashout_requires_separate_evidence", seat_checked=False)
    if check.reason in {"invalid_pot_allocation", "unresolved_seat"}:
        return check
    return _check_hand_layers(check, hand, pots, charges, units, seat_for)


def _check_hand_layers(
    check: Reconciliation, hand: Hand, pots: Sequence[PotSlice], charges: int | None,
    units: Callable[[Decimal | int | str], int], seat_for: Callable[[str], int | None],
) -> Reconciliation:
    if not pots:
        return check
    if not hand.pot.pots:
        if check.status == "balanced":
            return replace(check, status="insufficient", reason="missing_native_pot_layers", seat_checked=False)
        return check
    reason = _layer_error(hand, pots, charges, units, seat_for)
    if reason:
        return replace(check, status="conflicting", reason=reason, seat_checked=False)
    return check


def _layer_error(
    hand: Hand, pots: Sequence[PotSlice], charges: int | None,
    units: Callable[[Decimal | int | str], int], seat_for: Callable[[str], int | None],
) -> str | None:
    pot = hand.pot
    # totalPot stores common money and the house addition outside its
    # first layer. Compare the supplied board slices to those layers.
    layers = {i: units(amount) for i, (amount, _) in enumerate(pot.pots)}
    layers[0] += units(sum(pot.common.values()) + pot.stp)
    net_by_pot: Counter[int] = Counter()
    for item in pots:
        net_by_pot[item.pot] += item.net
    if set(net_by_pot) != set(layers) or any(net_by_pot[i] > layers[i] for i in layers):
        return "pot_layer_mismatch"
    if charges is not None and sum(layers.values()) - sum(net_by_pot.values()) != charges:
        return "pot_charge_mismatch"
    for item in pots:
        contributors = {seat_for(name) for name in pot.pots[item.pot][1] if name in pot.contenders}
        if item.pot == 0:
            contributors.update(
                seat_for(name)
                for name, amount in pot.common.items()
                if amount > 0 and name not in getattr(hand, "folded", ())
            )
        if item.eligible != contributors:
            return "pot_eligibility_mismatch"
    return None
