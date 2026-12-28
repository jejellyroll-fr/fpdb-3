"""Post-session weighted equity for a verified heads-up replay decision."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, DecimalException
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
from fpdb_3_legacy.replay_context import (
    KIND_DECISION,
    PHASE_PRE_ACTION,
    SEAT_ACTOR,
    SEAT_ALL_IN,
    SEAT_IN_HAND,
    ReplayContext,
)


@dataclass(frozen=True)
class ReplayRangeRequest:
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


@dataclass(frozen=True)
class ReplayRangeResult:
    """Amounts are cents unless explicitly expressed in big blinds."""

    reason: str | None = None
    legal: tuple[WeightedPocket, ...] = ()
    normalized_weights: tuple[Decimal, ...] = ()
    blocked_combinations: int = 0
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


def _board(context: ReplayContext) -> tuple[str, ...]:
    streets = dict(context.board)
    if len(streets) != len(context.board) or set(streets) - {"FLOP", "TURN", "RIVER"}:
        raise ValueError("Only one community board is supported")
    if (len(streets.get("FLOP", ())) not in (0, 3) or len(streets.get("TURN", ())) not in (0, 1)
            or len(streets.get("RIVER", ())) not in (0, 1)
            or (streets.get("TURN") and not streets.get("FLOP"))
            or (streets.get("RIVER") and not streets.get("TURN"))):
        raise ValueError("The visible board is incomplete")
    board = tuple(card for street in ("FLOP", "TURN", "RIVER") for card in streets.get(street, ()))
    if len(board) not in (0, 3, 4, 5):
        raise ValueError("The visible board is incomplete")
    return board


def _validate_context(request: ReplayRangeRequest) -> None:
    context = request.context
    if request.game != "holdem" or not request.cash or not request.no_limit:
        raise ValueError("Only heads-up No Limit Hold’em cash is supported")
    if (context.phase != PHASE_PRE_ACTION or context.actor != request.hero_name
            or context.next_action is None or context.next_action.kind != KIND_DECISION):
        raise ValueError("Select a pre-action frame for Hero")
    decision = context.decision
    if decision is None or decision.game != "holdem" or decision.limit_type != "nl" or decision.is_tournament:
        raise ValueError("The cash No Limit Hold’em decision could not be verified")
    active = [seat for seat in context.seats if seat.status in {SEAT_ACTOR, SEAT_IN_HAND, SEAT_ALL_IN}]
    if len(active) != 2 or request.eligible_pots != 1:
        raise ValueError("One eligible pot and one opponent are required")
    hero = context.seat(request.hero_name)
    if (hero is None or hero.status != SEAT_ACTOR or request.call_cents is None
            or not 0 < request.call_cents <= hero.stack or request.call_cents != min(decision.to_call, hero.stack)):
        raise ValueError("The effective call price is unknown or exceeds Hero’s stack")
    if (request.eligible_pot_cents is None or not 0 <= request.eligible_pot_cents <= context.pot
            or request.big_blind_cents <= 0):
        raise ValueError("The pot or big blind is unknown")
    if request.rake_cents is not None and not 0 <= request.rake_cents < request.eligible_pot_cents + request.call_cents:
        raise ValueError("The rake is invalid for this pot")


def _describe_range(
    entries: Sequence[WeightedPocket], hero: tuple[str, ...], board: tuple[str, ...], dead: tuple[str, ...]
) -> tuple[tuple[WeightedPocket, ...], tuple[Decimal, ...], int]:
    known = frozenset((*hero, *board, *dead))
    _validate_cards([list(hero)], list(board), list(dead))
    if len(hero) != 2 or "__" in known:
        raise ValueError("Hero and public cards must be fully known")
    legal = _prepare_range("holdem", entries, known)
    unique = {tuple(sorted(_normalize_cards(entry.cards))) for entry in entries}
    total = sum((entry.weight for entry in legal), Decimal(0))
    return legal, tuple(entry.weight / total for entry in legal), len(unique) - len(legal)


def evaluate_replay_range(request: ReplayRangeRequest, engine: EquityEngine) -> ReplayRangeResult:
    """Evaluate the explicit range without reading the actual opponent pocket or future streets."""
    try:
        _validate_context(request)
        if not request.model or request.model_version < 1 or request.iterations < 1:
            raise ValueError("A model revision and positive sample count are required")
        hero = _normalize_cards(request.hero_cards)
        board = _normalize_cards(_board(request.context))
        dead = _normalize_cards(request.public_dead)
        legal, weights, blocked = _describe_range(request.opponent_range, hero, board, dead)
    except (ValueError, DecimalException) as exc:
        return ReplayRangeResult(reason=str(exc), model=request.model, model_version=request.model_version)
    try:
        estimate = engine.evaluate_weighted_range(
            "holdem", hero, (legal,), board, dead=dead, iterations=request.iterations,
            seed=request.seed, range_model=request.model, range_version=request.model_version,
        )
    except (ValueError, DecimalException, EquityUnavailableError) as exc:
        return ReplayRangeResult(reason=str(exc), legal=legal, normalized_weights=weights,
                                 blocked_combinations=blocked, model=request.model, model_version=request.model_version)
    equity = estimate.players[0].equity
    pot, call, rake = request.eligible_pot_cents, request.call_cents, request.rake_cents
    assert pot is not None and call is not None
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
    limitation = None if ev is not None else ("Rake is unknown" if rake is None else "Betting remains open")
    return ReplayRangeResult(
        legal=legal, normalized_weights=weights, blocked_combinations=blocked, equity=equity,
        samples=estimate.samples, exhaustive=estimate.exhaustive, model=request.model,
        model_version=request.model_version, pot_cents=pot, call_cents=call,
        required_equity=required, call_ev_bb=ev, ev_unavailable=limitation,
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
            return evaluate_replay_range(request, engine) if self.is_current(generation) else None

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
