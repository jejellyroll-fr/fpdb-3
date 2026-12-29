"""Read-only financial diagnostics for a parsed hand and an optional reopened hand.

Call `diagnose_financial_hand(room, source_text, parsed, stored=restored)` with
the original single-hand text captured before normalization. The caller owns
loading the hands. This module never opens or changes a database.

Ledger consistency, native agreement and the reopened result are separate
checks. A totals-only result does not establish seat or pot allocation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.native_everest_push import PushEvidence, capture_everest_push, compare_everest_push
from fpdb_3_legacy.native_money_evidence import (
    MoneyComparison,
    NativeMoney,
    capture_ipoker_money,
    capture_wpn_money,
    compare_native_money,
)
from fpdb_3_legacy.native_settlement_evidence import (
    NativeSummary,
    capture_native_summary,
    compare_winamax_awards,
    reconcile_native_summary,
)
from fpdb_3_legacy.native_stars_tournament import (
    ChipEvidence,
    capture_stars_tournament_chips,
    compare_stars_tournament_chips,
)
from fpdb_3_legacy.pot_settlement_evidence import Reconciliation, ReconciliationAmounts, reconcile_hand


@dataclass(frozen=True)
class FinancialStage:
    ledger: Reconciliation
    native: MoneyComparison
    source_ledger: Reconciliation | None


@dataclass(frozen=True)
class DeclaredFees:
    rake: int
    jackpot: int | None = None
    tax: int | None = None

    @property
    def total(self) -> int:
        return self.rake + (self.jackpot or 0) + (self.tax or 0)


@dataclass(frozen=True)
class NativeDeclaration:
    source: str | None
    convention: str | None
    scale: int
    declared_total: int | None
    declared_awards: int | None
    contributions: int | None
    fees: DeclaredFees | None

    @property
    def charges(self) -> int | None:
        return self.fees.total if self.fees else None

    @property
    def rake(self) -> int | None:
        return self.fees.rake if self.fees else None

    @property
    def jackpot(self) -> int | None:
        return self.fees.jackpot if self.fees else None

    @property
    def tax(self) -> int | None:
        return self.fees.tax if self.fees else None


@dataclass(frozen=True)
class FinancialDiagnostic:
    declaration: NativeDeclaration
    parsed: FinancialStage
    stored: FinancialStage | None


Evidence = NativeMoney | NativeSummary | ChipEvidence | PushEvidence


def _declaration(evidence: Evidence) -> NativeDeclaration:
    if isinstance(evidence, ChipEvidence):
        return NativeDeclaration(
            "PokerStars tournament chips",
            "net",
            1,
            evidence.total,
            sum(amount for _, amount, _ in evidence.awards) if evidence.awards else None,
            None,
            DeclaredFees(evidence.rake) if evidence.rake is not None else None,
        )
    if isinstance(evidence, PushEvidence):
        captured = evidence.status == "captured"
        gross = sum(amount for _, amount in evidence.gross) if captured else None
        return NativeDeclaration(
            "Everest source units",
            "gross",
            100,
            gross,
            sum(amount for _, amount in evidence.awards) if captured else None,
            gross,
            DeclaredFees(evidence.charges[0], tax=evidence.charges[1]) if captured else None,
        )
    if isinstance(evidence, NativeMoney):
        fees = DeclaredFees(evidence.fees.rake, jackpot=evidence.fees.jackpot) if evidence.fees else None
        return NativeDeclaration(
            evidence.source,
            evidence.bet_convention,
            100,
            None,
            evidence.declared_awards,
            sum(seat.bet for seat in evidence.seats) if evidence.seats else None,
            fees,
        )
    return NativeDeclaration(
        evidence.source,
        evidence.convention,
        evidence.scale,
        evidence.declared,
        None,
        None,
        DeclaredFees(evidence.charges) if evidence.charges is not None else None,
    )


def _invalid_ledger(*, charges: int | None, convention: str | None = None, source: str | None = None) -> Reconciliation:
    # No totals can be trusted after a failed conversion.
    return Reconciliation(
        "conflicting",
        "invalid_amount",
        convention,
        source,
        ReconciliationAmounts(0, 0, 0, charges, 0, None),
    )


def _reconcile_safely(
    hand: Any,
    *,
    scale: int,
    charges: int | None,
    declared: int | None = None,
    convention: str | None = None,
    source: str | None = None,
) -> Reconciliation:
    try:
        return reconcile_hand(
            hand, scale=scale, charges=charges, declared=declared, convention=convention, source=source
        )
    except (ValueError, ArithmeticError):
        return _invalid_ledger(charges=charges, convention=convention, source=source)


def _stage(
    hand: Any, evidence: Evidence, board_awards: Mapping[str, Sequence[Decimal]] | None = None
) -> FinancialStage:
    # This is internal consistency only. A calculated rake can balance the
    # ledger but is never evidence of a native charge in the separate check.
    scale = 1 if isinstance(evidence, ChipEvidence) and hand.gametype.get("type") == "tour" else 100
    rake = getattr(hand, "rake", None)
    try:
        units = None if rake is None else Decimal(str(rake)) * scale
    except (InvalidOperation, ValueError):
        units = None
    charges = (
        int(units)
        if units is not None and units.is_finite() and units >= 0 and units == units.to_integral_value()
        else None
    )
    ledger = (
        _invalid_ledger(charges=None)
        if rake is not None and charges is None
        else _reconcile_safely(hand, scale=scale, charges=charges)
    )
    if isinstance(evidence, ChipEvidence):
        chip_check = compare_stars_tournament_chips(hand, evidence)
        native = MoneyComparison(
            chip_check.status,
            chip_check.reason,
            tuple((seat, "award", expected, actual) for seat, expected, actual in chip_check.differences),
        )
        source_ledger = chip_check.ledger
    elif isinstance(evidence, PushEvidence):
        push_check = compare_everest_push(hand, evidence)
        native = MoneyComparison(push_check.status, push_check.reason, push_check.differences)
        source_ledger = (
            _reconcile_safely(
                hand,
                scale=100,
                charges=sum(evidence.charges),
                declared=sum(amount for _, amount in evidence.gross),
                convention="gross",
                source="Everest source units",
            )
            if evidence.status == "captured"
            else None
        )
    elif isinstance(evidence, NativeMoney):
        native = compare_native_money(hand, evidence, board_awards=board_awards)
        source_ledger = (
            _reconcile_safely(hand, scale=100, charges=evidence.charges, source=evidence.source)
            if evidence.status == "captured"
            else None
        )
    else:
        try:
            check = reconcile_native_summary(hand, evidence)
            source_ledger = check.ledger
            native = (
                MoneyComparison(check.ledger.status, check.ledger.reason)
                if check.ledger is not None
                else MoneyComparison(check.summary.status, check.summary.reason)
            )
            awards = compare_winamax_awards(hand, evidence)
            if awards is not None and awards.status != "balanced":
                component = "refund" if awards.reason == "native_return_mismatch" else "award"
                native = MoneyComparison(
                    awards.status, awards.reason,
                    tuple((seat, component, expected, actual) for seat, expected, actual in awards.differences),
                )
        except (ValueError, ArithmeticError):
            source_ledger = _invalid_ledger(
                charges=evidence.charges, convention=evidence.convention, source=evidence.source
            )
            native = MoneyComparison("conflicting", "invalid_parsed_amount")
    return FinancialStage(ledger, native, source_ledger)


def diagnose_financial_hand(
    room: str,
    source_text: str,
    parsed: Any,
    *,
    stored: Any | None = None,
    stored_board_awards: Mapping[str, Sequence[Decimal]] | None = None,
) -> FinancialDiagnostic:
    """Compare one hand without changing its ledger or its import decision.

    Supported formats are the explicitly recognized WPN, iPoker, Phenom and
    Winamax cash formats, PokerStars tournaments and Everest PUSH controls.
    Other formats remain unsupported. Pass a separately
    reopened and assembled hand to obtain storage evidence. For iPoker, pass
    board awards read from stored HandsPots rows, grouped by player and board
    in source order. The reopened Hand alone may lack those rows.
    """
    if stored_board_awards is not None and (stored is None or room != "iPoker"):
        raise ValueError("stored board awards require an iPoker stored hand")
    evidence = _capture(room, source_text)
    return _diagnose(evidence, parsed, stored, stored_board_awards)


def _capture(room: str, source_text: str) -> Evidence:
    if room == "PokerStars":
        return capture_stars_tournament_chips(source_text)
    if room == "Everest":
        return capture_everest_push(source_text)
    if room == "WinningPoker":
        return capture_wpn_money(source_text)
    if room == "iPoker":
        return capture_ipoker_money(source_text)
    return capture_native_summary(room, source_text)


def _diagnose(
    evidence: Evidence,
    parsed: Any,
    stored: Any | None,
    stored_board_awards: Mapping[str, Sequence[Decimal]] | None,
) -> FinancialDiagnostic:
    return FinancialDiagnostic(
        _declaration(evidence),
        _stage(parsed, evidence),
        None if stored is None else _stage(stored, evidence, stored_board_awards),
    )


def parse_with_financial_diagnostic(converter: Any, room: str, source_text: str) -> tuple[Any, FinancialDiagnostic]:
    """Capture a single native hand before passing it to the existing converter.

    The converter must be initialized for the source room. Parse errors propagate
    unchanged. This opt-in boundary does not change the normal import policy.
    """
    evidence = _capture(room, source_text)
    hand = converter.processHand(source_text)
    return hand, _diagnose(evidence, hand, None, None)
