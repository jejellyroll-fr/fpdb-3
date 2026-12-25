"""Read-only checks on explicitly evidenced pot allocations (#1505, #1612).

Amounts are integer units of the caller's currency scale or tournament chip.
This module never evaluates cards or constructs pots. In particular, legacy
HandsPots rows can be based on retrospective evaluation and are not, on their
own, proof of a recorded side award. Callers must establish provenance first.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction


@dataclass(frozen=True)
class Payment:
    seat: int | None
    amount: int
    side: str | None = None


@dataclass(frozen=True)
class PotSlice:
    pot: int
    board: int
    net: int
    eligible: frozenset[int]
    payments: tuple[Payment, ...]
    high: frozenset[int] | None = None
    low: frozenset[int] | None = None
    # None means qualification is unknown. An empty low set means no low.
    low_qualified: bool | None = None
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
    return type(value) is int and value >= 0


def classify_slice(pot: PotSlice) -> SliceResult:
    """Classify only completely observed, conserved contested side awards.

    Winner sets must come from recorded evidence, including ties. Fractions
    describe entitlement before odd-chip distribution. Variant adapters must
    establish what high and low mean and whether a low qualifies.
    """
    def result(status, reason, outcomes=None, quarters=frozenset(), paid=None):
        return SliceResult(pot.pot, pot.board, status, reason, outcomes or {}, quarters, paid or {})

    if not _amount(pot.net) or not pot.eligible:
        return result("conflicting", "invalid_pot")
    if any(not _amount(p.amount) for p in pot.payments):
        return result("conflicting", "invalid_payment")
    if any(p.seat is not None and p.seat not in pot.eligible for p in pot.payments):
        return result("conflicting", "ineligible_payment")
    if any(p.seat is None for p in pot.payments):
        return result("insufficient", "unresolved_seat")
    if sum(p.amount for p in pot.payments) != pot.net:
        return result("conflicting", "slice_not_conserved")
    paid = Counter()
    for payment in pot.payments:
        paid[payment.seat] += payment.amount
    if len(pot.eligible) == 1:
        return result("uncontested", "single_eligible_seat", paid=paid)
    if not pot.source or pot.high is None or pot.low is None or pot.low_qualified is None:
        return result("insufficient", "missing_component_evidence", paid=paid)
    if not pot.high or not pot.high <= pot.eligible or not pot.low <= pot.eligible:
        return result("conflicting", "invalid_winner_set", paid=paid)
    if bool(pot.low) != pot.low_qualified:
        return result("conflicting", "low_qualification_mismatch", paid=paid)
    winners = {"hi": pot.high, "low": pot.low}
    by_side = Counter()
    for payment in pot.payments:
        if payment.side not in winners or payment.seat not in winners[payment.side]:
            return result("conflicting", "payment_component_mismatch", paid=paid)
        by_side[payment.side, payment.seat] += payment.amount
    # The high side receives the odd chip in a split. Within a tied side,
    # either seat can receive the odd chip unless seat priority is evidenced.
    side_amounts = {"hi": (pot.net + 1) // 2, "low": pot.net // 2} if pot.low else {"hi": pot.net, "low": 0}
    for side, seats in winners.items():
        if not seats:
            continue
        base, odd = divmod(side_amounts[side], len(seats))
        values = [by_side[side, seat] for seat in seats]
        if sum(values) != side_amounts[side] or any(v not in {base, base + bool(odd)} for v in values):
            return result("conflicting", "component_amount_mismatch", paid=paid)
    outcomes = {}
    quarters = set()
    for seat in pot.eligible:
        hi = seat in pot.high
        lo = seat in pot.low
        share = (Fraction(1, 2 * len(pot.high)) if hi else Fraction(0)) if pot.low else (
            Fraction(1, len(pot.high)) if hi else Fraction(0)
        )
        if lo:
            share += Fraction(1, 2 * len(pot.low))
        if share == 1:
            outcomes[seat] = "scoop" if pot.low else "scoop_no_low"
        elif not pot.low and hi:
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
    return result("resolved", "recorded_components", outcomes, frozenset(quarters), paid)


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
class Reconciliation:
    status: str
    reason: str
    convention: str | None
    source: str | None
    gross: int
    returned: int
    paid: int
    charges: int | None
    external: int
    residual: int | None
    seat_checked: bool = False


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
    gross = sum(p.amount for p in contributions)
    returned = sum(p.amount for p in returns)
    paid = sum(p.amount for p in awards)
    residual = None if charges is None else gross + external - returned - paid - charges

    def result(status, reason, seat_checked=False):
        return Reconciliation(status, reason, convention, source, gross, returned, paid, charges, external, residual, seat_checked)

    if any(not _amount(p.amount) for p in entries) or not _amount(external) or (
        charges is not None and not _amount(charges)
    ) or (declared is not None and not _amount(declared)):
        return result("conflicting", "invalid_amount")
    if convention not in {None, "gross", "net"}:
        return result("unsupported", "unknown_summary_convention")
    if declared is not None:
        if not source:
            return result("insufficient", "missing_summary_source")
        if convention is None:
            return result("insufficient", "unknown_summary_convention")
        expected = gross + external - (returned if convention == "net" else 0)
        if declared != expected:
            return result("conflicting", "declared_total_mismatch")
    if residual is not None and residual != 0:
        return result("conflicting", "ledger_total_mismatch")
    if any(p.seat is None for p in entries):
        return result("insufficient", "unresolved_seat")
    if pots:
        try:
            slices = classify_slices(pots)
        except ValueError:
            return result("conflicting", "duplicate_pot_board")
        if any(s.status == "conflicting" for s in slices):
            return result("conflicting", "invalid_pot_allocation")
        if any(s.status == "insufficient" for s in slices):
            return result("insufficient", "unresolved_pot_allocation")
        expected_seats = Counter()
        for s in slices:
            expected_seats.update(s.paid)
        actual_seats = Counter()
        for payment in awards:
            actual_seats[payment.seat] += payment.amount
        if expected_seats != actual_seats:
            return result("conflicting", "seat_award_mismatch")
    if charges is None:
        return result("insufficient", "undocumented_charges")
    return result("balanced", "ledger_balanced", seat_checked=bool(pots))


def reconcile_hand(
    hand,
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
    if type(scale) is not int or scale <= 0:
        raise ValueError("scale must be a positive integer")

    def units(value):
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
        contributions, returns, awards, charges=charges, external=units(pot.stp),
        declared=declared, convention=convention, source=source, pots=pots,
    )
    if getattr(hand, "cashOutAmounts", None):
        return replace(check, status="unsupported", reason="cashout_requires_separate_evidence", seat_checked=False)
    if pots and pot.pots:
        # totalPot stores common money and the house addition outside its
        # first layer. Compare the supplied board slices to those layers.
        layers = {i: units(amount) for i, (amount, _) in enumerate(pot.pots)}
        layers[0] += units(sum(pot.common.values()) + pot.stp)
        net_by_pot = Counter()
        for item in pots:
            net_by_pot[item.pot] += item.net
        if set(net_by_pot) != set(layers) or any(net_by_pot[i] > layers[i] for i in layers):
            return replace(check, status="conflicting", reason="pot_layer_mismatch", seat_checked=False)
        if charges is not None and sum(layers.values()) - sum(net_by_pot.values()) != charges:
            return replace(check, status="conflicting", reason="pot_charge_mismatch", seat_checked=False)
        for item in pots:
            contributors = {seat_for(name) for name in pot.pots[item.pot][1] if name in pot.contenders}
            if item.pot == 0:
                contributors.update(
                    seat_for(name) for name, amount in pot.common.items()
                    if amount > 0 and name not in getattr(hand, "folded", ())
                )
            if not item.eligible <= contributors:
                return replace(check, status="conflicting", reason="pot_eligibility_mismatch", seat_checked=False)
    return check
