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
    reconcile_native_summary,
)
from fpdb_3_legacy.pot_settlement_evidence import Reconciliation, reconcile_hand


@dataclass(frozen=True)
class FinancialStage:
    ledger: Reconciliation
    native: MoneyComparison


@dataclass(frozen=True)
class FinancialDiagnostic:
    parsed: FinancialStage
    stored: FinancialStage | None


def _stage(
    hand: Any, evidence: NativeMoney | NativeSummary, board_awards: Mapping[str, Sequence[Decimal]] | None = None
) -> FinancialStage:
    # This is internal consistency only. A calculated rake can balance the
    # ledger but is never evidence of a native charge in the separate check.
    rake = getattr(hand, "rake", None)
    try:
        units = None if rake is None else Decimal(str(rake)) * 100
    except (InvalidOperation, ValueError):
        units = None
    charges = (
        int(units)
        if units is not None and units.is_finite() and units >= 0 and units == units.to_integral_value()
        else None
    )
    ledger = reconcile_hand(hand, scale=100, charges=charges)
    if isinstance(evidence, NativeMoney):
        native = compare_native_money(hand, evidence, board_awards=board_awards)
    else:
        check = reconcile_native_summary(hand, evidence)
        native = (
            MoneyComparison(check.ledger.status, check.ledger.reason)
            if check.ledger is not None
            else MoneyComparison(check.summary.status, check.summary.reason)
        )
    return FinancialStage(ledger, native)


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
    Winamax cash formats. Other formats remain unsupported. Pass a separately
    reopened and assembled hand to obtain storage evidence. For iPoker, pass
    board awards read from stored HandsPots rows, grouped by player and board
    in source order. The reopened Hand alone may lack those rows.
    """
    if stored_board_awards is not None and (stored is None or room != "iPoker"):
        raise ValueError("stored board awards require an iPoker stored hand")
    evidence: NativeMoney | NativeSummary
    if room == "WinningPoker":
        evidence = capture_wpn_money(source_text)
    elif room == "iPoker":
        evidence = capture_ipoker_money(source_text)
    else:
        evidence = capture_native_summary(room, source_text)
    return FinancialDiagnostic(
        _stage(parsed, evidence), None if stored is None else _stage(stored, evidence, stored_board_awards)
    )
