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
from typing import Literal


def _decimal_fact(value: Decimal) -> str:
    """Serialize a monetary fact without depending on the SQL column scale."""
    if value.is_zero():
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


HeadsUpTiming = Literal["hand_start", "round_start", "decision", "never", "unknown", "tournament_field", "table_2max"]
HeadsUpPopulation = Literal["nonfolded", "with_chips", "unknown"]


@dataclass(frozen=True)
class FixedLimitRules:
    bet_size: Decimal
    max_full_bets: int | None
    all_in_full_bet_fraction: Decimal | None = None
    rule_provenance: str | None = None
    # Existing callers that pass an explicit max_full_bets retain the
    # previously capped behavior. Evidence-backed profiles pass None when a
    # room's heads-up exception has not been established.
    heads_up_uncapped: bool | None | Literal["unspecified"] = "unspecified"
    # None preserves the older heads_up_uncapped API. New profiles should
    # specify the evaluation instant and population explicitly.
    heads_up_timing: HeadsUpTiming | None = None
    heads_up_population: HeadsUpPopulation = "nonfolded"
    tournament_players_remaining: int | None = None
    table_max_seats: int | None = None
    blind_counts_toward_cap: bool | None = True
    opening_bet_counts_toward_cap: bool | None = True
    # "legacy" retains the old threshold-based cap treatment for callers
    # which explicitly supplied only all_in_full_bet_fraction.
    partial_all_in_counts_toward_cap: bool | None | Literal["legacy"] = "legacy"
    cumulative_short_all_ins: bool | None = None
    # Explicit Stud policy. Absence leaves full-completion rights unverified.
    stud_bring_in: Decimal | None = None
    completion_counts_toward_cap: bool | None | Literal["opening"] = "opening"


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
    completion_target: Decimal | None = None
    completion_required: Decimal | None = None
    completion_reason: str | None = None
    short_completion_all_in: bool | None = None
    dealt_count: int = 0
    nonfolded_count: int = 0
    responder_count: int = 0
    round_start_count: int = 0
    tournament_players_remaining: int | None = None
    forced_live: Decimal = Decimal(0)
    forced_dead: Decimal = Decimal(0)
    full_raises: int = 0
    partial_raises: int = 0
    rules: FixedLimitRules | None = None
    round_start_with_chips: int = 0
    live_big_blind: Decimal | None = Decimal(0)
    nominal_big_blind: Decimal | None = None
    short_big_blind: bool | None = None
    dead_blind: Decimal | None = Decimal(0)
    forced_post_amount_unknown: bool = False
    action_reopened: bool | None = None
    cap_accounting_unknown: bool = False
    cap_accounting_reason: str | None = None
    uncertain_cap_units: int = 0
    unbounded_cap_uncertainty: bool = False

    def ledger_facts(self) -> dict[str, object]:
        """Return JSON-safe pre-action facts and the policy used to evaluate them."""
        rules = self.rules
        return {
            "dealt_count": self.dealt_count,
            "nonfolded_count": self.nonfolded_count,
            "responder_count": self.responder_count,
            "round_start_count": self.round_start_count,
            "round_start_with_chips": self.round_start_with_chips,
            "tournament_players_remaining": self.tournament_players_remaining,
            "table_max_seats": rules.table_max_seats if rules else None,
            "live_price": _decimal_fact(self.live_price),
            "street_commitment": _decimal_fact(self.street_commitment),
            "remaining_stack": _decimal_fact(self.remaining_stack),
            "forced_live": _decimal_fact(self.forced_live),
            "forced_dead": _decimal_fact(self.forced_dead),
            "live_big_blind": _decimal_fact(self.live_big_blind) if self.live_big_blind is not None else None,
            "nominal_big_blind": _decimal_fact(self.nominal_big_blind) if self.nominal_big_blind is not None else None,
            "short_big_blind": self.short_big_blind,
            "dead_blind": _decimal_fact(self.dead_blind) if self.dead_blind is not None else None,
            "forced_post_amount_unknown": self.forced_post_amount_unknown,
            "full_bets_used": self.full_bets_used,
            "full_raises": self.full_raises,
            "partial_raises": self.partial_raises,
            "cap": self.cap,
            "action_reopened": self.action_reopened,
            "cap_accounting_unknown": self.cap_accounting_unknown,
            "cap_accounting_reason": self.cap_accounting_reason,
            "uncertain_cap_units": self.uncertain_cap_units,
            "unbounded_cap_uncertainty": self.unbounded_cap_uncertainty,
            "heads_up_timing": rules.heads_up_timing if rules else None,
            "heads_up_population": rules.heads_up_population if rules else None,
            "heads_up_uncapped": rules.heads_up_uncapped if rules else None,
            "blind_counts_toward_cap": rules.blind_counts_toward_cap if rules else None,
            "opening_bet_counts_toward_cap": rules.opening_bet_counts_toward_cap if rules else None,
            "partial_all_in_counts_toward_cap": rules.partial_all_in_counts_toward_cap if rules else None,
            "all_in_full_bet_fraction": _decimal_fact(rules.all_in_full_bet_fraction)
            if rules and rules.all_in_full_bet_fraction is not None
            else None,
            "cumulative_short_all_ins": rules.cumulative_short_all_ins if rules else None,
            "stud_bring_in": str(rules.stud_bring_in) if rules and rules.stud_bring_in is not None else None,
            "completion_counts_toward_cap": rules.completion_counts_toward_cap if rules else None,
            "completion_target": str(self.completion_target) if self.completion_target is not None else None,
            "completion_required": str(self.completion_required) if self.completion_required is not None else None,
            "completion_reason": self.completion_reason,
            "short_completion_all_in": self.short_completion_all_in,
        }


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
    bring_in_amount_unknown: bool = False
    completion_cap_already_accounted: bool = False
    cap_accounting_reason: str | None = None
    uncertain_cap_units: int = 0
    unbounded_cap_uncertainty: bool = False
    dealt_count: int | None = None
    round_start_count: int | None = None
    round_start_with_chips: int | None = None
    forced_live: Decimal = Decimal(0)
    forced_dead: Decimal = Decimal(0)
    full_raises: int = 0
    partial_raises: int = 0
    short_raise_events: list[tuple[Decimal, Decimal]] = field(default_factory=list)
    live_big_blind: Decimal | None = Decimal(0)
    nominal_big_blind: Decimal | None = None
    short_big_blind: bool | None = None
    dead_blind: Decimal | None = Decimal(0)
    forced_post_amount_unknown: bool = False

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
        if self.dealt_count is None:
            self.dealt_count = len(self.stacks)
        if self.round_start_count is None:
            self.round_start_count = len(self.stacks.keys() - self.folded)
        if self.round_start_with_chips is None:
            self.round_start_with_chips = sum(
                chips > 0 and player not in self.folded and player not in self.all_in
                for player, chips in self.stacks.items()
            )

    def decision(self, player: str, rules: FixedLimitRules) -> FixedLimitDecision:
        actor_can_act = player not in self.folded and player not in self.all_in and self.stacks[player] > 0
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
        reopened = self._action_reopened(player, rules)
        can_raise, reason = self._raise_eligibility(player, responders, due, actor_can_act, rules, reopened)
        can_bet = self._can_bet(player, actor_can_act, responders, rules)
        complete, target, required, completion_reason, short_all_in = self._completion_eligibility(
            player, actor_can_act, responders, rules, reopened
        )
        return FixedLimitDecision(
            player=player,
            to_call=due,
            call_amount=min(due, self.stacks[player]) if actor_can_act else Decimal(0),
            can_check=actor_can_act and due == 0 and not (self.bring_in_amount_unknown and self.live_price == 0),
            can_bet=can_bet,
            can_call=actor_can_act and due > 0 and self.stacks[player] > 0,
            can_fold=actor_can_act and due > 0,
            can_raise=can_raise,
            can_complete=complete,
            completion_target=target,
            completion_required=required,
            completion_reason=completion_reason,
            short_completion_all_in=short_all_in,
            full_bets_used=self.full_bets_used,
            responders=responders,
            reason=reason,
            rule_provenance=rules.rule_provenance,
            remaining_stack=self.stacks[player],
            live_price=self.live_price,
            street_commitment=self.commitments[player],
            last_full_raise=rules.bet_size if rules.bet_size > 0 else None,
            cap=rules.max_full_bets,
            dealt_count=self.dealt_count or 0,
            nonfolded_count=len(self.stacks.keys() - self.folded),
            responder_count=len(responders),
            round_start_count=self.round_start_count or 0,
            tournament_players_remaining=rules.tournament_players_remaining,
            forced_live=self.forced_live,
            forced_dead=self.forced_dead,
            full_raises=self.full_raises,
            partial_raises=self.partial_raises,
            rules=rules,
            round_start_with_chips=self.round_start_with_chips or 0,
            live_big_blind=self.live_big_blind,
            nominal_big_blind=self.nominal_big_blind,
            short_big_blind=self.short_big_blind,
            dead_blind=self.dead_blind,
            forced_post_amount_unknown=self.forced_post_amount_unknown,
            action_reopened=reopened,
            cap_accounting_unknown=self.cap_accounting_unknown,
            cap_accounting_reason=self.cap_accounting_reason,
            uncertain_cap_units=self.uncertain_cap_units,
            unbounded_cap_uncertainty=self.unbounded_cap_uncertainty,
        )

    def _completion_window(self, rules: FixedLimitRules) -> tuple | None:
        if not self.bring_in_posted:
            # A new street has no live bring-in to complete, regardless of
            # whether its rules include a Stud bring-in profile.
            return False, None, None, "no_live_bring_in", False
        if not _valid_stud_completion_rules(rules):
            return None, None, None, "stud_completion_rule_unknown", None
        if self.live_price >= rules.bet_size:
            return False, None, None, "completion_already_made", False
        return None

    def _completion_eligibility(
        self,
        player: str,
        actor_can_act: bool,
        responders: tuple[str, ...],
        rules: FixedLimitRules,
        reopened: bool | None,
    ) -> tuple[bool | None, Decimal | None, Decimal | None, str, bool | None]:
        """Evaluate a full Stud completion from the prefix and explicit policy."""
        window = self._completion_window(rules)
        if window is not None:
            return window
        target = rules.bet_size
        required = max(Decimal(0), target - self.commitments[player])
        block = self._completion_actor_block(actor_can_act, responders, reopened)
        if block is not None:
            allowed, reason = block
            return allowed, target, None if self.bring_in_amount_unknown else required, reason, allowed
        if self.bring_in_amount_unknown:
            return None, target, None, "bring_in_amount_unknown", None
        # A completion is the first full bet. An unknown raise cap cannot
        # prohibit that opening, provided no cap accounting is unresolved.
        cap_allowed: bool | None
        if (self.full_bets_used == 0 and not self.cap_accounting_unknown
                and not self.unbounded_cap_uncertainty and rules.max_full_bets is None):
            cap_allowed, cap_reason = True, None
        else:
            cap_allowed, cap_reason = self._cap_allows_raise(responders, rules)
        if cap_allowed is not True:
            return cap_allowed, target, required, cap_reason or "fixed_limit_rule_unknown", cap_allowed
        if self.stacks[player] < required:
            short = self.stacks[player] > max(Decimal(0), self.live_price - self.commitments[player])
            return False, target, required, "stack_cannot_complete", short
        return True, target, required, "completion_open", False

    @staticmethod
    def _completion_actor_block(
        actor_can_act: bool, responders: tuple[str, ...], reopened: bool | None
    ) -> tuple[bool | None, str] | None:
        if not actor_can_act:
            return False, "actor_cannot_act"
        if not responders:
            return False, "no_responsive_opponent"
        if reopened is False:
            return False, "action_not_reopened"
        if reopened is None:
            return None, "reopening_rule_unknown"
        return None

    def _action_reopened(self, player: str, rules: FixedLimitRules) -> bool | None:
        last_price = self.last_action_price.get(player)
        if last_price is None or player in self.reopened:
            return True
        if self.live_price <= last_price:
            return False
        if not self.short_raise_events and rules.bet_size > 0 and self.live_price - last_price >= rules.bet_size:
            return True
        fraction = rules.all_in_full_bet_fraction
        if rules.bet_size <= 0 or fraction is None or fraction <= 0:
            return None
        increments = [(start, end) for start, end in self.short_raise_events if start >= last_price]
        if len(increments) < 2 or self.live_price - last_price < rules.bet_size:
            return False
        return rules.cumulative_short_all_ins

    def _raise_eligibility(
        self,
        player: str,
        responders: tuple[str, ...],
        due: Decimal,
        actor_can_act: bool,
        rules: FixedLimitRules,
        reopened: bool | None,
    ) -> tuple[bool | None, str]:
        actor_block = self._actor_raise_block(player, responders, due, actor_can_act)
        if actor_block is not None:
            return False, actor_block
        if reopened is False:
            return False, "action_not_reopened"
        if self.bring_in_amount_unknown and self.live_price < rules.bet_size:
            return None, "bring_in_amount_unknown"
        if not _valid_rule_values(rules):
            return None, "fixed_limit_rule_unknown"
        if reopened is None:
            return None, self.cap_accounting_reason or "reopening_rule_unknown"
        if not reopened:
            return False, "action_not_reopened"
        cap_allowed, cap_reason = self._cap_allows_raise(responders, rules)
        return cap_allowed, cap_reason or ("raise_open" if cap_allowed is True else "fixed_limit_rule_unknown")

    def _actor_raise_block(
        self, player: str, responders: tuple[str, ...], due: Decimal, actor_can_act: bool
    ) -> str | None:
        if not actor_can_act:
            return "actor_cannot_act"
        if not responders:
            return "no_responsive_opponent"
        if self.stacks[player] <= due:
            return "stack_cannot_raise"
        return None

    def _cap_allows_raise(self, responders: tuple[str, ...], rules: FixedLimitRules) -> tuple[bool | None, str | None]:
        if self.unbounded_cap_uncertainty:
            return None, self.cap_accounting_reason
        if rules.max_full_bets is not None and rules.max_full_bets > self.full_bets_used + self.uncertain_cap_units:
            return True, None
        return self._cap_boundary(rules)

    def _cap_boundary(self, rules: FixedLimitRules) -> tuple[bool | None, str | None]:
        heads_up = self._heads_up_exception(rules)
        if heads_up is True:
            return True, "heads_up_uncapped"
        if rules.max_full_bets is None or rules.max_full_bets <= 0:
            return None, "fixed_limit_rule_unknown"
        if heads_up is None:
            return None, "heads_up_cap_rule_unknown"
        if self.full_bets_used < rules.max_full_bets:
            return None, self.cap_accounting_reason or "cap_accounting_rule_unknown"
        return False, "fixed_limit_cap"

    def _heads_up_exception(self, rules: FixedLimitRules) -> bool | None:
        timing = self._heads_up_timing(rules)
        if timing == "never":
            return False
        if timing == "unknown":
            return None
        if timing == "tournament_field":
            return None if rules.tournament_players_remaining is None else rules.tournament_players_remaining == 2
        if timing == "table_2max":
            return None if rules.table_max_seats is None else rules.table_max_seats == 2
        if timing == "hand_start":
            return self.dealt_count == 2
        return self._heads_up_population_matches(timing, rules.heads_up_population)

    def _heads_up_population_matches(self, timing: HeadsUpTiming, population: HeadsUpPopulation) -> bool | None:
        """Evaluate a timed population only when its counting policy is known."""
        if timing == "round_start":
            nonfolded, with_chips = self.round_start_count, self.round_start_with_chips
        elif timing == "decision":
            nonfolded = len(self.stacks.keys() - self.folded)
            with_chips = sum(
                chips > 0 and p not in self.folded and p not in self.all_in for p, chips in self.stacks.items()
            )
        else:
            return None
        if population == "unknown":
            return (nonfolded == 2) if (nonfolded == 2) == (with_chips == 2) else None
        return (nonfolded if population == "nonfolded" else with_chips) == 2

    def _heads_up_timing(self, rules: FixedLimitRules) -> HeadsUpTiming:
        if rules.heads_up_timing is not None:
            return rules.heads_up_timing
        # A legacy boolean does not specify how an all-in third player counts.
        if rules.heads_up_uncapped is True:
            return "unknown" if self._legacy_mixed_population() else "decision"
        return "unknown" if rules.heads_up_uncapped is None else "never"

    def _legacy_mixed_population(self) -> bool:
        nonfolded = len(self.stacks.keys() - self.folded)
        with_chips = sum(
            chips > 0 and p not in self.folded and p not in self.all_in for p, chips in self.stacks.items()
        )
        return nonfolded > 2 and with_chips == 2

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
        if self.bring_in_amount_unknown:
            return None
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
        else:
            live_paid = Decimal(0)
        self.forced_live += live_paid
        self.forced_dead += paid - live_paid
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
            self._account_bet_increment(player, kind, previous_price, target, increment, player in self.all_in, rules)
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
        completion = previous_price < rules.bet_size == target and (
            kind in {"complete", "completes"} or (kind in {"raise", "raises"} and self.bring_in_posted)
        )
        partial_all_in = all_in and 0 < increment < rules.bet_size and not completion
        qualifying_partial_all_in = (
            all_in
            and 0 < increment < rules.bet_size
            and rules.all_in_full_bet_fraction is not None
            and increment >= rules.bet_size * rules.all_in_full_bet_fraction
        )
        if partial_all_in:
            self.partial_raises += int(previous_price > 0)
            self.short_raise_events.append((previous_price, target))
            if previous_price == 0:
                self._account_short_opening(increment, rules)
            else:
                self._account_partial_completion(increment, target, rules)
        elif 0 < increment < rules.bet_size and not completion:
            # A non-all-in partial wager cannot establish a full cap unit.
            self.cap_accounting_unknown = True
            self.unbounded_cap_uncertainty = True
            self.cap_accounting_reason = self.cap_accounting_reason or "invalid_wager_sequence"
        if completion or qualifying_partial_all_in:
            if completion:
                self._account_completion(rules)
            else:
                self._reset_short_raise_state()
            self.reopened = set(self.stacks) - {player}
        elif increment >= rules.bet_size:
            if previous_price == 0:
                self._count_cap_unit(rules.opening_bet_counts_toward_cap)
            else:
                self.full_raises += 1
                self.full_bets_used += max(1, int(increment / rules.bet_size))
            self._reset_short_raise_state()
            self.reopened = set(self.stacks) - {player}

    def _account_partial_completion(self, increment: Decimal, target: Decimal, rules: FixedLimitRules) -> None:
        previous_units = self.full_bets_used, self.uncertain_cap_units
        self._account_partial_cap(increment, rules)
        if self.bring_in_posted and target < rules.bet_size:
            self.completion_cap_already_accounted |= previous_units != (self.full_bets_used, self.uncertain_cap_units)

    def _account_completion(self, rules: FixedLimitRules) -> None:
        counts = rules.completion_counts_toward_cap
        if self.completion_cap_already_accounted:
            self._reset_short_raise_state()
        else:
            self._record_full_bet(rules.opening_bet_counts_toward_cap if counts == "opening" else counts)
        self.completion_cap_already_accounted = False

    def _account_short_opening(self, increment: Decimal, rules: FixedLimitRules) -> None:
        if rules.opening_bet_counts_toward_cap is False:
            return
        partial = rules.partial_all_in_counts_toward_cap
        if partial == "legacy" and rules.opening_bet_counts_toward_cap is True:
            self._account_partial_cap(increment, rules)
            return
        if partial == "legacy":
            fraction = rules.all_in_full_bet_fraction
            partial = None if fraction is None else increment >= rules.bet_size * fraction
        if partial is False:
            return
        counts = True if partial is True and rules.opening_bet_counts_toward_cap is True else None
        self._count_cap_unit(counts, reason="partial_all_in_rule_unknown")

    def _account_partial_cap(self, increment: Decimal, rules: FixedLimitRules) -> None:
        policy = rules.partial_all_in_counts_toward_cap
        if policy == "legacy":
            fraction = rules.all_in_full_bet_fraction
            policy = None if fraction is None else increment >= rules.bet_size * fraction
            if policy is False:
                self.cumulative_short_raises += increment
                if self.cumulative_short_raises >= rules.bet_size:
                    self._count_cap_unit(rules.cumulative_short_all_ins, reason="cumulative_short_all_in_rule_unknown")
                    self.cumulative_short_raises = Decimal(0)
                return
        self._count_cap_unit(policy, reason="partial_all_in_rule_unknown")

    def _count_cap_unit(self, counts: bool | None, *, reason: str = "cap_accounting_rule_unknown") -> None:
        if counts is None:
            self.cap_accounting_unknown = True
            self.cap_accounting_reason = reason
            self.uncertain_cap_units += 1
        elif counts:
            self.full_bets_used += 1

    def _record_full_bet(self, counts: bool | None) -> None:
        self._count_cap_unit(counts)
        self._reset_short_raise_state()

    def _reset_short_raise_state(self) -> None:
        self.acted_since_full_raise.clear()
        self.cumulative_short_raises = Decimal(0)
        self.short_raise_events.clear()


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


def _valid_stud_completion_rules(rules: FixedLimitRules) -> bool:
    return rules.stud_bring_in is not None and Decimal(0) < rules.stud_bring_in < rules.bet_size


def _valid_rule_values(rules: FixedLimitRules) -> bool:
    fraction = rules.all_in_full_bet_fraction
    cap = rules.max_full_bets
    return (
        rules.bet_size > 0
        and (cap is None or (isinstance(cap, int) and not isinstance(cap, bool) and cap > 0))
        and (fraction is None or Decimal(0) < fraction <= Decimal(1))
        and _consistent_heads_up_policy(rules)
    )


def _consistent_heads_up_policy(rules: FixedLimitRules) -> bool:
    timing, uncapped = rules.heads_up_timing, rules.heads_up_uncapped
    if timing is None or uncapped in (None, "unspecified"):
        return True
    if uncapped is False:
        return timing == "never"
    return timing in {"hand_start", "round_start", "decision", "tournament_field", "table_2max"}


def _timeline_rules(
    street_index: int,
    source_index: int,
    sizes: Mapping[int, Decimal],
    cap: int | None,
    profiles: Mapping[int, FixedLimitRules] | None,
) -> FixedLimitRules:
    explicit = (profiles or {}).get(street_index)
    if explicit is None and source_index == 0:
        explicit = (profiles or {}).get(0)
    size = sizes.get(street_index)
    if size is None and source_index == 0:
        size = sizes.get(0)
    return explicit if explicit is not None else FixedLimitRules(Decimal(size) if size is not None else Decimal(0), cap)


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
        state = _start_timeline_street(state, source_index, street_index, bet_sizes_by_street, folded, all_in)
        rules = _timeline_rules(street_index, source_index, bet_sizes_by_street, max_full_bets, rules_by_street)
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
        return FixedLimitRound(state.stacks, {}, folded=folded, all_in=all_in, dealt_count=state.dealt_count)
    if source_index == 1:
        state.round_start_count = len(state.stacks.keys() - state.folded)
        state.round_start_with_chips = sum(
            chips > 0 and player not in state.folded and player not in state.all_in
            for player, chips in state.stacks.items()
        )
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
    amount_known = len(action) > 2 and _is_number(action[2])
    amount = Decimal(str(action[2])) if amount_known else Decimal(0)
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
    previous_stack = state.stacks[player]
    if not amount_known:
        _apply_unknown_post(state, player, kind, rules, _action_all_in(action))
        return
    state.apply(
        player,
        "post",
        amount,
        all_in=_action_all_in(action),
        live_post=live_amount > 0,
        live_amount=live_amount,
        rules=rules,
    )
    _record_known_post(state, player, kind, rules, previous_price, previous_stack - state.stacks[player], live_amount)


def _record_known_post(
    state: FixedLimitRound, player: str, kind: str, rules: FixedLimitRules,
    previous_price: Decimal, paid: Decimal, live_amount: Decimal,
) -> None:
    if kind in {"bring-in", "bring in", "bringin"} and player in state.all_in:
        # A short forced post does not lower the price for players behind when
        # the nominal bring-in is established by the room profile.
        if rules.stud_bring_in is not None and 0 < rules.stud_bring_in < rules.bet_size:
            state.live_price = max(state.live_price, rules.stud_bring_in)
    if kind in {"big blind", "both"} and player in state.all_in:
        # An all-in for less still sets the nominal price for the players behind,
        # while the poster stays committed only for the chips posted.
        state.live_price = max(state.live_price, rules.bet_size)
    actual_live = min(paid, live_amount)
    if kind in {"big blind", "both"}:
        state.nominal_big_blind = rules.bet_size if rules.bet_size > 0 else None
        if state.live_big_blind is not None:
            state.live_big_blind += actual_live
            state.short_big_blind = actual_live < rules.bet_size if rules.bet_size > 0 else None
    if kind in {"dead blind", "secondsb", "both"}:
        if state.dead_blind is not None:
            state.dead_blind += paid - actual_live
    # The opening level is one full bet however many players post it.
    if kind in {"big blind", "both"} and 0 < rules.bet_size and previous_price < rules.bet_size <= state.live_price:
        state._count_cap_unit(rules.blind_counts_toward_cap)


def _apply_unknown_post(
    state: FixedLimitRound, player: str, kind: str, rules: FixedLimitRules, all_in: bool
) -> None:
    state.forced_post_amount_unknown = True
    if all_in:
        state.all_in.add(player)
        state.stacks[player] = Decimal(0)
    if kind in {"dead blind", "secondsb", "both"}:
        state.dead_blind = None
    if kind in {"bring-in", "bring in", "bringin"}:
        state.bring_in_amount_unknown = True
        if rules.stud_bring_in is not None and 0 < rules.stud_bring_in < rules.bet_size:
            state.live_price = max(state.live_price, rules.stud_bring_in)
        return
    if kind not in {"big blind", "both"}:
        return
    state.nominal_big_blind = rules.bet_size if rules.bet_size > 0 else None
    state.live_big_blind = None
    state.short_big_blind = None
    if rules.bet_size <= 0:
        state.cap_accounting_unknown = True
        state.unbounded_cap_uncertainty = True
        state.cap_accounting_reason = "blind_price_unknown"
    elif state.live_price < rules.bet_size:
        state.live_price = rules.bet_size
        state._count_cap_unit(rules.blind_counts_toward_cap, reason="blind_post_amount_unknown")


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
        number = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return False
    return not isinstance(value, bool) and number.is_finite()


def _action_all_in(action: Sequence[object]) -> bool:
    return bool(action and isinstance(action[-1], bool) and action[-1])
