"""Configurable, conservative fixed-limit decision eligibility.

This module intentionally requires an explicit cap and street bet size. Those
rules vary by room/game and cannot be inferred safely from ``limitType=fl``.
It operates on normalized pre-action contributions and does not touch persisted
stat counters.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class FixedLimitRules:
    bet_size: Decimal
    max_full_bets: int | None
    all_in_full_bet_fraction: Decimal | None = None
    rule_provenance: str | None = None
    # Existing callers that pass an explicit max_full_bets retain the
    # previously capped behavior. Evidence-backed profiles pass None when a
    # room's heads-up exception has not been established.
    heads_up_uncapped: bool | None = False


@dataclass(frozen=True)
# This immutable result is a flat public record for one pre-action decision.
# pylint: disable=too-many-instance-attributes
class FixedLimitDecision:
    player: str
    to_call: Decimal
    call_amount: Decimal
    can_check: bool
    can_bet: bool | None
    can_call: bool
    can_fold: bool
    can_raise: bool | None
    full_bets_used: int
    responders: tuple[str, ...]
    reason: str
    rule_provenance: str | None = None
    remaining_stack: Decimal = Decimal(0)
    live_price: Decimal = Decimal(0)
    street_commitment: Decimal = Decimal(0)
    last_full_raise: Decimal | None = None
    cap: int | None = None
    can_complete: bool | None = None


@dataclass
# Street-local poker state intentionally keeps its independent facts together.
# pylint: disable=too-many-instance-attributes
class FixedLimitRound:
    """Street-local state; callers provide normalized, ordered actions."""

    stacks: dict[str, Decimal]
    commitments: dict[str, Decimal]
    live_price: Decimal = Decimal(0)
    full_bets_used: int = 0
    folded: set[str] = field(default_factory=set)
    all_in: set[str] = field(default_factory=set)
    last_faced_price: dict[str, Decimal] = field(default_factory=dict)
    checked_without_wager: set[str] = field(default_factory=set)
    last_action_price: dict[str, Decimal] = field(default_factory=dict)
    acted_since_full_raise: set[str] = field(default_factory=set)
    cumulative_short_raises: Decimal = Decimal(0)
    cap_accounting_unknown: bool = False
    # Players whose raise right was restored by a bet that counts as full
    # although the price moved by less than one whole bet size.
    reopened: set[str] = field(default_factory=set)
    bring_in_posted: bool = False

    def __post_init__(self) -> None:
        self.stacks = {p: Decimal(v) for p, v in self.stacks.items()}
        self.commitments = {p: Decimal(self.commitments.get(p, 0)) for p in self.stacks}
        self.folded = set(self.folded)
        self.all_in = set(self.all_in)
        self.last_faced_price = dict(self.last_faced_price or {p: Decimal(0) for p in self.stacks})
        self.checked_without_wager = set(self.checked_without_wager)
        self.last_action_price = dict(self.last_action_price)
        self.acted_since_full_raise = set(self.acted_since_full_raise)
        self.reopened = set(self.reopened)

    def decision(self, player: str, rules: FixedLimitRules) -> FixedLimitDecision:
        actor_can_act = player not in self.folded and player not in self.all_in
        responders = tuple(
            sorted(
                p
                for p, chips in self.stacks.items()
                if p != player and p not in self.folded and p not in self.all_in and chips > 0
            )
        )
        price = self.live_price
        if not responders:
            # Nobody is left to pay the nominal price of a short big blind: only
            # the chips actually posted by the others can be matched.
            matched = max((chips for p, chips in self.commitments.items() if p != player), default=Decimal(0))
            price = min(price, matched)
        due = max(Decimal(0), price - self.commitments[player])
        last_price = self.last_action_price.get(player)
        reopened = (
            last_price is None
            or player in self.reopened
            or (rules.bet_size > 0 and self.live_price - last_price >= rules.bet_size)
        )
        can_raise, reason = self._raise_eligibility(
            player, responders, due, actor_can_act, rules, reopened
        )
        can_bet = self._can_bet(player, actor_can_act, responders, rules)
        return FixedLimitDecision(
            player=player,
            to_call=due,
            call_amount=min(due, self.stacks[player]) if actor_can_act else Decimal(0),
            can_check=actor_can_act and due == 0,
            can_bet=can_bet,
            can_call=actor_can_act and due > 0 and self.stacks[player] > 0,
            can_fold=actor_can_act and due > 0,
            can_raise=can_raise,
            full_bets_used=self.full_bets_used,
            responders=responders,
            reason=reason,
            rule_provenance=rules.rule_provenance,
            remaining_stack=self.stacks[player],
            live_price=self.live_price,
            street_commitment=self.commitments[player],
            last_full_raise=rules.bet_size if rules.bet_size > 0 else None,
            cap=rules.max_full_bets,
        )

    def _raise_eligibility(
        self,
        player: str,
        responders: tuple[str, ...],
        due: Decimal,
        actor_can_act: bool,
        rules: FixedLimitRules,
        reopened: bool,
    ) -> tuple[bool | None, str]:
        result: tuple[bool | None, str]
        if not actor_can_act:
            result = (False, "actor_cannot_act")
        elif not responders:
            result = (False, "no_responsive_opponent")
        elif self.stacks[player] <= due:
            result = (False, "stack_cannot_raise")
        elif self.cap_accounting_unknown:
            result = (None, "partial_all_in_rule_unknown")
        elif rules.bet_size <= 0:
            result = (None, "fixed_limit_rule_unknown")
        elif not reopened:
            result = (False, "action_not_reopened")
        else:
            cap_allowed, cap_reason = self._cap_allows_raise(responders, rules)
            if cap_allowed is not True:
                result = (cap_allowed, cap_reason or "fixed_limit_rule_unknown")
            else:
                result = (True, cap_reason or "raise_open")
        return result

    def _cap_allows_raise(
        self, responders: tuple[str, ...], rules: FixedLimitRules
    ) -> tuple[bool | None, str | None]:
        # An all-in player remains in the hand even though they cannot respond.
        # A single responsive opponent does not establish a heads-up hand.
        heads_up = len(responders) == 1 and len(self.stacks.keys() - self.folded) == 2
        if heads_up and rules.heads_up_uncapped is True:
            return True, "heads_up_uncapped"
        if rules.max_full_bets is None or rules.max_full_bets <= 0:
            return None, "fixed_limit_rule_unknown"
        if self.full_bets_used < rules.max_full_bets:
            return True, None
        # With one responder but additional all-in players, the room must
        # specify whether its exception applies to this mixed situation.
        if len(responders) == 1 and rules.heads_up_uncapped is not False:
            return None, "heads_up_cap_rule_unknown"
        return False, "fixed_limit_cap"

    def _can_bet(
        self,
        player: str,
        actor_can_act: bool,
        responders: tuple[str, ...],
        rules: FixedLimitRules,
    ) -> bool | None:
        # Any live price, a blind's included, makes the aggressive action a raise:
        # a big blind with the option owes nothing and still cannot open.
        if not actor_can_act or self.stacks[player] <= 0 or self.live_price > 0 or not responders:
            return False
        if rules.bet_size <= 0:
            return None
        if rules.max_full_bets is not None and rules.max_full_bets <= 0:
            return None
        # A known-size first bet in an unopened round cannot be prevented by
        # the round cap: a valid fixed-limit round must allow that first bet.
        # Once a full bet has already been counted, an unknown cap still makes
        # any later aggressive action unknown.
        if self.full_bets_used == 0:
            return True
        if self.cap_accounting_unknown:
            return None
        if rules.max_full_bets is None or rules.max_full_bets <= 0:
            return None
        return self.full_bets_used < rules.max_full_bets

    def apply(
        self,
        player: str,
        kind: str,
        amount: Decimal = Decimal(0),
        *,
        all_in: bool = False,
        total_to: Decimal | None = None,
        live_post: bool = False,
        live_amount: Decimal | None = None,
        rules: FixedLimitRules,
    ) -> None:
        """Apply one normalized action after recording its pre-action decision."""
        kind = kind.lower()
        if kind in {"fold", "folds"}:
            self.folded.add(player)
            self.last_faced_price[player] = self.live_price
            self.last_action_price[player] = self.live_price
            self.checked_without_wager.discard(player)
            self.reopened.discard(player)
            return
        if kind in {"check", "checks"}:
            self.reopened.discard(player)
            self.last_faced_price[player] = self.live_price
            self.last_action_price[player] = self.live_price
            if self.live_price == self.commitments[player]:
                self.checked_without_wager.add(player)
            return
        if kind in {"post", "posts"}:
            self._apply_post(player, amount, live_post, all_in, live_amount)
            return
        self.reopened.discard(player)
        self._apply_voluntary_action(player, kind, amount, total_to, all_in, rules)

    def _apply_post(
        self, player: str, amount: Decimal, live: bool, all_in: bool, live_amount: Decimal | None = None
    ) -> None:
        paid = min(max(Decimal(amount), Decimal(0)), self.stacks[player])
        self.stacks[player] -= paid
        if live:
            live_paid = paid if live_amount is None else min(paid, max(Decimal(live_amount), Decimal(0)))
            self.commitments[player] += live_paid
            self.live_price = max(self.live_price, self.commitments[player])
        if all_in or self.stacks[player] == 0:
            self.all_in.add(player)

    def _apply_voluntary_action(
        self,
        player: str,
        kind: str,
        amount: Decimal,
        total_to: Decimal | None,
        all_in: bool,
        rules: FixedLimitRules,
    ) -> None:
        paid = min(max(Decimal(amount), Decimal(0)), self.stacks[player])
        self.stacks[player] -= paid
        if all_in or self.stacks[player] == 0:
            self.all_in.add(player)
        self.last_faced_price[player] = self.live_price
        self.checked_without_wager.discard(player)
        if kind in {"bet", "bets", "raise", "raises", "complete", "completes"}:
            previous_price = self.live_price
            target = Decimal(total_to) if total_to is not None else self.commitments[player] + paid
            increment = max(Decimal(0), target - self.live_price)
            self.commitments[player] = target
            self.live_price = max(self.live_price, target)
            self._account_bet_increment(player, kind, previous_price, target, increment, all_in, rules)
        elif kind in {"call", "calls"}:
            self.commitments[player] = min(self.live_price, self.commitments[player] + paid)
        self.acted_since_full_raise.add(player)
        self.last_action_price[player] = self.live_price

    def _account_bet_increment(
        self,
        player: str,
        kind: str,
        previous_price: Decimal,
        target: Decimal,
        increment: Decimal,
        all_in: bool,
        rules: FixedLimitRules,
    ) -> None:
        if rules.bet_size <= 0:
            return
        # PokerStars writes a Stud completion as a raise-to the full bet, so a
        # raise that first reaches it over a bring-in is a completion as well.
        completion = previous_price < rules.bet_size <= target and (
            kind in {"complete", "completes"}
            or (kind in {"raise", "raises"} and self.bring_in_posted and self.full_bets_used == 0)
        )
        qualifying_partial_all_in = (
            all_in
            and increment > 0
            and rules.all_in_full_bet_fraction is not None
            and increment >= rules.bet_size * rules.all_in_full_bet_fraction
        )
        if (
            all_in
            and not completion
            and 0 < increment < rules.bet_size
            and rules.all_in_full_bet_fraction is None
        ):
            self.cap_accounting_unknown = True
        if completion or qualifying_partial_all_in:
            self._record_full_bet()
            self.reopened = set(self.stacks) - {player}
        elif increment >= rules.bet_size:
            self.full_bets_used += max(1, int(increment / rules.bet_size))
            self._reset_short_raise_state()
        elif increment > 0:
            self.cumulative_short_raises += increment
            if self.cumulative_short_raises >= rules.bet_size:
                self._record_full_bet()

    def _record_full_bet(self) -> None:
        self.full_bets_used += 1
        self._reset_short_raise_state()

    def _reset_short_raise_state(self) -> None:
        self.acted_since_full_raise.clear()
        self.cumulative_short_raises = Decimal(0)


def decision_from_prior_actions(
    *,
    stacks: Mapping[str, Decimal],
    commitments: Mapping[str, Decimal],
    live_price: Decimal,
    full_bets_used: int,
    actor: str,
    rules: FixedLimitRules,
    folded: set[str] | None = None,
    all_in: set[str] | None = None,
    last_action_price: Mapping[str, Decimal] | None = None,
    checked_without_wager: set[str] | None = None,
) -> FixedLimitDecision:
    """Classify a single decision from an already replayed pre-action state."""
    state = FixedLimitRound(
        dict(stacks),
        dict(commitments),
        Decimal(live_price),
        full_bets_used,
        folded=folded or set(),
        all_in=all_in or set(),
        checked_without_wager=checked_without_wager or set(),
        last_action_price=dict(last_action_price or {}),
    )
    return state.decision(actor, rules)


def fixed_limit_timeline(
    actions_by_street: Mapping[str, Sequence[Sequence[object]]],
    action_streets: Sequence[str],
    starting_stacks: Mapping[str, Decimal],
    bet_sizes_by_street: Mapping[int, Decimal],
    max_full_bets: int | None,
    *,
    rules_by_street: Mapping[int, FixedLimitRules] | None = None,
) -> dict[tuple[int, int], FixedLimitDecision]:
    """Replay a parsed hand once and key pre-action decisions by street/actionNo.

    ``street_index`` follows ``HandsActions.street`` (preflop is 0; the forced
    blind/ante street is -1). ``actionNo`` is the stable one-based hand order,
    including draw events. The map only emits betting decisions. Missing bet
    sizes or a missing/room-dependent cap keep ``can_raise`` as UNKNOWN.

    Existing callers can pass one shared ``max_full_bets`` value. A caller with
    an evidence-backed room profile should pass ``rules_by_street`` so the
    street sizing, all-in threshold, heads-up cap rule and provenance travel
    with each decision. Entries in that mapping override the legacy cap for
    their street; the sizing map should describe the same profile.
    """
    starting = {player: Decimal(stack) for player, stack in starting_stacks.items()}
    folded: set[str] = set()
    all_in: set[str] = set()
    state = FixedLimitRound(starting, {})
    timeline: dict[tuple[int, int], FixedLimitDecision] = {}
    action_no = 0
    for source_index, street_name in enumerate(action_streets):
        street_index = source_index - 1
        state = _start_timeline_street(
            state, source_index, street_index, bet_sizes_by_street, folded, all_in
        )
        bet_size = bet_sizes_by_street.get(street_index)
        if bet_size is None and source_index == 0:
            # Blinds are live money of the first betting round: without a size
            # of their own they are read against that round's.
            bet_size = bet_sizes_by_street.get(0)
        rules = (rules_by_street or {}).get(street_index)
        if rules is None:
            rules = FixedLimitRules(
                Decimal(bet_size) if bet_size is not None else Decimal(0), max_full_bets
            )
        for action in actions_by_street.get(street_name, ()):
            action_no += 1
            if len(action) < 2:
                continue
            player, raw_kind = str(action[0]), str(action[1]).strip().lower()
            if player not in state.stacks:
                continue
            if raw_kind in {"discards", "stands pat"}:
                continue
            # Stud bring-ins are forced posts on THIRD, not on the separate
            # blind/ante street. Keep them out of the decision stream while
            # still applying their live price before the first response.
            if _is_forced_post(raw_kind):
                _apply_forced_post(state, action, player, raw_kind, rules)
                continue
            if raw_kind in {"cashout", "cash out", "uncalled", "uncalled bet", "rake", "collect"}:
                continue
            timeline[(street_index, action_no)] = state.decision(player, rules)
            _apply_timeline_action(state, action, player, raw_kind, rules)
        folded = state.folded
        all_in = state.all_in
    return timeline


def _start_timeline_street(
    state: FixedLimitRound,
    source_index: int,
    street_index: int,
    bet_sizes_by_street: Mapping[int, Decimal],
    folded: set[str],
    all_in: set[str],
) -> FixedLimitRound:
    if source_index > 1:
        return FixedLimitRound(state.stacks, {}, folded=folded, all_in=all_in)
    bet_size = bet_sizes_by_street.get(street_index)
    if source_index == 1 and bet_size is not None and Decimal(bet_size) > 0:
        # The live big blind is the first full preflop bet for cap accounting,
        # although its forced post happened on street -1.
        if state.live_price >= Decimal(bet_size) and state.full_bets_used == 0:
            state.full_bets_used = 1
    return state


def _is_forced_post(kind: str) -> bool:
    return kind in {
        "ante",
        "antes",
        "small blind",
        "secondsb",
        "big blind",
        "both",
        "bring-in",
        "bring in",
        "bringin",
        "straddle",
        "button blind",
        "dead blind",
    }


def _apply_forced_post(
    state: FixedLimitRound, action: Sequence[object], player: str, kind: str, rules: FixedLimitRules
) -> None:
    amount = Decimal(str(action[2])) if len(action) > 2 and _is_number(action[2]) else Decimal(0)
    live_amount = Decimal(0) if kind in {"ante", "antes", "dead blind", "secondsb"} else amount
    if kind == "both":
        if rules.bet_size > 0:
            live_amount = min(amount, rules.bet_size)
        else:
            live_amount = Decimal(0)
            state.cap_accounting_unknown = True
    if kind in {"bring-in", "bring in", "bringin"}:
        state.bring_in_posted = True
    previous_price = state.live_price
    state.apply(
        player,
        "post",
        amount,
        all_in=_action_all_in(action),
        live_post=live_amount > 0,
        live_amount=live_amount,
        rules=rules,
    )
    if kind in {"big blind", "both"} and player in state.all_in:
        # An all-in for less still sets the nominal price for the players behind,
        # while the poster stays committed only for the chips posted.
        state.live_price = max(state.live_price, rules.bet_size)
    # The opening level is one full bet however many players post it.
    if kind in {"big blind", "both"} and 0 < rules.bet_size and previous_price < rules.bet_size <= state.live_price:
        state.full_bets_used += 1


def _apply_timeline_action(
    state: FixedLimitRound,
    action: Sequence[object],
    player: str,
    kind: str,
    rules: FixedLimitRules,
) -> None:
    amount = Decimal(str(action[2])) if len(action) > 2 and _is_number(action[2]) else Decimal(0)
    total_to = Decimal(str(action[3])) if len(action) >= 4 and _is_number(action[3]) else None
    if kind in {"raises", "raise", "completes", "complete"} and len(action) >= 5 and _is_number(action[4]):
        amount += Decimal(str(action[4]))
    state.apply(player, kind, amount, all_in=_action_all_in(action), total_to=total_to, rules=rules)


def _is_number(value: object) -> bool:
    try:
        Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return False
    return not isinstance(value, bool)


def _action_all_in(action: Sequence[object]) -> bool:
    return bool(action and isinstance(action[-1], bool) and action[-1])
