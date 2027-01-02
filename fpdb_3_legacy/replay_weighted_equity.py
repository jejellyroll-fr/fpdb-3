"""Post-session weighted equity for a verified heads-up replay decision."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from random import Random
from threading import Lock

from fpdb_3_legacy.equity import (
    DEFAULT_EQUITY_ITERATIONS,
    EquityEngine,
    EquityUnavailableError,
    WeightedPocket,
    _normalize_cards,
    _prepare_range,
    _validate_cards,
)
from fpdb_3_legacy.equity_async import AsyncEquityService, EquityAnalysisJob, EquitySubmission
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.replay_context import (
    DIAG_ACTION_COUNT_MISMATCH,
    DIAG_ACTION_ORDER_MISMATCH,
    DIAG_CAP_FROM_HAND,
    DIAG_MULTI_BOARD,
    DIAG_STEPS_OUT_OF_SYNC,
    KIND_DECISION,
    PHASE_PRE_ACTION,
    SEAT_ACTOR,
    SEAT_ALL_IN,
    SEAT_IN_HAND,
    ReplayContext,
)
from fpdb_3_legacy.replayer_decision import HeroDecision


@dataclass(frozen=True)
class ReplayRangeRequest:  # pylint: disable=too-many-instance-attributes  # immutable analysis inputs
    """Only frame-visible cards and explicitly supplied assumptions enter the calculation."""

    context: ReplayContext
    hero_name: str
    hero_cards: tuple[str, ...]
    opponent_range: tuple[WeightedPocket, ...]
    game: str
    cash: bool
    no_limit: bool
    eligible_pots: int | None
    eligible_pot_cents: int | None
    call_cents: int | None
    rake_cents: int | None
    closing: bool
    big_blind_cents: int
    public_dead: tuple[str, ...] = ()
    model: str = "explicit"
    model_version: int = 1
    iterations: int = DEFAULT_EQUITY_ITERATIONS
    seed: int = 0
    opponent_ranges: tuple[tuple[str, tuple[WeightedPocket, ...]], ...] = ()


@dataclass(frozen=True)
class ReplayRangeResult:  # pylint: disable=too-many-instance-attributes  # immutable analysis output
    """Amounts are cents unless explicitly expressed in big blinds."""

    reason: str | None = None
    legal: tuple[WeightedPocket, ...] = ()
    normalized_weights: tuple[Decimal, ...] = ()
    blocked_combinations: int = 0
    blocked: tuple[WeightedPocket, ...] = ()
    zero_weight: tuple[WeightedPocket, ...] = ()
    equity: Decimal | None = None
    samples: int = 0
    exhaustive: bool | None = None
    model: str = "explicit"
    model_version: int = 1
    pot_cents: int | None = None
    call_cents: int | None = None
    required_equity: Decimal | None = None
    call_ev_bb: Decimal | None = None
    ev_unavailable: str | None = None
    joint_seats: tuple[str, ...] = ()
    joint_holdings: tuple[tuple[tuple[tuple[str, ...], ...], Decimal], ...] = ()
    joint_conflicts: int = 0
    joint_blocked: tuple[int, ...] = ()


def _cents(amount: Decimal) -> int:
    value = amount * 100
    if not value.is_finite() or value != value.to_integral_value():
        raise ValueError(N_("The amount cannot be expressed in cents"))
    return int(value)


def replay_range_request(
    context: ReplayContext | None, hero_name: str, hero_cards: Sequence[str], decision: HeroDecision | None,
    gametype: dict, big_blind: Decimal,
) -> ReplayRangeRequest | None:
    """Adapt the displayed frame and its capped call figures without reading future actions."""
    if context is None or decision is None or decision.mode != "call":
        return None
    try:
        _board(context)
        cards = _normalize_cards(hero_cards)
        if len(cards) != _game_size(gametype.get("category", "")) or "__" in cards:
            return None
        _validate_cards([list(cards)], list(_board(context)), [])
        call = _cents(decision.call_amount)
        pot = _cents(decision.final_pot) - call
        if _cents(decision.pot_before_call) != context.pot:
            return None
        active = _live_seats(context)
        multiway = len(active) > 2
        request = ReplayRangeRequest(
            context=context, hero_name=hero_name, hero_cards=cards, opponent_range=(),
            game=gametype.get("category", ""), cash=gametype.get("type") == "ring",
            no_limit=gametype.get("limitType") == "nl", eligible_pots=None if multiway else 1,
            eligible_pot_cents=None if multiway else pot,
            call_cents=call, rake_cents=None, closing=not multiway, big_blind_cents=_cents(big_blind),
        )
        _validate_context(request)
        return request
    except (ValueError, DecimalException):
        return None


def _board(context: ReplayContext) -> tuple[str, ...]:
    if DIAG_MULTI_BOARD in context.diagnostics:
        raise ValueError(N_("Only one community board is supported"))
    streets = dict(context.board)
    if len(streets) != len(context.board) or set(streets) - {"FLOP", "TURN", "RIVER"}:
        raise ValueError(N_("Only one community board is supported"))
    lengths_valid = (
        len(streets.get("FLOP", ())) in (0, 3)
        and len(streets.get("TURN", ())) in (0, 1)
        and len(streets.get("RIVER", ())) in (0, 1)
    )
    streets_in_order = (
        (not streets.get("TURN") or bool(streets.get("FLOP")))
        and (not streets.get("RIVER") or bool(streets.get("TURN")))
    )
    if not lengths_valid or not streets_in_order:
        raise ValueError(N_("The visible board is incomplete"))
    board = tuple(card for street in ("FLOP", "TURN", "RIVER") for card in streets.get(street, ()))
    if len(board) not in (0, 3, 4, 5):
        raise ValueError(N_("The visible board is incomplete"))
    return board


def _validate_frame(context: ReplayContext, hero_name: str) -> None:
    if (context.phase != PHASE_PRE_ACTION or context.actor != hero_name
            or context.next_action is None or context.next_action.kind != KIND_DECISION
            or context.next_action.street != context.street):
        raise ValueError(N_("Select a pre-action frame for Hero"))
    expected_cards = {"PREFLOP": 0, "FLOP": 3, "TURN": 4, "RIVER": 5}.get(context.street)
    if expected_cards is None or len(_board(context)) != expected_cards:
        raise ValueError(N_("The visible board does not match the decision street"))
    if set(context.diagnostics) & {DIAG_ACTION_COUNT_MISMATCH, DIAG_ACTION_ORDER_MISMATCH,
                                  DIAG_STEPS_OUT_OF_SYNC, DIAG_CAP_FROM_HAND}:
        raise ValueError(N_("The replay action sequence or betting cap could not be verified"))


def _game_size(game: str) -> int:
    return {"holdem": 2, "omahahi": 4, "omahahilo": 4, "5_omahahi": 5, "5_omaha8": 5,
            "6_omahahi": 6, "6_omaha8": 6}.get(game, 0)


def _engine_game(game: str) -> str:
    return {"omahahi": "omaha", "omahahilo": "omaha8", "5_omahahi": "omaha5", "5_omaha8": "omaha5_8",
            "6_omahahi": "omaha6", "6_omaha8": "omaha6_8"}.get(game, game)


def _live_seats(context: ReplayContext):
    return [seat for seat in context.seats if seat.status in {SEAT_ACTOR, SEAT_IN_HAND, SEAT_ALL_IN}]


def _validate_context(request: ReplayRangeRequest) -> None:
    context = request.context
    limit = {"holdem": "nl", "omahahi": "pl", "omahahilo": "pl", "5_omahahi": "pl", "5_omaha8": "pl",
             "6_omahahi": "pl", "6_omaha8": "pl"}.get(request.game)
    if limit is None or not request.cash or request.no_limit != (limit == "nl"):
        raise ValueError(N_("Only No Limit Hold’em or Pot Limit Omaha cash is supported"))
    _validate_frame(context, request.hero_name)
    decision = context.decision
    if decision is None or decision.game != request.game or decision.limit_type != limit or decision.is_tournament:
        raise ValueError(N_("The cash game decision could not be verified"))
    active = _live_seats(context)
    if len(active) < 2 or (len(active) == 2 and request.eligible_pots != 1):
        raise ValueError(N_("One eligible pot and one opponent are required"))
    hero = context.seat(request.hero_name)
    if hero is None or hero.status != SEAT_ACTOR:
        raise ValueError(N_("The effective call price is unknown or exceeds Hero’s stack"))
    if (request.call_cents is None or not 0 < request.call_cents <= hero.stack
            or request.call_cents != min(decision.to_call, hero.stack)):
        raise ValueError(N_("The effective call price is unknown or exceeds Hero’s stack"))
    _validate_pot(request, active, hero)


def _validate_pot(request, active, hero):
    context = request.context
    if len(active) > 2:
        if request.eligible_pots is not None or request.eligible_pot_cents is not None:
            raise ValueError(N_("Multiway pot economics are unverified"))
        if any(seat.status == SEAT_ALL_IN and seat.committed < hero.committed + request.call_cents for seat in active):
            raise ValueError(N_("An all-in seat is not eligible for the full call"))
        return
    if (request.eligible_pot_cents is None or not 0 <= request.eligible_pot_cents <= context.pot
            or request.big_blind_cents <= 0):
        raise ValueError(N_("The pot or big blind is unknown"))
    if request.eligible_pot_cents < context.pot and request.call_cents < hero.stack:
        raise ValueError(N_("A reduced eligible pot requires a capped all-in call"))
    if request.rake_cents is not None and not 0 <= request.rake_cents < request.eligible_pot_cents + request.call_cents:
        raise ValueError(N_("The rake is invalid for this pot"))


def _describe_range(
    entries: Sequence[WeightedPocket], hero: tuple[str, ...], board: tuple[str, ...], dead: tuple[str, ...],
    game: str = "holdem",
) -> tuple[tuple[WeightedPocket, ...], tuple[Decimal, ...], tuple[WeightedPocket, ...], tuple[WeightedPocket, ...]]:
    known = frozenset((*hero, *board, *dead))
    _validate_cards([list(hero)], list(board), list(dead))
    if len(hero) != _game_size(game) or "__" in known:
        raise ValueError(N_("Hero and public cards must be fully known"))
    # The shared engine requires positive weights. Validate zero-weight
    # pockets through the same card checks, then exclude them from evaluation.
    positive = []
    zero = []
    for entry in entries:
        try:
            weight = Decimal(entry.weight)
        except (TypeError, ValueError, DecimalException) as exc:
            raise ValueError(N_("Range weights must be finite and nonnegative")) from exc
        if not weight.is_finite() or weight < 0:
            raise ValueError(N_("Range weights must be finite and nonnegative"))
        if weight.is_zero():
            zero.append(WeightedPocket(entry.cards, Decimal(1)))
        else:
            positive.append(entry)
    zeros = _prepare_range(_engine_game(game), zero, frozenset()) if zero else ()
    entries = _prepare_range(_engine_game(game), positive, frozenset()) if positive else ()
    positive_cards = {entry.cards for entry in entries}
    zeros = tuple(WeightedPocket(entry.cards, Decimal(0)) for entry in zeros if entry.cards not in positive_cards)
    if not entries:
        raise ValueError(N_("The range must have positive total weight"))
    legal = tuple(entry for entry in entries if known.isdisjoint(entry.cards))
    blocked = tuple(entry for entry in entries if not known.isdisjoint(entry.cards))
    total = sum((entry.weight for entry in legal), Decimal(0))
    return legal, tuple(entry.weight / total for entry in legal), blocked, zeros


class _ReplayCancelled(Exception):
    """The replay frame or its assumptions changed during evaluation."""


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise _ReplayCancelled


def _river_equity(
    engine: EquityEngine, hero: tuple[str, ...], board: tuple[str, ...],
    dead: tuple[str, ...], legal: tuple[WeightedPocket, ...], weights: tuple[Decimal, ...],
    cancelled: Callable[[], bool] | None, game: str = "holdem",
) -> tuple[Decimal, int]:
    """Evaluate every legal river holding using its exact relative weight.

    Allocating an integer simulation budget to holdings can omit small weights
    or distort their proportions even though the board is already complete.
    """
    equity = Decimal(0)
    samples = 0
    for pocket, weight in zip(legal, weights, strict=True):
        _check_cancelled(cancelled)
        result = engine.evaluate_exact(_engine_game(game), (hero, pocket.cards), board, dead=dead)
        equity += result.players[0].equity * weight
        samples += result.samples
    return equity, samples


MAX_REPLAY_HOLDING_EVALUATIONS = 32


def _sampled_equity(
    engine: EquityEngine, request: ReplayRangeRequest, hero: tuple[str, ...], board: tuple[str, ...],
    dead: tuple[str, ...], legal: tuple[WeightedPocket, ...], weights: tuple[Decimal, ...],
    cancelled: Callable[[], bool] | None,
) -> tuple[Decimal, int, bool]:
    """Stratify board samples by holding and retain the original range weights.

    Small ranges retain their exact weights. For larger ranges or smaller
    budgets, sample one holding per equal-weight stratum. This bounds the
    number of backend calls even when the range contains many tiny weights.
    """
    budget = request.iterations
    if budget < len(legal) or len(legal) > MAX_REPLAY_HOLDING_EVALUATIONS:
        # Reproducible simulation, with no security-sensitive use.
        rng = Random(request.seed)  # nosec B311
        cumulative = []
        total = Decimal(0)
        for weight in weights:
            total += weight
            cumulative.append(total)
        strata = min(budget, MAX_REPLAY_HOLDING_EVALUATIONS)
        base, remainder = divmod(budget, strata)
        counts: Counter[int] = Counter()
        visits: Counter[int] = Counter()
        for stratum in range(strata):
            point = total * (Decimal(stratum) + Decimal(str(rng.random()))) / strata
            index = min(bisect_right(cumulative, point), len(legal) - 1)
            visits[index] += 1
            counts[index] += base + (stratum < remainder)
        proportions = {index: Decimal(count) / strata for index, count in visits.items()}
    else:
        remaining = budget - len(legal)
        quotas = [weight * remaining for weight in weights]
        counts = Counter({index: 1 + int(quota) for index, quota in enumerate(quotas)})
        remainder = budget - sum(counts.values())
        order = sorted(range(len(legal)), key=lambda index: (quotas[index] % 1, -index), reverse=True)
        for index in order[:remainder]:
            counts[index] += 1
        proportions = dict(enumerate(weights))
    exact_weights = budget >= len(legal) and len(legal) <= MAX_REPLAY_HOLDING_EVALUATIONS
    equity, samples, exhaustive = Decimal(0), 0, exact_weights
    for index in sorted(counts):
        _check_cancelled(cancelled)
        estimate = engine.evaluate_weighted_range(
            _engine_game(request.game), hero, ((legal[index],),), board, dead=dead, iterations=counts[index],
            seed=request.seed + index, range_model=request.model, range_version=request.model_version,
        )
        equity += estimate.players[0].equity * proportions[index]
        samples += estimate.samples
        exhaustive = exhaustive and estimate.exhaustive
    return equity, samples, exhaustive


def evaluate_replay_range(
    request: ReplayRangeRequest, engine: EquityEngine, *, cancelled: Callable[[], bool] | None = None,
) -> ReplayRangeResult:
    """Evaluate the explicit range without reading the actual opponent pocket or future streets."""
    _check_cancelled(cancelled)
    try:
        _validate_context(request)
        if not request.model or request.model_version < 1 or request.iterations < 1:
            raise ValueError(N_("A model revision and positive sample count are required"))
        hero = _normalize_cards(request.hero_cards)
        board = _normalize_cards(_board(request.context))
        dead = _normalize_cards(request.public_dead)
        if len(_live_seats(request.context)) > 2:
            return _evaluate_joint_request(request, engine, hero, board, dead, cancelled)
        legal, weights, blocked, zeros = _describe_range(request.opponent_range, hero, board, dead, request.game)
    except (ValueError, DecimalException, EquityUnavailableError) as exc:
        return ReplayRangeResult(reason=str(exc), model=request.model, model_version=request.model_version)
    if not legal:
        return ReplayRangeResult(reason=N_("No legal range pocket remains after removing known cards"),
                                 blocked=blocked, blocked_combinations=len(blocked), zero_weight=zeros,
                                 model=request.model, model_version=request.model_version)
    try:
        if len(board) == 5:
            equity, samples = _river_equity(engine, hero, board, dead, legal, weights, cancelled, request.game)
            exhaustive = True
        else:
            equity, samples, exhaustive = _sampled_equity(engine, request, hero, board, dead, legal, weights, cancelled)

    except (ValueError, DecimalException, EquityUnavailableError) as exc:
        return ReplayRangeResult(reason=str(exc), legal=legal, normalized_weights=weights,
                                 blocked=blocked, blocked_combinations=len(blocked), zero_weight=zeros,
                                 model=request.model, model_version=request.model_version)
    _check_cancelled(cancelled)
    pot, call, rake = request.eligible_pot_cents, request.call_cents, request.rake_cents
    if pot is None or call is None:
        return ReplayRangeResult(reason=N_("The pot or big blind is unknown"))
    net = pot + call - rake if rake is not None else None
    required = Decimal(call) / Decimal(net) if net is not None else None
    hero_seat = request.context.seat(request.hero_name)
    all_in = (hero_seat is not None and hero_seat.stack == call) or any(
        seat.name != request.hero_name and seat.status == SEAT_ALL_IN for seat in request.context.seats
    )
    closing = request.closing and (request.context.street == "RIVER" or all_in)
    ev = (equity * Decimal(net) - Decimal(call)) / Decimal(request.big_blind_cents) if (
        closing and net is not None
    ) else None
    limitation = None if ev is not None else (N_("Rake is unknown") if rake is None else N_("Betting remains open"))
    return ReplayRangeResult(
        legal=legal, normalized_weights=weights, blocked=blocked, blocked_combinations=len(blocked), zero_weight=zeros,
        equity=equity,
        samples=samples, exhaustive=exhaustive, model=request.model,
        model_version=request.model_version, pot_cents=pot, call_cents=call,
        required_equity=required, call_ev_bb=ev, ev_unavailable=limitation,
    )


def _evaluate_joint_request(request, engine, hero, board, dead, cancelled) -> ReplayRangeResult:
    # Import locally because the joint evaluator shares this module's validators.
    from fpdb_3_legacy.replay_joint_equity import SeatRange, evaluate_joint_ranges  # noqa: PLC0415

    expected = tuple(seat.name for seat in _live_seats(request.context) if seat.name != request.hero_name)
    if tuple(name for name, _ in request.opponent_ranges) != expected:
        raise ValueError(N_("Enter a range for every live opponent"))
    result = evaluate_joint_ranges(
        request.game, hero, tuple(SeatRange(name, pockets) for name, pockets in request.opponent_ranges),
        board, engine, dead=dead, iterations=request.iterations, seed=request.seed, cancelled=cancelled,
    )
    return ReplayRangeResult(
        equity=result.equity, samples=result.samples, exhaustive=result.exhaustive,
        model=request.model, model_version=request.model_version, ev_unavailable=N_("Multiway pot economics are unverified"),
        joint_seats=result.seats, joint_holdings=tuple((h.pockets, h.weight) for h in result.holdings),
        joint_conflicts=result.conflicting_assignments, joint_blocked=result.blocked_by_known,
    )


class AsyncReplayRange:
    """Run read-only analyses and invalidate results on edits, seeks and close.

    The callback runs on the equity worker. A UI must dispatch it to its main
    thread and check `is_current` again when the queued callback is delivered.
    """

    def __init__(self, service: AsyncEquityService | None = None):
        self._service = service or AsyncEquityService()
        self._lock = Lock()
        self._generation = 0
        self._closed = False

    def invalidate(self) -> int:
        with self._lock:
            self._generation += 1
            return self._generation

    def is_current(self, generation: int) -> bool:
        with self._lock:
            return not self._closed and generation == self._generation

    def submit(self, request: ReplayRangeRequest, notify: Callable[[int, ReplayRangeResult], None]) -> EquitySubmission:
        generation = self.invalidate()

        def evaluate(engine: EquityEngine) -> ReplayRangeResult | None:
            try:
                return evaluate_replay_range(request, engine, cancelled=lambda: not self.is_current(generation))
            except _ReplayCancelled:
                return None

        def deliver(result: ReplayRangeResult | None) -> None:
            if result is not None and self.is_current(generation):
                notify(generation, result)

        job = EquityAnalysisJob(
            key=(id(self), generation), evaluate=evaluate, persist=lambda _result: None, notify=deliver
        )
        return self._service.submit(job)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._generation += 1
        self._service.close(wait=False)
