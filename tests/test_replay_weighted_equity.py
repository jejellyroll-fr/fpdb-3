"""Controls for post-session explicit weighted replay analysis."""

from dataclasses import replace
from decimal import Decimal
from itertools import combinations
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import equity as equity_module
from fpdb_3_legacy.equity import EquityEngine, EquityResult, PlayerEquity, WeightedPocket
from fpdb_3_legacy.equity_async import EquitySubmission
from fpdb_3_legacy.replay_context import (
    DIAG_ACTION_COUNT_MISMATCH,
    DIAG_ACTION_ORDER_MISMATCH,
    DIAG_CAP_FROM_HAND,
    DIAG_STEPS_OUT_OF_SYNC,
    KIND_DECISION,
    PHASE_PRE_ACTION,
    SEAT_ACTOR,
    SEAT_IN_HAND,
    NextAction,
    ReplayContext,
    SeatContext,
)
from fpdb_3_legacy.replay_weighted_equity import (
    MAX_REPLAY_HOLDING_EVALUATIONS,
    AsyncReplayRange,
    ReplayRangeRequest,
    evaluate_replay_range,
    replay_range_request,
)
from fpdb_3_legacy.replayer_decision import HeroDecision


def request():
    context = ReplayContext(
        version=1, db_hand_id=1, site_hand_no="1", frame_index=8, phase=PHASE_PRE_ACTION,
        street="RIVER", actions_applied=8, last_action=None,
        next_action=NextAction(9, "RIVER", 3, 2, "Hero", 1, KIND_DECISION),
        board=(("FLOP", ("Ah", "Kd", "7c")), ("TURN", ("4s",)), ("RIVER", ("2d",))),
        pot=3500, seats=(SeatContext("Hero", 1, 0, True, SEAT_ACTOR, 5000, 1000),
                         SeatContext("Villain", 2, -1, False, SEAT_IN_HAND, 5000, 2500)),
        history=(), decision=SimpleNamespace(game="holdem", limit_type="nl", is_tournament=False, to_call=1500),
        hud=None, diagnostics=(),
    )
    return ReplayRangeRequest(
        context=context, hero_name="Hero", hero_cards=("Ac", "Qc"),
        opponent_range=(WeightedPocket(("Ad", "Jc"), Decimal(2)), WeightedPocket(("As", "Qd")),
                        WeightedPocket(("7d", "7s")), WeightedPocket(("Ac", "Ks"))),
        game="holdem", cash=True, no_limit=True, eligible_pots=1, eligible_pot_cents=3500,
        call_cents=1500, rake_cents=0,
        closing=True, big_blind_cents=100, iterations=4,
    )


class KnownShares:
    """Return independently labelled river outcomes for these three pockets."""

    def poker_eval(self, **kwargs):
        pocket = frozenset(kwargs["pockets"][1])
        share = {frozenset(("Ad", "Jc")): 1000, frozenset(("As", "Qd")): 500,
                 frozenset(("7d", "7s")): 0}[pocket]
        return {"info": [kwargs.get("iterations", 1)], "eval": [{"ev": share}, {"ev": 1000 - share}]}


class FixedShare:
    def __init__(self, share):
        self.share = Decimal(share)

    def evaluate_weighted_range(self, *_args, **_kwargs):
        return EquityResult((PlayerEquity(self.share, 0, 0, 0),), 100, False)

    def evaluate_exact(self, *_args, **_kwargs):
        return EquityResult((PlayerEquity(self.share, 0, 0, 0),), 1, True)


@pytest.mark.parametrize(("share", "ev"), [("0.18", "-6"), ("0.30", "0"), ("0.45", "7.5")])
def test_call_economics(share, ev):
    result = evaluate_replay_range(request(), FixedShare(share))
    assert result.required_equity == Decimal("0.30")
    assert result.call_ev_bb == Decimal(ev)


def test_weighted_river_tie_blockers_and_rescaling():
    req = request()
    engine = EquityEngine(backend=KnownShares())
    result = evaluate_replay_range(req, engine)
    assert result.equity == (Decimal(2) + Decimal("0.5")) / 4
    assert result.blocked_combinations == 1
    assert sorted(result.normalized_weights) == [Decimal("0.25"), Decimal("0.25"), Decimal("0.5")]
    scaled = tuple(replace(p, weight=p.weight * 10) for p in req.opponent_range)
    assert evaluate_replay_range(replace(req, opponent_range=scaled), engine).equity == result.equity
    duplicate = (*req.opponent_range, WeightedPocket(("Jc", "Ad"), Decimal(2)))
    assert len(evaluate_replay_range(replace(req, opponent_range=duplicate), engine).legal) == 3


@pytest.mark.skipif(equity_module.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_native_river_matches_independent_weighted_outcomes():
    # On Ah Kd 7c 4s 2d, Ac Qc beats Ad Jc, ties As Qd, and loses
    # to the set of sevens. Ac Ks is impossible because Hero holds Ac.
    req = request()
    result = evaluate_replay_range(req, EquityEngine())
    assert result.equity == (Decimal(2) + Decimal("0.5")) / Decimal(4)
    assert result.blocked_combinations == 1
    assert result.required_equity == Decimal("0.30")
    assert result.call_ev_bb == Decimal("16.25")


def test_restrictions_and_unknown_economics():
    req = request()
    engine = FixedShare("0.45")
    assert evaluate_replay_range(replace(req, closing=False), engine).call_ev_bb is None
    unknown = evaluate_replay_range(replace(req, rake_cents=None), engine)
    assert unknown.equity == Decimal("0.45") and unknown.required_equity is None
    assert unknown.call_ev_bb is None and unknown.ev_unavailable
    for changed in (replace(req, eligible_pots=2), replace(req, cash=False), replace(req, no_limit=False),
                    replace(req, game="omaha"), replace(req, call_cents=6000),
                    replace(req, context=replace(req.context, phase="terminal"))):
        assert evaluate_replay_range(changed, engine).reason


def test_capped_call_uses_only_eligible_money():
    req = request()
    hero, villain = req.context.seats
    capped = replace(req, context=replace(req.context, pot=5000, seats=(replace(hero, stack=1500), villain)),
                     eligible_pot_cents=3500)
    result = evaluate_replay_range(capped, FixedShare("0.30"))
    assert result.required_equity == Decimal("0.30") and result.call_ev_bb == 0
    assert evaluate_replay_range(replace(capped, eligible_pot_cents=None), FixedShare("0.30")).reason
    uncapped = replace(capped, context=replace(capped.context, seats=(hero, villain)))
    assert "capped all-in" in evaluate_replay_range(uncapped, FixedShare("0.30")).reason


@pytest.mark.parametrize("diagnostic", [DIAG_ACTION_COUNT_MISMATCH, DIAG_ACTION_ORDER_MISMATCH,
                                        DIAG_STEPS_OUT_OF_SYNC, DIAG_CAP_FROM_HAND])
def test_unverified_replay_cannot_produce_ev(diagnostic):
    req = request()
    context = replace(req.context, diagnostics=(diagnostic,))
    assert evaluate_replay_range(replace(req, context=context), FixedShare("0.30")).reason
    decision = HeroDecision(mode="call", call_amount=Decimal(15), pot_before_call=Decimal(35), final_pot=Decimal(50))
    assert replay_range_request(context, "Hero", req.hero_cards, decision,
                                {"category": "holdem", "type": "ring", "limitType": "nl"}, Decimal(1)) is None


def test_adapter_uses_capped_pot_from_decision():
    req = request()
    hero, villain = req.context.seats
    context = replace(req.context, pot=5000, seats=(replace(hero, stack=1500), villain))
    decision = HeroDecision(mode="call", call_amount=Decimal(15), pot_before_call=Decimal(50), final_pot=Decimal(50))
    adapted = replay_range_request(context, "Hero", req.hero_cards, decision,
                                   {"category": "holdem", "type": "ring", "limitType": "nl"}, Decimal(1))
    assert adapted and adapted.eligible_pot_cents == 3500 and adapted.call_cents == 1500


def test_adapter_rejects_a_call_from_a_different_pot():
    req = request()
    decision = HeroDecision(mode="call", call_amount=Decimal(15), pot_before_call=Decimal(36), final_pot=Decimal(51))
    assert replay_range_request(req.context, "Hero", req.hero_cards, decision,
                                {"category": "holdem", "type": "ring", "limitType": "nl"}, Decimal(1)) is None


@pytest.mark.parametrize("mismatch", ["future_board", "missing_board", "next_action_street"])
def test_inconsistent_frame_cannot_produce_equity_or_call_ev(mismatch):
    req = request()
    context = req.context
    if mismatch == "future_board":
        context = replace(context, street="FLOP", next_action=replace(context.next_action, street="FLOP"))
    elif mismatch == "missing_board":
        context = replace(context, board=context.board[:1])
    else:
        context = replace(context, next_action=replace(context.next_action, street="TURN"))
    result = evaluate_replay_range(replace(req, context=context), FixedShare("0.45"))
    assert result.reason and result.equity is None and result.call_ev_bb is None
    decision = HeroDecision(mode="call", call_amount=Decimal(15), pot_before_call=Decimal(35), final_pot=Decimal(50))
    assert replay_range_request(context, "Hero", req.hero_cards, decision,
                                {"category": "holdem", "type": "ring", "limitType": "nl"}, Decimal(1)) is None


def test_earlier_street_with_betting_left_has_no_call_ev():
    req = request()
    flop = replace(req.context, street="FLOP", next_action=replace(req.context.next_action, street="FLOP", street_index=1), board=(("FLOP", ("Ah", "Kd", "7c")),))
    result = evaluate_replay_range(replace(req, context=flop), FixedShare("0.45"))
    assert result.equity == Decimal("0.45") and result.call_ev_bb is None


@pytest.mark.parametrize("weight", [Decimal(-1), Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"),
                                    "bad", None, [], {}, "-0.1"])
def test_invalid_weights_are_reported(weight):
    req = replace(request(), opponent_range=(WeightedPocket(("Ad", "Jc"), weight),))
    result = evaluate_replay_range(req, FixedShare("0.5"))
    assert result.reason == "Range weights must be finite and nonnegative"
    assert result.equity is None and result.call_ev_bb is None


def test_zero_weights_are_excluded_and_duplicates_do_not_change_mass():
    req = request()
    extra = (WeightedPocket(("Kh", "Ks"), Decimal(0)), WeightedPocket(("Jc", "Ad"), Decimal(0)))
    engine = EquityEngine(backend=KnownShares())
    baseline = evaluate_replay_range(req, engine)
    result = evaluate_replay_range(replace(req, opponent_range=(*req.opponent_range, *extra)), engine)
    assert result.equity == baseline.equity
    assert result.normalized_weights == baseline.normalized_weights
    assert result.zero_weight == (WeightedPocket(("Kh", "Ks"), Decimal(0)),)
    assert result.samples == baseline.samples
    empty = replace(req, opponent_range=extra)
    assert "positive total weight" in evaluate_replay_range(empty, engine).reason


def test_zero_weight_does_not_hide_invalid_cards():
    req = request()
    changed = (*req.opponent_range, WeightedPocket(("Kh", "Kh"), Decimal(0)))
    assert evaluate_replay_range(replace(req, opponent_range=changed), FixedShare("0.5")).reason


class QueuedService:
    def __init__(self):
        self.jobs = []
        self.closed = False

    def submit(self, job):
        self.jobs.append(job)
        return EquitySubmission.QUEUED

    def close(self, **_kwargs):
        self.closed = True


def test_rapid_edits_seeks_and_close_discard_old_results():
    service = QueuedService()
    analysis = AsyncReplayRange(service)
    received = []
    def notify(generation, result):
        received.append((generation, result))
    analysis.submit(request(), notify)
    analysis.submit(request(), notify)
    old, new = service.jobs
    assert old.evaluate(FixedShare("0.2")) is None
    result = new.evaluate(FixedShare("0.4"))
    new.notify(result)
    assert len(received) == 1 and analysis.is_current(received[0][0])
    analysis.invalidate()
    assert not analysis.is_current(received[0][0])
    new.notify(result)
    assert len(received) == 1
    analysis.close()
    assert service.closed


@pytest.mark.parametrize("street", ["RIVER", "FLOP"])
@pytest.mark.parametrize("stop", ["invalidate", "close"])
@pytest.mark.parametrize("single_pocket", [False, True])
def test_in_flight_analysis_stops_between_holdings(street, stop, single_pocket):
    service = QueuedService()
    analysis = AsyncReplayRange(service)
    req = request()
    if street == "FLOP":
        req = replace(req, context=replace(req.context, street="FLOP", next_action=replace(req.context.next_action, street="FLOP", street_index=1), board=(("FLOP", ("Ah", "Kd", "7c")),)))
    if single_pocket:
        req = replace(req, opponent_range=req.opponent_range[:1])
    received = []
    analysis.submit(req, lambda *args: received.append(args))

    class CancellingEngine(FixedShare):
        calls = 0

        def cancel(self):
            self.calls += 1
            getattr(analysis, stop)()

        def evaluate_exact(self, *args, **kwargs):
            self.cancel()
            return super().evaluate_exact(*args, **kwargs)

        def evaluate_weighted_range(self, *args, **kwargs):
            self.cancel()
            return super().evaluate_weighted_range(*args, **kwargs)

    engine = CancellingEngine("0.5")
    job = service.jobs[0]
    result = job.evaluate(engine)
    assert result is None and engine.calls == 1
    job.notify(result)
    assert not received
    if stop == "invalidate":
        analysis.submit(req, lambda *args: received.append(args))
        current = service.jobs[-1]
        result = current.evaluate(FixedShare("0.5"))
        current.notify(result)
        assert len(received) == 1
        analysis.close()


def test_real_pre_action_context_is_accepted(legacy_config):
    from tests.test_replay_context import ALLIN_PREFLOP, _parse, contexts_of

    hands = _parse(legacy_config, ALLIN_PREFLOP)
    for hand in hands:
        contexts = contexts_of(hand)
        for index in range(len(contexts.steps)):
            context = contexts.at(index)
            decision = context.decision
            if context.phase != PHASE_PRE_ACTION or decision is None:
                continue
            if (decision.to_call <= 0 or decision.game != "holdem" or decision.limit_type != "nl"
                    or decision.is_tournament):
                continue
            hero = context.seat(context.actor)
            active = [seat for seat in context.seats if seat.status in {"actor", "in_hand", "all_in"}]
            if hero is None or len(active) != 2 or not hand.hero or context.actor != hand.hero:
                continue
            cards = tuple(hand.join_holecards(context.actor, asList=True))
            if len(cards) != 2:
                continue
            req = ReplayRangeRequest(
                context, context.actor, cards, (WeightedPocket(("2c", "3d")),),
                "holdem", True, True, 1, context.pot, min(decision.to_call, hero.stack), None, False, 10,
            )
            result = evaluate_replay_range(req, FixedShare("0.5"))
            if result.reason and "No legal range" in result.reason:
                continue
            assert result.reason is None
            return
    pytest.fail("No suitable heads-up cash decision in the fixture")


def test_river_uses_all_weights_even_with_one_requested_sample():
    req = replace(request(), iterations=1)
    result = evaluate_replay_range(req, EquityEngine(backend=KnownShares()))
    assert result.equity == (Decimal(2) + Decimal("0.5")) / 4
    assert result.exhaustive is True
    assert result.samples == 3
    assert result.call_ev_bb == (result.equity * 5000 - 1500) / 100


class StratifiedShares:
    def __init__(self):
        self.calls = []

    def evaluate_weighted_range(self, _game, _hero, ranges, _board, **kwargs):
        (pocket,) = ranges[0]
        cards = frozenset(pocket.cards)
        self.calls.append((cards, kwargs["iterations"]))
        share = {frozenset(("Ad", "Jc")): Decimal(1), frozenset(("As", "Qd")): Decimal("0.5"),
                 frozenset(("7d", "7s")): Decimal(0)}[cards]
        return EquityResult((PlayerEquity(share, 0, 0, 0),), kwargs["iterations"], False)


def test_flop_preserves_weights_when_integer_sample_allocation_is_uneven():
    req = request()
    flop = replace(req.context, street="FLOP", next_action=replace(req.context.next_action, street="FLOP", street_index=1), board=(("FLOP", ("Ah", "Kd", "7c")),))
    engine = StratifiedShares()
    result = evaluate_replay_range(replace(req, context=flop, iterations=3), engine)
    assert result.equity == (Decimal(2) + Decimal("0.5")) / 4
    assert result.samples == 3 and result.exhaustive is False
    assert [count for _, count in engine.calls] == [1, 1, 1]
    assert result.call_ev_bb is None
    scaled = tuple(replace(p, weight=p.weight * 10) for p in req.opponent_range)
    assert evaluate_replay_range(replace(req, context=flop, opponent_range=scaled, iterations=3),
                                 StratifiedShares()).equity == result.equity


def test_small_flop_budget_samples_holdings_reproducibly():
    req = request()
    flop = replace(req.context, street="FLOP", next_action=replace(req.context.next_action, street="FLOP", street_index=1), board=(("FLOP", ("Ah", "Kd", "7c")),))
    first, second = StratifiedShares(), StratifiedShares()
    a = evaluate_replay_range(replace(req, context=flop, iterations=2, seed=9), first)
    b = evaluate_replay_range(replace(req, context=flop, iterations=2, seed=9), second)
    assert a == b and first.calls == second.calls
    assert a.samples == 2 and a.exhaustive is False
    assert sum(count for _, count in first.calls) == 2


def test_large_skewed_range_bounds_backend_calls():
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs" if rank + suit not in {"Ac", "Qc", "Ah", "Kd", "7c"}]
    pockets = tuple(WeightedPocket(cards, Decimal(1_000_000 if index == 0 else 1))
                    for index, cards in enumerate(combinations(deck, 2)))
    req = request()
    flop = replace(req.context, street="FLOP", next_action=replace(req.context.next_action, street="FLOP", street_index=1), board=(("FLOP", ("Ah", "Kd", "7c")),))

    class CountingEngine:
        def __init__(self):
            self.calls = 0

        def evaluate_weighted_range(self, _game, _hero, _ranges, _board, **kwargs):
            self.calls += 1
            return EquityResult((PlayerEquity(Decimal(1), 0, 0, 0),), kwargs["iterations"], False)

    engine = CountingEngine()
    result = evaluate_replay_range(replace(req, context=flop, opponent_range=pockets, iterations=20_000), engine)
    assert 0 < engine.calls <= MAX_REPLAY_HOLDING_EVALUATIONS
    assert result.samples == 20_000 and result.exhaustive is False


@pytest.mark.skipif(equity_module.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize(
    ("board", "hero", "pockets", "expected"),
    [
        (
            (("FLOP", ("9h", "8d", "7c")), ("TURN", ("6s",)), ("RIVER", ("5d",))),
            ("Th", "2c"),
            (("Ac", "Kc"), ("Tc", "3d"), ("Td", "Jc"), ("Th", "Kd")),
            "0.4",
        ),
        (
            (("FLOP", ("Ah", "Kh", "Qh")), ("TURN", ("Jh",)), ("RIVER", ("Th",))),
            ("2c", "3c"),
            (("4d", "5d"), ("6s", "7s"), ("8c", "9c"), ("Ah", "8d")),
            "0.5",
        ),
    ],
)
def test_native_river_weighted_straight_and_board_ties(board, hero, pockets, expected):
    # First board gives Hero a ten-high straight. The first pocket loses,
    # the second ties and the third makes a jack-high straight. On the second
    # board everyone plays the royal flush. The fourth pocket is blocked.
    req = request()
    weights = (Decimal(3), Decimal(2), Decimal(5), Decimal(9))
    entries = tuple(WeightedPocket(cards, weight) for cards, weight in zip(pockets, weights, strict=True))
    req = replace(req, context=replace(req.context, board=board), hero_cards=hero, opponent_range=entries)
    result = evaluate_replay_range(req, EquityEngine())
    assert result.reason is None
    assert result.exhaustive
    assert result.equity == Decimal(expected)
    assert result.blocked_combinations == 1
    assert sorted(result.normalized_weights) == [Decimal("0.2"), Decimal("0.3"), Decimal("0.5")]
    scaled = tuple(replace(entry, weight=entry.weight * 7) for entry in entries)
    assert evaluate_replay_range(replace(req, opponent_range=scaled), EquityEngine()).equity == result.equity
