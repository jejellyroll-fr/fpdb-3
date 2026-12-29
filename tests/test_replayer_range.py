"""Decision-time range analysis for the replayer (#1689)."""

from decimal import Decimal as D
from unittest.mock import Mock

import pytest

from fpdb_3_legacy.equity import EquityEngine, EquityResult, PlayerEquity, WeightedPocket
from fpdb_3_legacy.replayer_range import evaluate_replay_range


def test_replay_range_reports_blockers_normalization_and_call_ev():
    engine = Mock(spec=EquityEngine)
    engine.evaluate_weighted_range.return_value = EquityResult(
        (PlayerEquity(D(".45"), 45, 0, 55), PlayerEquity(D(".55"), 55, 0, 45)), 100, False
    )
    result = evaluate_replay_range(
        engine,
        hero=("As", "Kd"),
        board=("2c", "3d", "4h", "5s", "9c"),
        opponent=(
            WeightedPocket(("Ah", "Kh"), D(2)),
            WeightedPocket(("Kh", "Ah"), D(1)),
            WeightedPocket(("Qc", "Qd"), D(1)),
            WeightedPocket(("As", "Qh"), D(6)),
        ),
        model="manual",
        version=2,
        call=D(15),
        eligible_final_pot=D(50),
        rake=D(0),
        closing=True,
    )
    assert result.inspection.blocked_count == 1
    assert result.inspection.legal_weight == 4
    assert result.inspection.total_weight == 10
    assert [entry.weight for entry in result.inspection.legal] == [D(".75"), D(".25")]
    assert result.samples == 100
    assert result.economics is not None and result.economics.call_ev == D("7.5")
    args, kwargs = engine.evaluate_weighted_range.call_args
    assert args == ("holdem", ("As", "Kd"), (result.inspection.legal,), ("2c", "3d", "4h", "5s", "9c"))
    assert kwargs["range_model"] == "manual" and kwargs["range_version"] == 2


def test_no_legal_range_does_not_call_engine():
    engine = Mock(spec=EquityEngine)
    result = evaluate_replay_range(
        engine, hero=("As", "Kd"), board=(), opponent=(WeightedPocket(("As", "Qh")),),
        model="manual", version=1, call=None, eligible_final_pot=None, rake=None, closing=False,
    )
    assert result.equity is None and result.inspection.blocked_count == 1
    engine.evaluate_weighted_range.assert_not_called()


@pytest.mark.parametrize("weight", [D(0), D(-1), D("NaN"), D("Infinity")])
def test_replay_range_rejects_invalid_weights(weight):
    with pytest.raises(ValueError):
        evaluate_replay_range(
            Mock(spec=EquityEngine), hero=("As", "Kd"), board=(), opponent=(WeightedPocket(("Qh", "Js"), weight),),
            model="manual", version=1, call=None, eligible_final_pot=None, rake=None, closing=False,
        )
