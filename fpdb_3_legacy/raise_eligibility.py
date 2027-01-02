"""Decision-level raise eligibility shared by derived stats calculators.

This is deliberately conservative: the legacy action tuple does not retain
the full betting ledger (live commitments and last full raise), so an all-in
raise is treated as reopening action only for players who have not acted since
the most recent non-all-in raise. Fixed-limit caps and pot-limit max sizing
are not inferred here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.decision_identity import SourceDecisionId, canonical_variant


@dataclass(frozen=True)
class RaiseEligibility:
    can_raise: bool
    reason: str


@dataclass(frozen=True)
class BettingAction:
    """Normalized contribution used by the incremental decision state.

    `amount_added` is chips moved by this action. `total_to` is the resulting
    street commitment when supplied by the parser. Forced posts must set
    `live_post` only when they count toward the current call price.
    """

    player: str
    kind: str
    amount_added: Decimal = Decimal(0)
    total_to: Decimal | None = None
    all_in: bool = False
    live_post: bool = False


@dataclass(frozen=True)
class DecisionPrices:
    to_call: Decimal
    last_faced_price: Decimal


@dataclass(frozen=True)
class DecisionActions:
    can_check: bool
    can_call: bool
    can_fold: bool
    can_raise: bool | None


@dataclass(frozen=True)
class BettingDecision:
    player: str
    pot_unopened: bool
    prices: DecisionPrices
    actions: DecisionActions
    responders: tuple[str, ...]
    reason: str
    unsupported_rules: tuple[str, ...]
    remaining_stack: Decimal = Decimal(0)
    live_price: Decimal = Decimal(0)
    street_commitment: Decimal = Decimal(0)
    last_full_raise: Decimal | None = None
    rule_provenance: str | None = None
    can_bet: bool | None = None
    can_complete: bool | None = None
    full_bets_used: int | None = None
    cap: int | None = None
    pot_before: Decimal | None = None
    dead_contribution: Decimal | None = None
    minimum_full_raise_to: Decimal | None = None
    maximum_raise_to: Decimal | None = None
    action_reopened: bool | None = None
    source_id: SourceDecisionId | None = None
    facing_seat: int | None = None
    facing_source_action: int | None = None
    reopening_policy: str | None = None
    rule_version: str = "1"

    @property
    def voluntary_entry_seen(self) -> bool:
        return not self.pot_unopened

    @property
    def to_call(self) -> Decimal:
        return self.prices.to_call

    @property
    def last_faced_price(self) -> Decimal:
        return self.prices.last_faced_price

    @property
    def can_check(self) -> bool:
        return self.actions.can_check

    @property
    def can_call(self) -> bool:
        return self.actions.can_call

    @property
    def can_fold(self) -> bool:
        return self.actions.can_fold

    @property
    def can_raise(self) -> bool | None:
        return self.actions.can_raise

    @property
    def can_call_all_in(self) -> bool:
        return self.can_call and self.remaining_stack <= self.to_call

    @property
    def can_full_raise(self) -> bool | None:
        if self.minimum_full_raise_to is None:
            return False
        return self.permits_raise_to(self.minimum_full_raise_to)

    @property
    def can_short_all_in_raise(self) -> bool | None:
        stack_to = self.street_commitment + self.remaining_stack
        if self.minimum_full_raise_to is None or stack_to >= self.minimum_full_raise_to:
            return False
        return self.permits_raise_to(stack_to)

    def permits_raise_to(self, amount: Decimal) -> bool | None:
        """Check a full raise or a short raise that uses the entire stack."""
        stack_to = self.street_commitment + self.remaining_stack
        if self.can_raise is False or amount <= self.live_price or amount > stack_to:
            return False
        if self.maximum_raise_to is not None and amount > self.maximum_raise_to:
            return False
        if self.minimum_full_raise_to is None or (amount < self.minimum_full_raise_to and amount != stack_to):
            return False
        return self.can_raise


@dataclass(frozen=True)
class HandDecisionTimeline:
    decisions: dict[tuple[str, int], BettingDecision] | None
    unsupported_reason: str | None = None
    participation_provenance: str | None = None


@dataclass
class _PlayerState:
    remaining: dict[str, Decimal]
    street_commitment: dict[str, Decimal]
    dead_contribution: dict[str, Decimal]
    last_faced_price: dict[str, Decimal]
    folded: set[str]
    all_in: set[str]


@dataclass
class _BettingRoundState:
    acted_since_full_raise: set[str]
    last_action_price: dict[str, Decimal]
    checked_without_wager: set[str] = field(default_factory=set)
    last_full_raise: Decimal = Decimal(0)
    cumulative_short_raises: Decimal = Decimal(0)
    live_price: Decimal = Decimal(0)
    voluntary_entry_seen: bool = False


@dataclass(frozen=True)
class PotLimitPolicy:
    """Explicit pot-limit sizing policy for callers with a verified action prefix.

    This policy is opt-in. The hand-history timeline does not select it for
    rooms or variants whose forced-post and pot rules have not been verified.
    """

    rule_id: str
    version: str
    source: str
    variant: str = "PLO4"

    def __post_init__(self) -> None:
        if not all(isinstance(value, str) and value.strip() for value in (self.rule_id, self.version, self.source)):
            raise ValueError("Pot-limit policy requires an identifier, version and source")
        if self.variant != "PLO4":
            raise ValueError("Pot-limit policy is restricted to PLO4")

    def maximum_raise_to(self, *, live_price: Decimal, pot_before: Decimal, to_call: Decimal) -> Decimal:
        """Return the pot-sized raise-to after calling the outstanding price."""
        return live_price + pot_before + to_call


def _verified_plo_game(hand: Any) -> bool:
    source = getattr(hand, "source_provenance", None)
    game = getattr(hand, "gametype", None)
    return all((
        source is not None,
        isinstance(game, dict),
        _native_plo_source(source),
        _standard_plo_game(game),
    ))


def _native_plo_source(source: Any) -> bool:
    from fpdb_3_legacy.hand_provenance import SourceKind

    return bool(source and source.resolved and source.kind == SourceKind.NATIVE
                and (source.room, source.text_format) in {
                    ("PokerStars.COM", "PokerStars"), ("GGPoker", "GGPoker"),
                })


def _standard_plo_game(game: Any) -> bool:
    return isinstance(game, dict) and all((
        game.get("type") == "ring", game.get("base") == "hold",
        game.get("category") == "omahahi", game.get("limitType") == "pl",
        not game.get("fast"), not game.get("homeGame"), game.get("mix") == "none", not game.get("split"),
    ))


def _standard_plo_posts(hand: Any) -> bool:
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or not _verified_plo_game(hand):
        return False
    streets = getattr(hand, "actionStreets", ())
    actions = getattr(hand, "actions", {})
    if not streets or not isinstance(actions, dict):
        return False
    posts = actions.get(streets[0], ())
    if len(posts) != 2 or any(not isinstance(post, (list, tuple)) or len(post) < 3 for post in posts):
        return False
    try:
        sb, bb = Decimal(str(game["sb"])), Decimal(str(game["bb"]))
        amounts = {str(post[1]).strip().lower(): Decimal(str(post[2])) for post in posts}
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return False
    valid_amounts = all((sb.is_finite(), bb.is_finite()))
    if not valid_amounts:
        return False
    valid_posts = all((0 < sb <= bb, amounts == {"small blind": sb, "big blind": bb},
                       posts[0][0] != posts[1][0], not any(_is_all_in(post) for post in posts)))
    return valid_posts


def resolve_pot_limit_policy(hand: Any) -> PotLimitPolicy | None:
    """Resolve ordinary, declared native cash PLO4 with standard blinds.

    The published pot-limit sizing rule covers the active pot, table bets and
    the call. Special posts and ambiguous blind amounts remain unsupported.
    GGPoker excludes antes from preflop pot sizing, so reject any common
    contributions instead of applying the standard calculation to those hands.
    Reopening is still evaluated with the unverified policy.
    """
    if not _standard_plo_posts(hand):
        return None
    if hand.source_provenance.room == "GGPoker":
        pot = getattr(hand, "pot", None)
        common = getattr(pot, "common", None)
        if not isinstance(common, dict) or any(common.values()) or getattr(pot, "stp", None) != 0:
            return None
        return PotLimitPolicy(
            "ggpoker-cash-plo4-standard-blinds", "1",
            "https://legal.ggpoker.com/poker-games/omaha/",
        )
    return PotLimitPolicy(
        "pokerstars-com-cash-plo4-standard-blinds", "1",
        "https://www.pokerstars.com/poker/games/omaha/",
    )


class PreActionBettingState:  # pylint: disable=too-many-instance-attributes
    """Incremental no-limit decision facts, evaluated before each action.

    This first state model handles live street contributions, dead posts,
    stacks, folds, all-ins and reopening. Fixed-limit caps, pot-limit sizing,
    side-pot eligibility, and site-specific completion rules remain explicitly
    unsupported and are never inferred from action tuples.
    """

    def __init__(
        self,
        stacks: dict[str, Decimal],
        live_posts: dict[str, Decimal] | None = None,
        minimum_raise: Decimal = Decimal(0),
        *,
        pot_limit_policy: PotLimitPolicy | None = None,
        betting_variant: str = "NLHE",
        reopening_policy: str = "cumulative_full_increment",
    ):
        if betting_variant not in {"NLHE", "PLO4"}:
            raise ValueError("Unsupported betting variant")
        if betting_variant == "PLO4" and pot_limit_policy is None:
            raise ValueError("PLO4 requires an explicit pot-limit policy")
        if pot_limit_policy is not None and betting_variant != pot_limit_policy.variant:
            raise ValueError("Pot-limit policy does not match the betting variant")
        if reopening_policy not in {"cumulative_full_increment", "individual_full_increment", "unverified"}:
            raise ValueError("Unsupported reopening policy")
        self.reopening_policy = reopening_policy
        self.pot_limit_policy = pot_limit_policy
        self.pot_carried = Decimal(0)
        self.minimum_raise = Decimal(minimum_raise)
        self._players = _PlayerState(
            remaining={player: Decimal(stack) for player, stack in stacks.items()},
            street_commitment={player: Decimal(0) for player in stacks},
            dead_contribution={player: Decimal(0) for player in stacks},
            last_faced_price={player: Decimal(0) for player in stacks},
            folded=set(),
            all_in={player for player, stack in stacks.items() if Decimal(stack) == 0},
        )
        self._round = _BettingRoundState(acted_since_full_raise=set(), last_action_price={})
        self.last_full_raise = self.minimum_raise
        posts = live_posts or {}
        for player, amount in posts.items():
            self._post(player, Decimal(amount), live=True)
        if posts:
            self.last_full_raise = max(self.minimum_raise, *(Decimal(amount) for amount in posts.values()))

    @property
    def remaining(self) -> dict[str, Decimal]:
        return self._players.remaining

    @property
    def street_commitment(self) -> dict[str, Decimal]:
        return self._players.street_commitment

    @street_commitment.setter
    def street_commitment(self, value: dict[str, Decimal]) -> None:
        self._players.street_commitment = value

    @property
    def dead_contribution(self) -> dict[str, Decimal]:
        return self._players.dead_contribution

    @property
    def last_faced_price(self) -> dict[str, Decimal]:
        return self._players.last_faced_price

    @last_faced_price.setter
    def last_faced_price(self, value: dict[str, Decimal]) -> None:
        self._players.last_faced_price = value

    @property
    def folded(self) -> set[str]:
        return self._players.folded

    @property
    def all_in(self) -> set[str]:
        return self._players.all_in

    @property
    def acted_since_full_raise(self) -> set[str]:
        return self._round.acted_since_full_raise

    @property
    def last_action_price(self) -> dict[str, Decimal]:
        return self._round.last_action_price

    @property
    def last_full_raise(self) -> Decimal:
        return self._round.last_full_raise

    @last_full_raise.setter
    def last_full_raise(self, value: Decimal) -> None:
        self._round.last_full_raise = value

    @property
    def cumulative_short_raises(self) -> Decimal:
        return self._round.cumulative_short_raises

    @cumulative_short_raises.setter
    def cumulative_short_raises(self, value: Decimal) -> None:
        self._round.cumulative_short_raises = value

    @property
    def live_price(self) -> Decimal:
        return self._round.live_price

    @live_price.setter
    def live_price(self, value: Decimal) -> None:
        self._round.live_price = value

    @property
    def voluntary_entry_seen(self) -> bool:
        return self._round.voluntary_entry_seen

    @voluntary_entry_seen.setter
    def voluntary_entry_seen(self, value: bool) -> None:
        self._round.voluntary_entry_seen = value

    def _post(self, player: str, amount: Decimal, *, live: bool) -> None:
        paid = min(max(amount, Decimal(0)), self.remaining[player])
        self.remaining[player] -= paid
        if live:
            self.street_commitment[player] += paid
            self.live_price = max(self.live_price, self.street_commitment[player])
        else:
            self.dead_contribution[player] += paid
        if self.remaining[player] == 0:
            self.all_in.add(player)

    def decision(self, player: str) -> BettingDecision:
        due = max(Decimal(0), self.live_price - self.street_commitment[player])
        pot_before = self.pot_carried + sum(self.street_commitment.values()) + sum(self.dead_contribution.values())
        minimum_full_raise_to = self.live_price + self.last_full_raise
        maximum_raise_to = None
        if self.pot_limit_policy is not None:
            maximum_raise_to = min(
                self.street_commitment[player] + self.remaining[player],
                self.pot_limit_policy.maximum_raise_to(live_price=self.live_price, pot_before=pot_before, to_call=due),
            )
        responders = tuple(
            sorted(
                other
                for other in self.remaining
                if other != player
                and other not in self.folded
                and other not in self.all_in
                # Chips that cannot cover the existing price cannot respond
                # to any additional wager. Such a player may still call for
                # less, but cannot create a side pot with the actor.
                and self.street_commitment[other] + self.remaining[other] > self.live_price
            )
        )
        can_act = player not in self.folded and player not in self.all_in
        last_action_price = self.last_action_price.get(player)
        if player in self._round.checked_without_wager or last_action_price is None:
            reopened: bool | None = True
        elif self.live_price - last_action_price < self.last_full_raise:
            reopened = False
        elif self.reopening_policy == "unverified":
            reopened = None
        else:
            reopened = self.reopening_policy == "cumulative_full_increment"
        raise_possible = (
            can_act
            and bool(responders)
            and self.remaining[player] > due
            and (maximum_raise_to is None or maximum_raise_to > self.live_price)
            and (
                maximum_raise_to is None
                or maximum_raise_to >= minimum_full_raise_to
                or maximum_raise_to == self.street_commitment[player] + self.remaining[player]
            )
        )
        can_raise = reopened if raise_possible else False
        reason = (
            "actor_cannot_act"
            if not can_act
            else "no_responsive_opponent"
            if not responders
            else "unknown_reopening_policy"
            if reopened is None and raise_possible
            else "action_not_reopened"
            if reopened is False
            else "raise_open"
            if can_raise
            else "pot_limit_cannot_raise"
            if maximum_raise_to is not None and self.remaining[player] > due
            else "stack_cannot_raise"
        )
        return BettingDecision(
            player=player,
            pot_unopened=not self.voluntary_entry_seen,
            prices=DecisionPrices(due, self.last_faced_price[player]),
            actions=DecisionActions(
                can_check=can_act and due == 0,
                can_call=can_act and due > 0 and self.remaining[player] > 0,
                can_fold=can_act and due > 0,
                can_raise=can_raise,
            ),
            responders=responders,
            reason=reason,
            unsupported_rules=(
                ("fixed_limit_caps", "pot_limit_sizing", "side_pot_eligibility")
                if self.pot_limit_policy is None
                else ("fixed_limit_caps", "side_pot_eligibility")
            )
            + (("cumulative_reopening_policy",) if reopened is None else ()),
            remaining_stack=self.remaining[player],
            live_price=self.live_price,
            street_commitment=self.street_commitment[player],
            last_full_raise=self.last_full_raise,
            rule_provenance=(
                "PreActionBettingState:no-limit-action-tuples"
                if self.pot_limit_policy is None
                else f"{self.pot_limit_policy.rule_id}:{self.pot_limit_policy.version} ({self.pot_limit_policy.source})"
            ),
            pot_before=pot_before,
            dead_contribution=self.dead_contribution[player],
            minimum_full_raise_to=minimum_full_raise_to,
            maximum_raise_to=maximum_raise_to,
            action_reopened=reopened,
            reopening_policy=self.reopening_policy,
        )

    def next_street(self) -> None:
        """Reset street-local price while carrying folds and all-ins forward."""
        self.pot_carried += sum(self.street_commitment.values())
        self.street_commitment = {player: Decimal(0) for player in self.remaining}
        self.last_faced_price = {player: Decimal(0) for player in self.remaining}
        self.live_price = Decimal(0)
        self.last_full_raise = self.minimum_raise
        self.cumulative_short_raises = Decimal(0)
        self.acted_since_full_raise.clear()
        self.last_action_price.clear()
        self._round.checked_without_wager.clear()

    def _apply_check(self, player: str) -> None:
        self.last_faced_price[player] = self.live_price
        if self.live_price == self.street_commitment[player]:
            self._round.checked_without_wager.add(player)

    def _apply_fold(self, player: str) -> None:
        self.last_faced_price[player] = self.live_price
        self.folded.add(player)
        self._round.checked_without_wager.discard(player)
        self.acted_since_full_raise.add(player)
        self.last_action_price[player] = self.live_price

    def _apply_post_action(self, action: BettingAction) -> None:
        self._post(action.player, action.amount_added, live=action.live_post)

    def apply(self, action: BettingAction) -> None:
        player = action.player
        kind = action.kind.lower()
        if kind in {"fold", "folds"}:
            self._apply_fold(player)
            return
        if kind in {"check", "checks"}:
            self._apply_check(player)
            return
        if kind in {"post", "posts"}:
            self._apply_post_action(action)
            return
        self.voluntary_entry_seen = self.voluntary_entry_seen or kind in {
            "call",
            "calls",
            "bet",
            "bets",
            "raise",
            "raises",
            "complete",
            "completes",
        }
        amount = max(Decimal(0), action.amount_added)
        self.last_faced_price[player] = self.live_price
        self._round.checked_without_wager.discard(player)
        paid = min(amount, self.remaining[player])
        self.remaining[player] -= paid
        effective_all_in = action.all_in or self.remaining[player] == 0
        if effective_all_in:
            self.all_in.add(player)
        if kind in {"bet", "bets", "raise", "raises", "complete", "completes"}:
            prior_price = self.live_price
            total = action.total_to if action.total_to is not None else self.street_commitment[player] + paid
            increment = max(Decimal(0), total - prior_price)
            self.street_commitment[player] = total
            self.live_price = max(prior_price, total)
            if not effective_all_in or increment >= self.last_full_raise:
                self.acted_since_full_raise.clear()
                self.last_action_price.clear()
                if increment > 0:
                    self.last_full_raise = increment
                self.cumulative_short_raises = Decimal(0)
            else:
                self.cumulative_short_raises += increment
                if (
                    self.reopening_policy == "cumulative_full_increment"
                    and self.last_full_raise
                    and self.cumulative_short_raises >= self.last_full_raise
                ):
                    self.acted_since_full_raise.clear()
                    self.cumulative_short_raises = Decimal(0)
        elif kind in {"call", "calls"}:
            self.street_commitment[player] = min(self.live_price, self.street_commitment[player] + paid)
        self.acted_since_full_raise.add(player)
        self.last_action_price[player] = self.live_price


def _is_all_in(action: Sequence[Any]) -> bool:
    return len(action) >= 4 and isinstance(action[-1], bool) and action[-1]


def _raise_size(action: Sequence[Any]) -> Decimal | None:
    if len(action) <= 2 or action[1] not in {"raises", "bets", "completes"}:
        return None
    try:
        # Parser tuples store the amount added at index 2. For a raise tuple
        # this is the raise increment; for an opening bet it seeds the minimum
        # full raise increment on the street.
        return Decimal(str(action[2]))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _is_short_all_in(action: Sequence[Any], last_full_raise: Decimal | None) -> bool:
    if not _is_all_in(action) or last_full_raise is None or action[1] not in {"bets", "raises"}:
        return False
    size = _raise_size(action)
    return size is None or size < last_full_raise


def _record_action(
    action: Sequence[Any],
    folded: set[str],
    all_in: set[str],
    acted: set[str],
    last_action_prices: dict[str, Decimal],
    checked_without_wager: set[str],
    live_price: Decimal,
    last_full_raise: Decimal | None,
    cumulative_short_raises: Decimal,
) -> tuple[Decimal, Decimal | None, Decimal]:
    if len(action) < 2:
        return live_price, last_full_raise, cumulative_short_raises
    player, word = str(action[0]), action[1]
    _update_action_status(action, player, word, folded, all_in, checked_without_wager)
    if word in {"raises", "bets", "completes"}:
        raise_size = _raise_size(action)
        try:
            total = Decimal(str(action[3])) if len(action) > 3 and action[3] is not None else None
        except (InvalidOperation, TypeError, ValueError):
            total = None
        live_price = total if total is not None else live_price + (raise_size or Decimal(0))
        if _is_short_all_in(action, last_full_raise):
            cumulative_short_raises += raise_size or Decimal(0)
            # Several short all-ins can cumulatively reopen action. Keep the
            # full-raise threshold unchanged for the next reopening cycle.
            if last_full_raise is not None and cumulative_short_raises >= last_full_raise:
                acted.clear()
                cumulative_short_raises = Decimal(0)
        else:
            acted.clear()
            last_action_prices.clear()
            if raise_size is not None:
                last_full_raise = raise_size
            cumulative_short_raises = Decimal(0)
        acted.add(player)
    elif word in {"calls", "checks", "folds"}:
        acted.add(player)
    last_action_prices[player] = live_price
    return live_price, last_full_raise, cumulative_short_raises


def _update_action_status(
    action: Sequence[Any],
    player: str,
    word: str,
    folded: set[str],
    all_in: set[str],
    checked_without_wager: set[str],
) -> None:
    if word in {"folds", "fold"}:
        folded.add(player)
    if word in {"checks", "check"}:
        checked_without_wager.add(player)
    else:
        checked_without_wager.discard(player)
    if _is_all_in(action):
        all_in.add(player)


def _decision_reason(
    actor: str,
    folded: set[str],
    all_in: set[str],
    responders: set[str],
    last_action_prices: dict[str, Decimal],
    checked_without_wager: set[str],
    live_price: Decimal,
    last_full_raise: Decimal | None,
) -> str:
    if actor in folded or actor in all_in:
        return "actor_cannot_act"
    if not responders:
        return "no_responsive_opponent"
    if actor in checked_without_wager:
        return "raise_open"
    last_action_price = last_action_prices.get(actor)
    if last_action_price is not None and last_full_raise is not None:
        if live_price - last_action_price < last_full_raise:
            return "action_not_reopened"
    return "raise_open"


def classify_raise_eligibility(
    actions: Sequence[Sequence[Any]],
    actor: str,
    players: Sequence[str] = (),
    *,
    initial_full_raise: Decimal | None = None,
    initial_live_price: Decimal | None = None,
) -> RaiseEligibility:
    """Classify a raise option immediately before the action by ``actor``.

    The sequence includes actions before the decision only. Folded and all-in
    opponents cannot respond. A player who has acted after the latest full
    raise cannot raise over a short all-in raise.
    """
    folded: set[str] = set()
    all_in: set[str] = set()
    acted_since_full_raise: set[str] = set()
    last_action_prices: dict[str, Decimal] = {}
    checked_without_wager: set[str] = set()
    # Preflop Hold'em/Omaha callers seed this with the big blind. Without that
    # baseline, a first short all-in opening raise is mistaken for a full raise.
    last_full_raise = initial_full_raise
    cumulative_short_raises = Decimal(0)
    live_price = initial_full_raise if initial_live_price is None else initial_live_price
    live_price = live_price or Decimal(0)
    for action in actions:
        live_price, last_full_raise, cumulative_short_raises = _record_action(
            action,
            folded,
            all_in,
            acted_since_full_raise,
            last_action_prices,
            checked_without_wager,
            live_price,
            last_full_raise,
            cumulative_short_raises,
        )
    responders = set(players) or {str(action[0]) for action in actions if len(action) >= 2}
    responders.difference_update(folded | all_in | {actor})
    reason = _decision_reason(
        actor,
        folded,
        all_in,
        responders,
        last_action_prices,
        checked_without_wager,
        live_price,
        last_full_raise,
    )
    return RaiseEligibility(reason == "raise_open", reason)


def _action_amount(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _normalize_hand_action(action: Sequence[Any]) -> BettingAction | None:
    """Normalize a parsed Hand action tuple without consulting storage."""
    if len(action) < 2:
        return None
    player, kind = str(action[0]), str(action[1]).lower()
    if kind in {"fold", "folds", "check", "checks"}:
        return BettingAction(player, kind)
    if kind in {"calls", "call", "bets", "bet"}:
        amount = _action_amount(action[2]) if len(action) >= 3 else None
        return (
            BettingAction(player, kind, amount_added=amount, all_in=_is_all_in(action)) if amount is not None else None
        )
    if kind in {"raises", "raise", "completes", "complete"}:
        return _normalize_raise_action(action, player, kind)
    return None


def _normalize_raise_action(action: Sequence[Any], player: str, kind: str) -> BettingAction | None:
    if len(action) >= 6:
        raise_by = _action_amount(action[2])
        total_to = _action_amount(action[3])
        called = _action_amount(action[4])
        if raise_by is None or total_to is None or called is None:
            return None
        return BettingAction(
            player,
            kind,
            amount_added=raise_by + called,
            total_to=total_to,
            all_in=_is_all_in(action),
        )
    if len(action) < 3:
        return None
    amount = _action_amount(action[2])
    if amount is None:
        return None
    # Some parser paths store a four-element all-in tuple with only the chips
    # added and no total-to value.
    return BettingAction(player, kind, amount_added=amount, all_in=_is_all_in(action))


def _source_players(hand: Any) -> Sequence[Sequence[Any]]:
    """Prefer the seats recorded at parse time over end-of-hand cleanup."""
    return getattr(hand, "_source_seats", ()) or getattr(hand, "players", ()) or ()


def _starting_stacks(hand: Any, *, allow_plo4: bool = False) -> tuple[dict[str, Decimal], Decimal] | None:
    gametype = getattr(hand, "gametype", None)
    players = _source_players(hand)
    if not isinstance(gametype, dict) or gametype.get("base") != "hold":
        return None
    if gametype.get("limitType") != "nl" and not (
        allow_plo4 and canonical_variant(gametype.get("category", ""), gametype.get("limitType", "")) == "PLO4"
    ):
        return None
    if not players:
        return None
    try:
        stacks = {str(player[1]): Decimal(str(player[2]).replace(",", "")) for player in players}
        big_blind = Decimal(str(gametype["bb"]))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    if not stacks or big_blind <= 0:
        return None
    return stacks, big_blind


def _player_names(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {str(player) for player in value}
    if isinstance(value, (set, list, tuple)):
        return {str(player) for player in value}
    return set()


def _forced_post_actions(action: Sequence[Any], players: set[str]) -> tuple[BettingAction, ...] | None:
    if len(action) < 3:
        return None
    player, raw_kind = str(action[0]), str(action[1]).strip().lower()
    amount = _action_amount(action[2])
    if player not in players or amount is None or amount < 0:
        return None
    all_in = _is_all_in(action)
    if "ante" in raw_kind or raw_kind in {"secondsb", "dead blind", "dead small blind"}:
        return (BettingAction(player, "post", amount, all_in=all_in),)
    if raw_kind in {"small blind", "sb", "big blind", "bb", "straddle", "button blind"}:
        return (BettingAction(player, "post", amount, all_in=all_in, live_post=True),)
    # The legacy `both` tuple does not encode the split between the live big
    # blind and dead small blind. Do not guess from the total.
    return None


def _initialize_hand_state(
    actions_by_street: dict[str, Sequence[Sequence[Any]]],
    blind_street: str,
    stacks: dict[str, Decimal],
    big_blind: Decimal,
    net_antes: dict[str, Decimal] | None = None,
    *,
    reopening_policy: str = "cumulative_full_increment",
    folded_posts: set[str] | None = None,
    pot_limit_policy: PotLimitPolicy | None = None,
    forced_blind_splits: dict[int, tuple[Decimal, Decimal]] | None = None,
) -> PreActionBettingState | None:
    state = PreActionBettingState(
        stacks, minimum_raise=big_blind, reopening_policy=reopening_policy,
        betting_variant="PLO4" if pot_limit_policy is not None else "NLHE",
        pot_limit_policy=pot_limit_policy,
    )
    player_names = set(stacks)
    remaining_antes = dict(net_antes) if net_antes is not None else {}
    for index, action in enumerate(actions_by_street.get(blind_street, ())):
        if len(action) >= 2 and str(action[1]).strip().lower() == "straddle":
            return None
        split = (forced_blind_splits or {}).get(index)
        forced_posts: tuple[BettingAction, ...] | None
        if len(action) >= 3 and str(action[1]).strip().lower() == "both" and split is not None:
            player = str(action[0])
            live, dead = split
            if (player not in player_names or live < 0 or dead < 0
                    or live + dead != _action_amount(action[2]) or live > big_blind):
                return None
            forced_posts = (
                BettingAction(player, "post", dead),
                BettingAction(player, "post", live, all_in=_is_all_in(action), live_post=True),
            )
        else:
            forced_posts = _forced_post_actions(action, player_names)
        if forced_posts is None:
            return None
        for forced_post in forced_posts:
            if str(action[1]).strip().lower() == "ante" and forced_post.player in remaining_antes:
                # Full Tilt records the original ante in the action stream but
                # returns an uncovered part before dealing. Pot.antes retains
                # the net amount after that return.
                net = remaining_antes[forced_post.player]
                if net < 0:
                    return None
                amount = min(forced_post.amount_added, net)
                remaining_antes[forced_post.player] -= amount
                forced_post = BettingAction(forced_post.player, "post", amount)
            state.apply(forced_post)
    for player in sorted(folded_posts or ()):
        state.apply(BettingAction(player, "fold"))
    # A short all-in big blind still sets the nominal price and minimum raise.
    # The chips posted are capped by the blind poster's stack, but the amount
    # to call is not reduced for players who can still act.
    state.live_price = max(state.live_price, big_blind)
    state.last_full_raise = big_blind
    return state


def _source_id(
    context: tuple[str, str, str, dict[str, int]] | None, street: str, player: str, action: int
) -> SourceDecisionId | None:
    canonical_street = str(street).strip().lower()
    if context is None or canonical_street not in {"preflop", "flop", "turn", "river"}:
        return None
    room, hand_id, variant, seats = context
    if player not in seats:
        return None
    return SourceDecisionId(room, hand_id, variant, seats[player], canonical_street, action)


def _initial_facing_source(
    actions: Sequence[Sequence[Any]], players: set[str], live_price: Decimal
) -> tuple[str | None, int | None]:
    highest_post = Decimal(0)
    facing_actor = None
    facing_action = None
    nominal_blinds: list[tuple[str, int]] = []
    for action_no, raw_action in enumerate(actions, 1):
        for post in _forced_post_actions(raw_action, players) or ():
            if post.live_post and post.amount_added > 0 and str(raw_action[1]).strip().lower() in {"big blind", "bb"}:
                nominal_blinds.append((post.player, action_no))
            if post.live_post and post.amount_added > highest_post:
                highest_post = post.amount_added
                if highest_post == live_price:
                    facing_actor, facing_action = post.player, action_no
    if facing_actor is None and len(nominal_blinds) == 1:
        facing_actor, facing_action = nominal_blinds[0]
    return facing_actor, facing_action


def _valid_pot_limit_action(
    state: PreActionBettingState, action: BettingAction, decision: BettingDecision
) -> bool:
    if state.pot_limit_policy is None:
        return True
    if action.kind in {"check", "checks"}:
        return decision.can_check
    if action.kind in {"call", "calls"}:
        return (
            decision.can_call and action.amount_added.is_finite()
            and action.amount_added == min(decision.to_call, decision.remaining_stack)
        )
    if action.kind not in {"bet", "bets", "raise", "raises", "complete", "completes"}:
        return True
    total = action.total_to
    if total is None:
        total = state.street_commitment[action.player] + action.amount_added
    # An observed wager cannot establish its own legality.
    return decision.permits_raise_to(total) is not False


def _collect_hand_decisions(
    state: PreActionBettingState,
    streets: Sequence[str],
    actions_by_street: dict[str, Sequence[Sequence[Any]]],
    players: set[str],
    source_context: tuple[str, str, str, dict[str, int]] | None = None,
) -> dict[tuple[str, int], BettingDecision] | None:
    timeline: dict[tuple[str, int], BettingDecision] = {}
    source_action = 0
    facing_actor: str | None = None
    facing_action: int | None = None
    for street_index, street in enumerate(streets):
        if street_index == 0:
            posts = actions_by_street.get(street, ())
            source_action = len(posts)
            facing_actor, facing_action = _initial_facing_source(posts, set(state.remaining), state.live_price)
            continue
        if street_index > 1:
            state.next_street()
            facing_actor, facing_action = None, None
        for action_index, raw_action in enumerate(actions_by_street.get(street, ())):
            source_action += 1
            normalized = _normalize_hand_action(raw_action)
            if normalized is None:
                return None
            if normalized.player not in players:
                if (normalized.player in state.folded and normalized.player in state.remaining
                        and normalized.kind in {"fold", "folds"}):
                    # An explicitly sitting-out seat can have an automatic fold.
                    continue
                return None
            decision = state.decision(normalized.player)
            source_id = _source_id(source_context, street, normalized.player, source_action)
            facing_seat = source_context[3].get(facing_actor) if source_context and facing_actor else None
            timeline[(street, action_index)] = replace(
                decision,
                source_id=source_id,
                facing_seat=facing_seat if decision.to_call > 0 else None,
                facing_source_action=facing_action if decision.to_call > 0 and facing_seat is not None else None,
            )
            if not _valid_pot_limit_action(state, normalized, decision):
                return None
            previous_price = state.live_price
            state.apply(normalized)
            if state.live_price > previous_price:
                facing_actor, facing_action = normalized.player, source_action
    return timeline


def _decision_source_context(hand: Any) -> tuple[str, str, str, dict[str, int]] | None:
    """Return only source identifiers that can be traced to the parsed hand."""
    room = getattr(hand, "sitename", None)
    hand_id = getattr(hand, "handid", None)
    gametype = getattr(hand, "gametype", None)
    variant = canonical_variant(gametype.get("category", ""), gametype.get("limitType", "")) if isinstance(gametype, dict) else None
    if not isinstance(room, str) or not room.strip() or not isinstance(variant, str) or not variant.strip():
        return None
    if not isinstance(hand_id, (str, int)) or isinstance(hand_id, bool) or str(hand_id) in {"", "0"}:
        return None
    seats: dict[str, int] = {}
    used_seats: set[int] = set()
    source_seats = getattr(hand, "_source_seats", ())
    if not source_seats:
        return None
    verified = getattr(hand, "_verified_source_seats", None)
    for player in source_seats:
        if len(player) < 2:
            return None
        seat, name = player[0], str(player[1])
        if verified is not None:
            seat = verified.get(name)
            if seat is None:
                continue
        if not isinstance(seat, int) or isinstance(seat, bool) or seat <= 0 or seat in used_seats or name in seats:
            return None
        seats[name] = seat
        used_seats.add(seat)
    return (room, str(hand_id), variant, seats) if seats else None


def _hand_timeline_context(
    hand: Any,
    *,
    reopening_policy: str,
    pot_limit_policy: PotLimitPolicy | None = None,
) -> tuple[PreActionBettingState | None, Sequence[str], dict[str, Sequence[Sequence[Any]]], set[str], str | None]:
    gametype = getattr(hand, "gametype", None)
    actions_by_street = getattr(hand, "actions", None)
    streets = getattr(hand, "actionStreets", None)
    state: PreActionBettingState | None = None
    players: set[str] = set()
    unsupported_reason = None

    is_nlhe = isinstance(gametype, dict) and gametype.get("base") == "hold" and gametype.get("limitType") == "nl"
    is_plo4 = (
        isinstance(gametype, dict) and gametype.get("base") == "hold"
        and canonical_variant(gametype.get("category", ""), gametype.get("limitType", "")) == "PLO4"
    )
    if not ((is_nlhe and pot_limit_policy is None) or (is_plo4 and pot_limit_policy is not None)):
        unsupported_reason = "unsupported_betting_structure"
    elif not _source_players(hand):
        unsupported_reason = "missing_starting_stacks"
    else:
        initial = _starting_stacks(hand, allow_plo4=pot_limit_policy is not None)
        if initial is None or not isinstance(actions_by_street, dict) or not streets:
            unsupported_reason = "invalid_hand_state"
        else:
            stacks, big_blind = initial
            source_seats = getattr(hand, "_source_seats", ())
            if source_seats:
                # The parser recorded these facts when adding each seat.
                inactive: set[str] = getattr(hand, "_source_inactive_players", set())
                participating = {str(seat[1]) for seat in source_seats if not seat[3] and seat[1] not in inactive}
            else:
                # Legacy callers may supply a hand-like object without source
                # seats. Preserve their historical behaviour, but the timeline
                # is marked unverified and has no certifiable source IDs.
                sitout = _player_names(getattr(hand, "sitout", None))
                action_players = {
                    str(action[0]) for actions in actions_by_street.values() for action in actions if len(action) >= 2
                }
                participating = (
                    (set(stacks) - sitout)
                    | action_players
                    | _player_names(getattr(hand, "dealt", None))
                    | _player_names(getattr(hand, "collectees", None))
                    | _player_names(getattr(hand, "shown", None))
                )
            blind_actions = actions_by_street.get(streets[0], ())
            # Sitting-out seats can still contribute forced tournament posts.
            # Include only seats with a recorded post, then mark them folded.
            posted = {str(action[0]) for action in blind_actions if len(action) >= 3}
            forced_only = (posted & set(stacks)) - participating
            forced_only -= getattr(hand, "_source_inactive_players", set())
            stacks = {player: stack for player, stack in stacks.items() if player in participating | forced_only}
            players = set(stacks) - forced_only
            if not players:
                unsupported_reason = "no_participating_players"
            elif any(len(action) >= 2 and str(action[1]).strip().lower() == "straddle" for action in blind_actions):
                unsupported_reason = "unsupported_straddle_rules"
            else:
                pot = getattr(hand, "pot", None)
                net_antes = getattr(pot, "antes", None)
                state = _initialize_hand_state(
                    actions_by_street,
                    streets[0],
                    stacks,
                    big_blind,
                    net_antes if isinstance(net_antes, dict) else None,
                    reopening_policy=reopening_policy,
                    folded_posts=forced_only,
                    pot_limit_policy=pot_limit_policy,
                    forced_blind_splits=getattr(hand, "_forced_blind_splits", None),
                )
                if state is None:
                    unsupported_reason = "unsupported_forced_post"

    return state, streets or (), actions_by_street or {}, players, unsupported_reason


def hand_decision_timeline(
    hand: Any, *, reopening_policy: str | None = None, pot_limit_policy: PotLimitPolicy | None = None
) -> HandDecisionTimeline:
    """Build pre-action decisions for NLHE or explicitly authorized PLO4 rules.

    The timeline is reconstructed entirely from the already parsed Hand: player
    starting stacks, forced posts and ordered action tuples. It performs no DB
    reads. Other betting structures and ambiguous forced-post encodings return
    an explicit ``unsupported_reason`` so callers can retain their existing
    handling without claiming that this state model covered them.
    """
    # No room-specific cumulative-reopening rule has been established here.
    # Decisions on which the policies disagree remain unknown by default.
    policy = "unverified" if reopening_policy is None else reopening_policy
    state, streets, actions_by_street, players, unsupported_reason = _hand_timeline_context(
        hand, reopening_policy=policy, pot_limit_policy=pot_limit_policy
    )
    if unsupported_reason is not None or state is None:
        return HandDecisionTimeline(None, unsupported_reason or "invalid_hand_state")
    timeline = _collect_hand_decisions(state, streets, actions_by_street, players, _decision_source_context(hand))
    provenance = "source_seats" if getattr(hand, "_source_seats", ()) else "legacy_unverified"
    verified = getattr(hand, "_verified_source_seats", None)
    if verified is not None and any(seat is None for seat in verified.values()):
        provenance = "partial_source_seats"
    return HandDecisionTimeline(timeline, None if timeline is not None else "unsupported_action_tuple", provenance)
