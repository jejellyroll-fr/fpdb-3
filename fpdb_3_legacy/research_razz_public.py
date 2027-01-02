"""Razz public decisions at third through fifth street, using fixed-limit rights.

The caller supplies applicable rules. Public card classifications do not
depend on private cards or on future streets. Without a proven policy the
ledger preserves observations and reports unknown legal opportunities.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from .draw_decision_reference import prepared_draw_stats
from .fixed_limit_eligibility import FixedLimitRules, fixed_limit_timeline
from .player_situations import decision_contexts
from .razz_public_context import RULE_VERSION, public_rank, razz_public_board_at_decision
from .research_stud_first_in import stud_first_in_for_hand
from .stud_cfi import stud_third_street_wagers

_FOLDS = {"folds", "fold"}
_CALLS = {"calls", "call"}
_RAISES = {"raises", "raise"}
_BETS = {"bets", "bet"}
_CHECKS = {"checks", "check"}
_STREETS = ("THIRD", "FOURTH", "FIFTH")


@dataclass(frozen=True)
class RazzDecision:
    """One metric opportunity, with the original action identity for drill-down."""

    hand_id: int
    player: str
    street: int
    action_no: int
    metric: str
    action: str
    eligible: bool | None
    occurred: bool
    reason: str | None
    pot_type: str
    own_ranks: tuple[int, ...] | None
    opposing_ranks: tuple[tuple[str, tuple[int, ...]], ...]
    low_behind: int | None
    door_relation: str | None
    bring_in_rank: int | None
    rule_version: str
    rule_provenance: str | None
    database_hand_id: int | None = None
    site: str | None = None


@dataclass(frozen=True)
class RazzRate:
    numerator: int
    denominator: int
    unknown: int

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.denominator and not self.unknown else None


def _pot_type(actions: Any, small_bet: Decimal | None) -> str:
    wagers = stud_third_street_wagers(actions, variant="razz", small_bet=small_bet)
    if not wagers:
        return "unknown"
    kinds = [row.kind for row in wagers]
    if any(kind in {"unknown_wager", "short_increase"} for kind in kinds):
        return "unknown"
    openings = sum(kind in {"completion", "poster_opening"} for kind in kinds)
    if openings != 1:
        return "unknown"
    return "reraised" if "raise" in kinds else "single_completion"


def _rank_key(ranks: tuple[int, ...]) -> tuple:
    """Compare exposed A-5 cards only, with pairs below unpaired boards."""
    groups = sorted(((ranks.count(rank), rank) for rank in set(ranks)), reverse=True)
    return tuple(count for count, _ in groups), tuple(rank for _, rank in groups)


def _legal(context: Any, *rights: str) -> bool | None:
    if not context.rule_provenance:
        return None
    values = [getattr(context, right, None) for right in rights]
    if any(value is False for value in values):
        return False
    return True if all(value is True for value in values) else None


def _board(context: Any) -> Any:
    # A facing bettor may be all-in and hence absent from the responder list.
    # Their exposed cards still belong to the decision's public comparison.
    return razz_public_board_at_decision(replace(context, opponents_able_to_respond=context.active_opponents))


def _third_board(context: Any) -> Any:
    # Only players able to respond belong in the live door count. An all-in
    # player can remain in the hand with an exposed door but cannot defend.
    return razz_public_board_at_decision(context)


def _catch(ranks: tuple[int, ...] | None) -> str:
    if ranks is None or len(ranks) != 2:
        return "UNKNOWN"
    if ranks[0] == ranks[1]:
        return "PAIRED"
    return "LOW" if ranks[1] <= 8 else "HIGH_BRICK"


_Choice = tuple[str, bool | None, bool, str | None]


def _third_choices(own: tuple[int, ...] | None, opposing: Any, low_behind: int | None, first: Any) -> list[_Choice]:
    if first is None:
        return []
    if own is None or low_behind is None:
        return [("razz_third_unknown", None, first.completed, "public_door_unknown")]
    own_rank = own[0]
    others = [ranks[0] for _, ranks in opposing]
    best = bool(others) and all(own_rank < rank for rank in others)
    right = first.can_complete
    if own_rank <= 8:
        result: list[_Choice] = [("razz_low_door_complete", right, first.completed, None)]
        if low_behind:
            result.append(("razz_complete_low_behind", right, first.completed, None))
        elif best:
            result.append(("razz_steal_high", right, first.completed, None))
        return result
    return []


def _door_relation(own: Any, opposing: Any) -> str | None:
    if not own or not opposing:
        return None
    rank = own[0]
    others = [ranks[0] for _, ranks in opposing]
    if any(other < rank for other in others):
        return "lower_door_behind"
    if rank in others:
        return "tied"
    return "best_low" if rank <= 8 else "best_high"


def _bring_in_rank(hand: Any) -> int | None:
    third = (getattr(hand, "holecards", None) or {}).get("THIRD", {})
    for action in (getattr(hand, "actions", None) or {}).get("THIRD", ()):
        if len(action) < 2 or str(action[1]).lower().replace("-", "").replace(" ", "") != "bringin":
            continue
        cards = third.get(action[0]) if isinstance(third, Mapping) else None
        exposed = cards[0] if isinstance(cards, (tuple, list)) and cards else None
        return public_rank(exposed[0]) if isinstance(exposed, (tuple, list)) and len(exposed) == 1 else None
    return None


def _fourth_choices(ctx: Any, action: str, own: Any, opposing: Any) -> list[_Choice]:
    if own is None or len(opposing) != 1 or len(ctx.active_opponents) != 1:
        return []
    other_name, other = opposing[0]
    own_catch, other_catch = _catch(own), _catch(other)
    facing = ctx.to_call is not None and ctx.to_call > 0 and ctx.facing_action == "bets"
    opening = ctx.to_call == 0 and ctx.facing_action is None
    if facing and ctx.facing_player == other_name and action in _FOLDS | _CALLS | _RAISES:
        if own_catch == "HIGH_BRICK" and other_catch == "LOW":
            return [
                ("razz_fold_brick_4th", _legal(ctx, "can_fold"), action in _FOLDS, None),
                ("razz_call_brick_4th", _legal(ctx, "can_call"), action in _CALLS, None),
                ("razz_raise_brick_4th", _legal(ctx, "can_raise"), action in _RAISES, None),
            ]
        if own_catch == "PAIRED":
            return [("razz_continue_pair", _legal(ctx, "can_call"), action in _CALLS | _RAISES, None)]
    if opening and action in _BETS | _CHECKS and own_catch == "LOW" and other_catch == "HIGH_BRICK":
        return [("razz_bet_vs_brick_4th", _legal(ctx, "can_bet", "can_check"), action in _BETS, None)]
    return []


def _fifth_choices(ctx: Any, action: str, own: Any, opposing: Any) -> list[_Choice]:
    if own is None or len(own) != 3 or len(opposing) != 1 or len(ctx.active_opponents) != 1:
        return []
    other_name, other = opposing[0]
    facing = ctx.to_call is not None and ctx.to_call > 0 and ctx.facing_action == "bets"
    opening = ctx.to_call == 0 and ctx.facing_action is None
    if facing and ctx.facing_player == other_name and action in _FOLDS | _CALLS | _RAISES:
        if own[0] != own[1] and own[1] > 8 and own[2] > 8 and len(set(own)) == 3:
            return [("razz_double_brick_fold", _legal(ctx, "can_fold"), action in _FOLDS, None)]
    if opening and action in _BETS | _CHECKS and len(other) == 3 and _rank_key(own) < _rank_key(other):
        return [("razz_board_adv_bet_5th", _legal(ctx, "can_bet", "can_check"), action in _BETS, None)]
    return []


def _razz_inputs(hand: Any, rules_by_street: Mapping[int, FixedLimitRules] | None) -> tuple[Any, ...] | None:
    game = getattr(hand, "gametype", {}) or {}
    if game.get("category") != "razz" or game.get("limitType") != "fl":
        return None
    stats = prepared_draw_stats(hand)
    if stats is None:
        return None
    players, actions = stats.getHandsPlayers(), stats.getHandsActions()
    if not players or not actions:
        return None
    streets = hand.actionStreets
    if "THIRD" not in streets:
        return None
    stacks = {str(player[1]): Decimal(str(player[2])) for player in hand.players}
    sizes = {street: rules.bet_size for street, rules in (rules_by_street or {}).items()}
    legal = fixed_limit_timeline(
        hand.actions, streets, stacks, sizes, None, rules_by_street=rules_by_street
    ) if rules_by_street else {}
    contexts = decision_contexts(
        hand, players, actions, legal,
        normalized_rows=stats.getNormalizedActionRows(), situations=stats.getSituations(),
    )
    source = {int(row["actionNo"]): str(row.get("actionType") or "").lower() for row in actions.values()}
    third_index = streets.index("THIRD") - 1
    pot_type = _pot_type(hand.actions.get("THIRD", ()), sizes.get(third_index))
    stud = stud_first_in_for_hand(hand, rules_by_street=rules_by_street)
    first_in = {(row.player, row.action_no): row for row in stud.first_in} if stud else {}
    bring_in_rank = _bring_in_rank(hand)
    return contexts, source, first_in, pot_type, bring_in_rank


def razz_public_decisions(
    hand: Any, *, rules_by_street: Mapping[int, FixedLimitRules] | None = None
) -> tuple[RazzDecision, ...] | None:
    """Build the public Razz ledger for one parsed hand.

    Legal rights require a provenance-bearing policy. Third-street first-in
    choices use the shared Stud classifier. Fourth-street responses are
    restricted to heads-up pots and retain the third-street pot type.
    """
    inputs = _razz_inputs(hand, rules_by_street)
    if inputs is None:
        return None
    contexts, source, first_in, pot_type, bring_in_rank = inputs
    rows = []
    for ctx in contexts:
        action = source.get(ctx.action_no, "")
        if ctx.street not in {0, 1, 2} or not action:
            continue
        board = _third_board(ctx) if ctx.street == 0 else _board(ctx)
        own = board.ranks(ctx.player_id) if board else None
        opponents = ctx.opponents_able_to_respond if ctx.street == 0 else ctx.active_opponents
        opposing = tuple(
            (name, ranks) for name in (opponents or ()) if board and (ranks := board.ranks(name)) is not None
        )
        low_behind = board.low_count_behind(ctx.player_id) if board else None

        if ctx.street == 0:
            choices = _third_choices(own, opposing, low_behind, first_in.get((ctx.player_id, ctx.action_no)))
        elif ctx.street == 1:
            choices = _fourth_choices(ctx, action, own, opposing)
        else:
            choices = _fifth_choices(ctx, action, own, opposing)
        if ctx.street in {1, 2} and len(ctx.active_opponents) == 1 and (own is None or not opposing):
            choices = [("razz_fourth_unknown" if ctx.street == 1 else "razz_fifth_unknown",
                        None, False, "public_cards_unknown")]
        elif ctx.street in {1, 2} and len(ctx.active_opponents) > 1:
            choices = [("razz_multiway", False, False, "heads_up_required")]
        for metric, eligible, occurred, reason in choices:
            rows.append(RazzDecision(
                ctx.hand_id, ctx.player_id, ctx.street, ctx.action_no, metric, action,
                eligible, occurred, reason or ("legality_unknown" if eligible is None else None),
                "unopened" if ctx.street == 0 else pot_type, own, opposing, low_behind,
                _door_relation(own, opposing) if ctx.street == 0 else None, bring_in_rank,
                RULE_VERSION, ctx.rule_provenance,
            ))
    return tuple(rows)


def summarize_razz_public(
    hands: Iterable[Any], *, rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None = None
) -> dict[tuple[str, str], RazzRate]:
    """Summarize by metric and third-street pot type, retaining unknown rights."""
    counts: dict[tuple[str, str], list[int]] = {}
    for hand in hands:
        rules = rules_for_hand(hand) if rules_for_hand else None
        for row in razz_public_decisions(hand, rules_by_street=rules) or ():
            tally = counts.setdefault((row.metric, row.pot_type), [0, 0, 0])
            if row.eligible is None:
                tally[2] += 1
            elif row.eligible:
                tally[0] += int(row.occurred)
                tally[1] += 1
    return {key: RazzRate(*value) for key, value in counts.items()}


def summarize_razz_doors(
    rows: Iterable[RazzDecision],
) -> dict[tuple[str, str, int | None, str, int | None], RazzRate]:
    """Split third-street choices by visible rank, low doors behind and bring-in."""
    counts: dict[tuple[str, str, int | None, str, int | None], list[int]] = {}
    for row in rows:
        if row.street != 0:
            continue
        bucket = "unknown" if row.low_behind is None else str(min(row.low_behind, 3))
        rank = row.own_ranks[0] if row.own_ranks else None
        key = (row.metric, row.door_relation or "unknown", rank, bucket, row.bring_in_rank)
        tally = counts.setdefault(key, [0, 0, 0])
        if row.eligible is None:
            tally[2] += 1
        elif row.eligible:
            tally[0] += int(row.occurred)
            tally[1] += 1
    return {key: RazzRate(*value) for key, value in counts.items()}
