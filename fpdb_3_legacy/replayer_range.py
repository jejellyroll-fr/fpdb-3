"""Post-session heads-up hold'em range analysis from decision-time inputs (#1689)."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from fpdb_3_legacy.equity import EquityEngine, RangeInspection, WeightedPocket, inspect_weighted_range
from fpdb_3_legacy.replayer_decision import RangeCallEconomics, range_call_economics


@dataclass(frozen=True)
class ReplayRangeResult:
    """An explicitly assumed range and its calculation provenance."""

    inspection: RangeInspection
    equity: Decimal | None
    samples: int
    exhaustive: bool
    model: str
    version: int
    economics: RangeCallEconomics | None


def evaluate_replay_range(
    engine: EquityEngine,
    *,
    hero: Sequence[str],
    board: Sequence[str],
    opponent: Sequence[WeightedPocket],
    model: str,
    version: int,
    call: Decimal | None,
    eligible_final_pot: Decimal | None,
    rake: Decimal | None,
    closing: bool,
    iterations: int = 20_000,
    seed: int = 0,
) -> ReplayRangeResult:
    """Evaluate only cards visible at the decision and the user-supplied range.

    The caller supplies the decision-time board and Hero cards. No opponent
    showdown cards or later replay state are accepted by this interface.
    """
    if len(hero) != 2 or len(board) not in (0, 3, 4, 5):
        raise ValueError("Heads-up hold'em requires two Hero cards and a valid board")
    if not model or version <= 0 or iterations <= 0:
        raise ValueError("A range model, positive version and sample count are required")
    inspection = inspect_weighted_range("holdem", opponent, (*hero, *board))
    if not inspection.legal:
        return ReplayRangeResult(inspection, None, 0, False, model, version, None)
    result = engine.evaluate_weighted_range(
        "holdem", hero, (inspection.legal,), board, iterations=iterations, seed=seed,
        range_model=model, range_version=version,
    )
    equity = result.players[0].equity
    economics = range_call_economics(
        equity, call=call, eligible_final_pot=eligible_final_pot, rake=rake, closing=closing,
    )
    return ReplayRangeResult(inspection, equity, result.samples, result.exhaustive, model, version, economics)
