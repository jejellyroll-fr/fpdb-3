"""Independent, exact-money preflop betting-rights reconstruction.

This is an audit oracle, not the FPDB parser or a PT4 metric evaluator. Inputs
are normalized actions in logical decision order, with raises expressed as
total live street contributions. Unknown rules and inconsistent actions fail
closed. See docs/pt4-betting-oracle.md for the evidence boundary.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from typing import NamedTuple, TypeAlias

Money: TypeAlias = Decimal | int | str
PROFILE = "NLHE_CASH_CUMULATIVE"
POT_LIMIT_PROFILE = "PLO_CASH_POT_LIMIT_CUMULATIVE"
ZERO = Decimal(0)


def _money(value: Money) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise ValueError("money must be an exact decimal, integer, or decimal string")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid money") from exc
    if not result.is_finite() or result < 0:
        raise ValueError("money must be finite and nonnegative")
    if result == ZERO:
        return ZERO
    # Bound input precision so additions and differences remain exact even
    # when the caller uses a smaller ambient Decimal context.
    if result.adjusted() > 17 or int(result.as_tuple().exponent) < -12:
        raise ValueError("money exceeds supported precision")
    return result


@dataclass(frozen=True)
class Action:
    """Forced amounts are additions, raises are total live street contributions."""

    player: str
    kind: str
    amount: Money | None = None


class Decision(NamedTuple):
    """State immediately before a voluntary action."""

    index: int
    player: str
    contribution: Decimal
    remaining: Decimal
    current_bet: Decimal
    call_price: Decimal
    payable_call: Decimal
    last_full_raise: Decimal
    min_raise_to: Decimal
    max_raise_to: Decimal
    reopened: bool
    responsive_opponent: bool
    can_raise: bool
    can_full_raise: bool
    can_short_all_in: bool
    bet_level: int
    raise_level: int
    all_in: bool
    folded: bool
    active: bool
    reason: str
    pot_before: Decimal
    pot_after_call: Decimal


@dataclass
class _Player:
    remaining: Decimal
    live: Decimal = ZERO
    folded: bool = False
    last_acted_bet: Decimal | None = None
    last_required_raise: Decimal = ZERO
    blind_posted: bool = False


def _decision(
    index: int,
    actor: str,
    players: Mapping[str, _Player],
    current_bet: Decimal,
    last_full_raise: Decimal,
    raise_level: int,
    pot: Decimal,
    profile: str,
) -> Decision:
    player = players[actor]
    price = max(ZERO, current_bet - player.live)
    reopened = player.last_acted_bet is None or current_bet - player.last_acted_bet >= player.last_required_raise
    responsive = any(
        name != actor and not other.folded and other.remaining > ZERO and other.live + other.remaining > current_bet
        for name, other in players.items()
    )
    stack_total = player.live + player.remaining
    payable_call = min(price, player.remaining)
    pot_after_call = pot + payable_call
    # A pot raise adds the pot after calling to the price to be matched.
    maximum = min(stack_total, current_bet + pot_after_call) if profile == POT_LIMIT_PROFILE else stack_total
    minimum = current_bet + last_full_raise
    active = not player.folded and player.remaining > ZERO
    eligible = active and reopened and responsive and maximum > current_bet
    full = eligible and maximum >= minimum
    short = eligible and stack_total < minimum and maximum == stack_total
    allowed = full or short
    if not active:
        reason = "INACTIVE"
    elif not reopened:
        reason = "NOT_REOPENED"
    elif not responsive:
        reason = "NO_RESPONSIVE_OPPONENT"
    elif stack_total <= current_bet:
        reason = "STACK_AT_OR_BELOW_CALL"
    elif not allowed:
        reason = "POT_LIMIT_BELOW_MINIMUM"
    elif short:
        reason = "SHORT_ALL_IN_ONLY"
    else:
        reason = "FULL_RAISE_AVAILABLE"
    return Decision(
        index,
        actor,
        player.live,
        player.remaining,
        current_bet,
        price,
        payable_call,
        last_full_raise,
        minimum,
        maximum,
        reopened,
        responsive,
        allowed,
        full,
        short,
        1 + raise_level,
        raise_level,
        player.remaining == ZERO,
        player.folded,
        active,
        reason,
        pot,
        pot_after_call,
    )


def reconstruct(
    stacks: Mapping[str, Money],
    actions: Sequence[Action],
    *,
    big_blind: Money,
    profile: str = PROFILE,
) -> tuple[Decision, ...]:
    """Reconstruct using a fixed exact-money context independent of the caller."""
    context = Context(
        prec=40,
        rounding=ROUND_HALF_EVEN,
        Emin=-999999,
        Emax=999999,
        capitals=1,
        clamp=0,
        flags=[],
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )
    with localcontext(context):
        return _reconstruct(stacks, actions, big_blind=big_blind, profile=profile)


def _reconstruct(  # noqa: C901, PLR0912, PLR0915
    stacks: Mapping[str, Money],
    actions: Sequence[Action],
    *,
    big_blind: Money,
    profile: str = PROFILE,
) -> tuple[Decision, ...]:
    """Reconstruct pre-action rights from stacks and ordered original actions.

    The caller must independently verify seat order, action normalization,
    blind identity and rule applicability. No statistical flags are accepted.
    """
    if profile not in {PROFILE, POT_LIMIT_PROFILE}:
        raise ValueError("unsupported betting rule profile")
    blind = _money(big_blind)
    if blind <= ZERO or len(stacks) < 2 or any(not isinstance(p, str) or not p for p in stacks):
        raise ValueError("positive big blind and at least two named stacks required")
    players = {name: _Player(_money(stack)) for name, stack in stacks.items()}
    if any(p.remaining <= ZERO for p in players.values()):
        raise ValueError("initial stacks must be positive")
    current_bet, last_full_raise, raise_level = blind, blind, 0
    pot = ZERO
    decisions: list[Decision] = []
    voluntary = False
    returned = False
    for action in actions:
        if returned:
            raise ValueError("actions after a returned amount are unsupported")
        if action.player not in players:
            raise ValueError("unknown actor")
        player = players[action.player]
        if action.kind == "return" and profile == POT_LIMIT_PROFILE:
            if not voluntary or player.folded or action.amount is None:
                raise ValueError("invalid returned amount")
            amount = _money(action.amount)
            other_live = max((p.live for name, p in players.items() if name != action.player), default=ZERO)
            if amount <= ZERO or amount != player.live - other_live:
                raise ValueError("return must equal the unmatched live contribution")
            if any(
                not p.folded and p.remaining > ZERO and p.live < player.live
                for name, p in players.items()
                if name != action.player
            ):
                raise ValueError("return before betting is complete")
            player.live -= amount
            player.remaining += amount
            pot -= amount
            returned = True
            continue
        if player.folded or player.remaining == ZERO:
            raise ValueError("inactive actor")
        if action.kind in {"blind", "ante", "dead"}:
            if voluntary or action.amount is None:
                raise ValueError("forced posts must precede voluntary actions and have an amount")
            amount = _money(action.amount)
            if amount <= ZERO or amount > player.remaining:
                raise ValueError("invalid forced contribution")
            if action.kind == "blind":
                if player.blind_posted or amount > blind:
                    raise ValueError("duplicate blind or unsupported straddle")
                player.blind_posted = True
                player.live += amount
            player.remaining -= amount
            pot += amount
            continue
        if not voluntary and profile == POT_LIMIT_PROFILE and not any(p.blind_posted for p in players.values()):
            raise ValueError("pot-limit reconstruction requires explicit blind posts")
        voluntary = True
        decision = _decision(
            len(decisions), action.player, players, current_bet, last_full_raise, raise_level, pot, profile
        )
        if action.kind == "fold":
            if action.amount is not None:
                raise ValueError("fold cannot have an amount")
            player.folded = True
        elif action.kind == "check":
            if action.amount is not None or decision.call_price != ZERO:
                raise ValueError("cannot check facing a bet")
        elif action.kind == "call":
            if decision.call_price == ZERO:
                raise ValueError("cannot call without a price")
            target = player.live + decision.payable_call
            if action.amount is not None and _money(action.amount) != target:
                raise ValueError("call amount must be the total live contribution")
            player.remaining -= decision.payable_call
            pot += decision.payable_call
            player.live = target
        elif action.kind in {"raise", "bet"}:
            if action.amount is None or not decision.can_raise:
                raise ValueError("raise unavailable or missing target")
            target = _money(action.amount)
            if target <= current_bet or target > decision.max_raise_to:
                raise ValueError("raise target outside stack or current bet")
            increase = target - current_bet
            if increase < last_full_raise and target != player.live + player.remaining:
                raise ValueError("under-minimum raise must be all-in")
            last_full_raise = max(last_full_raise, increase)
            player.remaining -= target - player.live
            pot += target - player.live
            player.live = target
            current_bet = target
            raise_level += 1
        else:
            raise ValueError("unsupported action kind")
        player.last_acted_bet = current_bet
        player.last_required_raise = last_full_raise
        decisions.append(decision)
    return tuple(decisions)
