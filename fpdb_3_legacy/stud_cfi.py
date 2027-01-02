"""Decision-level Study completion opportunity classifier (#1501).

This module deliberately returns hand-local observations rather than touching
legacy position/steal counters. It handles the first-in window on third street;
door-rank conditioning and full HUD aggregation are separate consumers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .fixed_limit_eligibility import FixedLimitDecision


@dataclass(frozen=True)
class StudBringInPolicy:
    """Room-specific order, from lowest to highest, with an optional suit tiebreak."""

    variant: str
    ranks: str
    lowest_posts: bool
    suits: str | None
    provenance: str
    skip_ante_all_in: bool = False


def stud_bring_in_policy(room: str, variant: str) -> StudBringInPolicy | None:
    """Return rules for the explicitly identified room, with public source links."""
    if room != "PokerStars.COM":
        return None
    sources = {
        "studhi": "https://www.pokerstars.com/poker/games/stud/",
        "studhilo": "https://www.pokerstars.com/poker/games/stud/high-low/",
        "razz": "https://www.pokerstars.com/poker/games/razz/",
    }
    if variant not in sources:
        return None
    razz = variant == "razz"
    return StudBringInPolicy(
        variant, "A23456789TJQK" if razz else "23456789TJQKA",
        not razz, "CDHS", sources[variant], skip_ante_all_in=True,
    )


@dataclass(frozen=True)
class StudBringInAudit:
    observed: str
    expected: str | None
    matches: bool | None
    reason: str
    provenance: str | None


def _valid_bring_in_policy(policy: StudBringInPolicy | None) -> bool:
    if policy is None or policy.variant not in {"studhi", "studhilo", "razz"}:
        return False
    if not policy.provenance.strip() or not isinstance(policy.lowest_posts, bool):
        return False
    if len(policy.ranks) != 13 or set(policy.ranks) != set("23456789TJQKA"):
        return False
    return policy.suits is None or (len(policy.suits) == 4 and set(policy.suits) == set("CDHS"))


def _parse_doors(doors: Mapping[str, str | None], ranks: str) -> tuple[dict, str | None]:
    parsed = {}
    for player, raw in doors.items():
        card = (raw or "").strip().upper()
        suit = card[-1:] if card[-1:] in tuple("CDHS") else None
        rank = card[:-1] if suit else card
        rank = "T" if rank == "10" else rank
        if rank not in ranks or len(rank) != 1:
            return {}, "door_unknown"
        parsed[player] = (rank, suit)
    known_cards = [(rank, suit) for rank, suit in parsed.values() if suit is not None]
    return parsed, "duplicate_door" if len(set(known_cards)) != len(known_cards) else None


def _after_antes(expected, parsed, ante_all_in, clockwise_order):
    """Resolve the documented clockwise exception using explicit ante evidence."""
    if ante_all_in is None or not isinstance(ante_all_in.get(expected), bool):
        return None, "ante_status_unknown"
    if not ante_all_in[expected]:
        return expected, None
    order = tuple(clockwise_order or ())
    if len(order) != len(parsed) or set(order) != set(parsed):
        return None, "seat_order_unknown"
    start = order.index(expected)
    for offset in range(1, len(order)):
        player = order[(start + offset) % len(order)]
        if not isinstance(ante_all_in.get(player), bool):
            return None, "ante_status_unknown"
        if not ante_all_in[player]:
            return player, None
    return None, "no_eligible_poster"


def audit_stud_bring_in(
    doors: Mapping[str, str | None], observed: str, policy: StudBringInPolicy | None,
    *, ante_all_in: Mapping[str, bool] | None = None, clockwise_order: Sequence[str] | None = None,
) -> StudBringInAudit:
    """Check a recorded bring-in against public doors and an explicitly supplied policy."""
    provenance = policy.provenance if policy else None

    def unknown(reason: str) -> StudBringInAudit:
        return StudBringInAudit(observed, None, None, reason, provenance)

    if policy is None or not _valid_bring_in_policy(policy):
        return unknown("bring_in_policy_unknown")
    parsed, error = _parse_doors(doors, policy.ranks)
    if error:
        return unknown(error)
    if not parsed or observed not in parsed:
        return unknown("poster_unknown")
    select = min if policy.lowest_posts else max
    best_rank = select(policy.ranks.index(rank) for rank, _ in parsed.values())
    candidates = [player for player, (rank, _) in parsed.items() if policy.ranks.index(rank) == best_rank]
    if len(candidates) > 1:
        if policy.suits is None or any(parsed[player][1] is None for player in candidates):
            return unknown("suit_tiebreak_unknown")
        suit_scores = {player: policy.suits.index(parsed[player][1]) for player in candidates}
        best_suit = select(suit_scores.values())
        candidates = [player for player in candidates if suit_scores[player] == best_suit]
    if len(candidates) != 1:
        return unknown("duplicate_door")
    expected = candidates[0]
    if policy.skip_ante_all_in:
        expected, error = _after_antes(expected, parsed, ante_all_in, clockwise_order)
        if error:
            return unknown(error)
    return StudBringInAudit(observed, expected, observed == expected, "door_order_verified", provenance)


def _wager_target(raw: Sequence[Any]) -> Decimal | None:
    if len(raw) < 4 or raw[3] is None or isinstance(raw[3], bool):
        return None
    try:
        return Decimal(str(raw[3]))
    except InvalidOperation:
        return None


@dataclass(frozen=True)
class StudCFIDecision:
    player: str
    action_index: int
    action: str
    opportunity: bool | None
    completed: bool
    reason: str


@dataclass(frozen=True)
class StudCFIRate:
    numerator: int
    denominator: int
    unknown: int
    observed_completions: int = 0

    @property
    def value(self) -> float | None:
        if not self.denominator or self.unknown:
            return None
        return self.numerator / self.denominator


def _observed_completion(raw, action, small_bet, bring_in_player) -> bool:
    if action not in {"complete", "completes", "raise", "raises"}:
        return False
    target = _wager_target(raw)
    if action in {"complete", "completes"}:
        return small_bet is None or target is None or target == small_bet
    return (
        action in {"raise", "raises"}
        and small_bet is not None
        and target == small_bet
        and bring_in_player is not None
    )


def stud_cfi_decisions(
    actions: Sequence[Sequence[Any]],
    *,
    variant: str,
    action_nos: Sequence[int] | None = None,
    street_index: int | None = None,
    small_bet: Decimal | None = None,
    full_completion_legal: Mapping[tuple[int, int], bool | None] | None = None,
) -> tuple[StudCFIDecision, ...] | None:
    """Return first-in completion choices from one ordered THIRD-street list.

    A forced ``bringin`` is not a voluntary decision. Fold choices leave the
    first-in window open; the first voluntary call or completion closes it, so
    later completions after a limper are excluded. A native ``raises`` row is
    treated as a completion only when its explicit raiseTo equals the known
    small-bet amount and a bring-in exists earlier on this street. Other
    choices require a separate full-completion legality fact; ``can_raise``
    alone does not prove the stack can reach the full completion amount.
    ``full_completion_legal`` is keyed by ``(HandsActions.street, actionNo)``,
    never a local street-list offset. Its value must mean that the player can
    fund a full completion, not merely that a raise is reopened. Missing
    sizing/stack facts remain UNKNOWN.
    ``None`` means unsupported variant or malformed action input.
    """
    if variant.lower() not in {"7stud", "studhi", "stud_high", "studhilo", "stud8", "razz"}:
        return None
    if not actions or (action_nos is not None and len(action_nos) != len(actions)):
        return None

    result: list[StudCFIDecision] = []
    first_in_open = True
    bring_in_player: str | None = None
    for action_index, raw in enumerate(actions):
        if len(raw) < 2:
            return None
        action_no = action_nos[action_index] if action_nos is not None else action_index
        player, action = str(raw[0]), str(raw[1]).lower().replace(" ", "").replace("-", "")
        if action == "bringin":
            bring_in_player = player
            continue
        if action in {"ante", "antes", "post", "posts"} or not first_in_open:
            continue
        # Any voluntary wager closes the window, including an unexpected
        # bet encoding that cannot establish a full completion.
        if action in {"call", "calls", "complete", "completes", "raise", "raises", "bet", "bets"}:
            first_in_open = False
        if action in {"fold", "folds", "call", "calls", "complete", "completes", "raise", "raises"}:
            completion = _observed_completion(raw, action, small_bet, bring_in_player)
            key = (street_index, action_no) if street_index is not None else None
            can_complete = (full_completion_legal or {}).get(key) if key is not None else None
            # The poster's immediate full opening is a separate choice. An
            # observed completion never establishes the pre-action right.
            if player != bring_in_player:
                result.append(
                    StudCFIDecision(
                        player=player,
                        action_index=action_no,
                        action=action,
                        opportunity=can_complete,
                        completed=completion,
                        reason="first_in_completion_choice",
                    )
                )
    return tuple(result)


def summarize_stud_cfi(decisions: Sequence[StudCFIDecision] | None) -> StudCFIRate:
    """Reconcile a first-in ledger without turning unknown into zero."""
    if decisions is None:
        return StudCFIRate(0, 0, 1)
    return StudCFIRate(
        numerator=sum(decision.completed for decision in decisions if decision.opportunity is True),
        denominator=sum(decision.opportunity is True for decision in decisions),
        unknown=sum(decision.opportunity is None for decision in decisions),
        observed_completions=sum(decision.completed for decision in decisions),
    )


@dataclass(frozen=True)
class StudDoorComparison:
    actor_door: str | None
    highest_remaining: bool | None
    higher: tuple[str, ...]
    tied: tuple[str, ...]
    lower: tuple[str, ...]
    unknown: tuple[str, ...]
    dead_doors: tuple[tuple[str, str], ...]


def stud_door_comparison(
    player: str,
    doors: Mapping[str, str | None],
    *,
    remaining: Sequence[str],
    folded: Sequence[str],
    variant: str,
) -> StudDoorComparison | None:
    """Compare verified public third-street doors among the remaining actors.

    The caller supplies prefix-visible doors and the actors yet to act. Folded
    doors remain dead-card evidence. A tie is highest when no higher door is
    known, with ties reported separately. Unknown doors prevent a positive
    highest-door claim unless a known higher door already disproves it.
    """
    variant = variant.lower()
    if variant not in {"7stud", "studhi", "stud_high", "studhilo", "stud8", "razz"}:
        return None
    ranks = {rank: index for index, rank in enumerate("23456789TJQKA", start=2)}
    if variant == "razz":
        ranks["A"] = 1

    def rank_of(seat: str) -> str | None:
        card = (doors.get(seat) or "").strip().upper()
        rank = card[:-1] if len(card) in {2, 3} and card[-1] in "CDHS" else card
        rank = "T" if rank == "10" else rank
        return rank if rank in ranks else None

    own = rank_of(player)
    live = set(remaining) - set(folded) - {player}
    higher, tied, lower, unknown = [], [], [], []
    for seat in sorted(live):
        rank = rank_of(seat)
        if own is None or rank is None:
            unknown.append(seat)
        elif ranks[rank] > ranks[own] if variant != "razz" else ranks[rank] < ranks[own]:
            higher.append(seat)
        elif rank == own:
            tied.append(seat)
        else:
            lower.append(seat)
    highest = (
        False if higher else None if own is None or unknown or player not in remaining or player in folded else True
    )
    dead = tuple((seat, rank) for seat in sorted(set(folded)) if (rank := rank_of(seat)) is not None)
    return StudDoorComparison(own, highest, tuple(higher), tuple(tied), tuple(lower), tuple(unknown), dead)


@dataclass(frozen=True)
class StudBringInResponse:
    player: str
    opener: str
    action_index: int
    action: str
    to_call: Decimal | None
    reraise_legal: bool | None
    intervening_callers: tuple[str, ...]

    @property
    def defended(self) -> bool:
        return self.action not in {"fold", "folds"}

    @property
    def reraised(self) -> bool:
        return self.action in {"raise", "raises"}


def _full_completion_target(raw, action, small_bet) -> bool | None:
    target = _wager_target(raw)
    if action in {"complete", "completes"} and (small_bet is None or target is None):
        return True
    if small_bet is None or target is None:
        return None
    return target == small_bet


def _supported_stud_actions(variant, actions, action_nos) -> bool:
    return variant.lower() in {"7stud", "studhi", "stud_high", "studhilo", "stud8", "razz"} and (
        action_nos is None or len(action_nos) == len(actions)
    )


def stud_bring_in_responses(
    actions: Sequence[Sequence[Any]],
    *,
    variant: str,
    small_bet: Decimal | None,
    action_nos: Sequence[int] | None = None,
    street_index: int = 0,
    decisions: Mapping[tuple[int, int], FixedLimitDecision] | None = None,
) -> tuple[StudBringInResponse, ...] | None:
    """Return poster responses to a full completion before any further raise.

    Calls between the completion and poster are retained for split statistics.
    A poster facing a subsequent raise is outside this response population.
    The pre-action decision supplies the price and independent reraise right.
    """
    if not _supported_stud_actions(variant, actions, action_nos):
        return None
    return _find_bring_in_response(actions, small_bet, action_nos, street_index, decisions)


def _find_bring_in_response(actions, small_bet, action_nos, street_index, decisions):
    poster = None
    for index, raw in enumerate(actions):
        if len(raw) < 2:
            return None
        player, action = str(raw[0]), str(raw[1]).lower().replace(" ", "").replace("-", "")
        if action == "bringin":
            poster = player
            continue
        if poster is None:
            continue
        if action in {"bet", "bets"}:
            return ()
        if action not in {"complete", "completes", "raise", "raises"}:
            continue
        if player == poster:
            return ()
        completion = _full_completion_target(raw, action, small_bet)
        if completion is None:
            return None
        if completion:
            return _poster_response(actions, index + 1, poster, player, action_nos, street_index, decisions)
    return ()


def _poster_response(actions, start, poster, opener, action_nos, street_index, decisions):
    callers: list[str] = []
    for index in range(start, len(actions)):
        raw = actions[index]
        if len(raw) < 2:
            return None
        player, action = str(raw[0]), str(raw[1]).lower().replace(" ", "").replace("-", "")
        if player == poster:
            if action not in {"fold", "folds", "call", "calls", "raise", "raises"}:
                return ()
            action_no = action_nos[index] if action_nos is not None else index
            right = (decisions or {}).get((street_index, action_no))
            return (
                StudBringInResponse(
                    player,
                    opener,
                    action_no,
                    action,
                    right.to_call if right else None,
                    right.can_raise if right else None,
                    tuple(callers),
                ),
            )
        if action in {"call", "calls"}:
            callers.append(player)
        elif action in {"raise", "raises", "complete", "completes", "bet", "bets"}:
            return ()
    return ()


@dataclass(frozen=True)
class StudThirdStreetWager:
    player: str
    action_index: int
    kind: str
    target: Decimal | None
    first_in: bool


def _third_street_wager_kind(action, player, poster, completed, target, small_bet) -> str | None:
    if poster is None or action in {"ante", "antes", "post", "posts", "fold", "folds", "check", "checks"}:
        return None
    if action in {"call", "calls"}:
        return "call_completion" if completed else "call_bring_in"
    if action not in {"complete", "completes", "raise", "raises"}:
        return None
    if completed:
        return "raise"
    reaches_full = small_bet is not None and (
        target == small_bet or (target is None and action in {"complete", "completes"})
    )
    if reaches_full:
        return "poster_opening" if player == poster else "completion"
    return "unknown_wager" if target is None or small_bet is None else "short_increase"


def stud_third_street_wagers(
    actions: Sequence[Sequence[Any]],
    *,
    variant: str,
    small_bet: Decimal | None,
    action_nos: Sequence[int] | None = None,
) -> tuple[StudThirdStreetWager, ...] | None:
    """Classify observed Third Street wagers independently of legal rights.

    Native raise-to rows and explicit completions share the same target.
    Missing targets on raise rows remain unresolved. First-in applies only to
    a non-poster completing before any voluntary wager or call.
    """
    if variant.lower() not in {"7stud", "studhi", "stud_high", "studhilo", "stud8", "razz"}:
        return None
    if action_nos is not None and len(action_nos) != len(actions):
        return None
    poster = None
    voluntary = False
    completed = False
    result = []
    for index, raw in enumerate(actions):
        if len(raw) < 2:
            return None
        player, action = str(raw[0]), str(raw[1]).lower().replace(" ", "").replace("-", "")
        action_no = action_nos[index] if action_nos is not None else index
        target = _wager_target(raw)
        if action == "bringin":
            poster = player
            kind = "forced_bring_in"
        else:
            wager_kind = _third_street_wager_kind(action, player, poster, completed, target, small_bet)
            if wager_kind is None:
                continue
            kind = wager_kind
            if kind in {"poster_opening", "completion"}:
                completed = True
        first_in = kind == "completion" and not voluntary
        result.append(StudThirdStreetWager(player, action_no, kind, target, first_in))
        if kind != "forced_bring_in":
            voluntary = True
    return tuple(result)
