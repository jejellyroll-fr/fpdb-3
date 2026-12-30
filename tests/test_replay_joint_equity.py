"""Independent controls for joint weighted showdown shares."""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy import equity
from fpdb_3_legacy.equity import EquityEngine, EquityResult, PlayerEquity, WeightedPocket
from fpdb_3_legacy.replay_joint_equity import SeatRange, evaluate_joint_ranges
from fpdb_3_legacy.replay_weighted_equity import _ReplayCancelled

HERO = ("Ac", "Qc")
BOARD = ("Ah", "Kd", "7c", "4s", "2d")
RANGES = (
    SeatRange("Seat 2", (WeightedPocket(("Ad", "Jc"), Decimal(2)), WeightedPocket(("7d", "7s")))),
    SeatRange("Seat 5", (WeightedPocket(("As", "Qd"), Decimal(3)), WeightedPocket(("Ad", "Td")))),
)


class JointControl:
    def __init__(self):
        self.calls = []

    def evaluate_exact(self, _game, pockets, _board, **_kwargs):
        self.calls.append(pockets)
        # Hero ties AQ when the other opponent has AJ, and loses to a set.
        share = Decimal("0.5") if any(set(p) == {"Ad", "Jc"} for p in pockets) else Decimal(0)
        return EquityResult((PlayerEquity(share, 0, 0, 0),), 1, True)

    def evaluate_weighted_range(self, _game, _hero, ranges, _board, **kwargs):
        assert len(ranges) == 2 and all(len(r) == 1 for r in ranges)
        self.calls.append(kwargs)
        return EquityResult((PlayerEquity(Decimal("0.5"), 0, 0, 0),), kwargs["iterations"], False)


def test_joint_weights_exclude_collisions_and_preserve_seats():
    result = evaluate_joint_ranges("holdem", HERO, RANGES, BOARD, JointControl())
    assert result.seats == ("Seat 2", "Seat 5")
    assert result.conflicting_assignments == 1
    assert sorted(h.weight for h in result.holdings) == [Decimal("0.1"), Decimal("0.3"), Decimal("0.6")]
    assert result.equity == Decimal("0.3") and result.exhaustive
    scaled = tuple(replace(r, pockets=tuple(replace(p, weight=p.weight * 10) for p in r.pockets)) for r in RANGES)
    assert evaluate_joint_ranges("holdem", HERO, scaled[::-1], BOARD, JointControl()).equity == result.equity


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_native_three_way_river_matches_independent_share():
    result = evaluate_joint_ranges("holdem", HERO, RANGES, BOARD, EquityEngine())
    assert result.equity == Decimal("0.3")


def test_sampled_joint_assignments_are_seeded_and_budgeted():
    engine = JointControl()
    result = evaluate_joint_ranges("holdem", HERO, RANGES, BOARD[:3], engine, iterations=10, seed=7)
    assert result.equity == Decimal("0.5") and not result.exhaustive and result.samples == 10
    assert [call["seed"] for call in engine.calls] == [7, 8, 9]
    assert sum(call["iterations"] for call in engine.calls) == 10
    with pytest.raises(ValueError, match="sample budget"):
        evaluate_joint_ranges("holdem", HERO, RANGES, BOARD[:3], engine, iterations=2)


def test_joint_empty_and_invalid_ranges():
    collision = (SeatRange("A", (WeightedPocket(("Ad", "Jc")),)),
                 SeatRange("B", (WeightedPocket(("Ad", "Td")),)))
    with pytest.raises(ValueError, match="collision-free"):
        evaluate_joint_ranges("holdem", HERO, collision, BOARD, JointControl())
    with pytest.raises(ValueError, match="distinct seat"):
        evaluate_joint_ranges("holdem", HERO, (RANGES[0], RANGES[0]), BOARD, JointControl())
    blocked = (SeatRange("A", (WeightedPocket(("Ac", "Jc")),)),)
    with pytest.raises(ValueError, match="No legal"):
        evaluate_joint_ranges("holdem", HERO, blocked, BOARD, JointControl())


def test_joint_cancellation_stops_before_native_calls():
    engine = JointControl()
    with pytest.raises(_ReplayCancelled):
        evaluate_joint_ranges("holdem", HERO, RANGES, BOARD, engine, cancelled=lambda: True)
    assert not engine.calls


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_native_plo4_three_way_uses_omaha_rules():
    ranges = (SeatRange("A", (WeightedPocket(("9s", "8s", "2d", "3d")),)),
              SeatRange("B", (WeightedPocket(("Ah", "Kh", "2h", "3h")),)))
    result = evaluate_joint_ranges("omahahi", ("As", "Ks", "2c", "3c"), ranges,
                                   ("Qs", "Js", "Ts", "9d", "8h"), EquityEngine())
    assert result.equity == 1

def test_replay_request_requires_every_live_seat_and_withholds_ev():
    from fpdb_3_legacy.replay_context import SEAT_IN_HAND, SeatContext
    from fpdb_3_legacy.replay_weighted_equity import evaluate_replay_range
    from tests.test_replay_weighted_equity import request

    base = request()
    third = SeatContext("Third", 3, 0, False, SEAT_IN_HAND, 5000, 2500)
    context = replace(base.context, seats=(*base.context.seats, third), board=(("FLOP", BOARD[:3]),
                       ("TURN", (BOARD[3],)), ("RIVER", (BOARD[4],))))
    req = replace(base, context=context, hero_cards=HERO, eligible_pots=None, eligible_pot_cents=None,
                  closing=False, opponent_ranges=(("Villain", RANGES[0].pockets), ("Third", RANGES[1].pockets)))
    result = evaluate_replay_range(req, JointControl())
    assert result.equity == Decimal("0.3") and result.call_ev_bb is None
    assert result.joint_seats == ("Villain", "Third") and result.joint_conflicts == 1
    assert evaluate_replay_range(replace(req, opponent_ranges=req.opponent_ranges[:1]), JointControl()).reason
    short = replace(third, status="all_in", committed=1000)
    invalid = replace(req, context=replace(context, seats=(*context.seats[:2], short)))
    assert evaluate_replay_range(invalid, JointControl()).reason

def test_joint_limits_and_mid_evaluation_cancellation(monkeypatch):
    from fpdb_3_legacy import replay_joint_equity as joint

    engine = JointControl()
    monkeypatch.setattr(joint, "MAX_JOINT_CANDIDATES", 3)
    with pytest.raises(ValueError, match="candidate limit"):
        evaluate_joint_ranges("holdem", HERO, RANGES, BOARD, engine)
    monkeypatch.setattr(joint, "MAX_JOINT_CANDIDATES", 10)
    monkeypatch.setattr(joint, "MAX_JOINT_EVALUATIONS", 2)
    with pytest.raises(ValueError, match="evaluation limit"):
        evaluate_joint_ranges("holdem", HERO, RANGES, BOARD, engine)
    monkeypatch.setattr(joint, "MAX_JOINT_EVALUATIONS", 10)
    with pytest.raises(_ReplayCancelled):
        evaluate_joint_ranges("holdem", HERO, RANGES, BOARD, engine, cancelled=lambda: bool(engine.calls))
    assert len(engine.calls) == 1
