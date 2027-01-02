"""Stud Eight-or-Better public low potential at a facing-wager decision.

Only exposed cards are used. A possible low is a public upper bound, not an
evaluation of a player's private hand. Legal rights require an explicit policy.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from .draw_decision_reference import prepared_draw_stats
from .fixed_limit_eligibility import FixedLimitRules, fixed_limit_timeline
from .player_situations import decision_contexts
from .razz_public_context import public_rank, stud8_public_board_at_decision
from .research_stud_first_in import StudRate, _rate, _stud8_door_opportunity, stud_first_in_for_hand

RULE_VERSION = "stud8-public-ranks-v1"
_FOLDS = {"fold", "folds"}
_CALLS = {"call", "calls"}
_RAISES = {"raise", "raises"}
_LOW_METRICS = frozenset({"stud8_low_continue", "stud8_fold_low_brick", "stud8_fold_low_pair"})


@dataclass(frozen=True)
class Stud8PublicDecision:  # pylint: disable=too-many-instance-attributes
    hand_id: int | str
    player: str
    street: int
    action_no: int
    metric: str
    action: str
    eligible: bool | None
    occurred: bool
    reason: str | None
    catch: str
    previous_low_count: int | None
    opposing_low_count: int | None
    low_still_possible: bool | None
    own_ranks: tuple[int, ...] | None
    opposing_ranks: tuple[int, ...] | None
    rule_provenance: str | None
    rule_version: str = RULE_VERSION
    door_rank: int | None = None
    opener_rank: int | None = None
    database_hand_id: int | None = None
    site: str | None = None


@dataclass(frozen=True)
class Stud8LowSegment:
    """Public information defining one low-potential decision population."""

    metric: str
    street: int
    catch: str
    previous_low_count: int | None
    opposing_low_count: int | None
    low_still_possible: bool | None
    opposing_low_still_possible: bool | None


def _low_count(ranks: tuple[int, ...] | None) -> int | None:
    return None if ranks is None else len({rank for rank in ranks if rank <= 8})


def _possible(ranks: tuple[int, ...] | None) -> bool | None:
    if ranks is None:
        return None
    # At most seven total cards. All unexposed cards may be low, so this
    # establishes impossibility only when even that upper bound is below five.
    count = _low_count(ranks)
    return None if count is None else count + 7 - len(ranks) >= 5


def _catch(ranks: tuple[int, ...] | None, street: int) -> str:
    if ranks is None:
        return "UNKNOWN"
    if street >= 4:
        return "NO_PUBLIC_CATCH"
    if ranks[-1] > 8:
        return "HIGH_BRICK"
    return "PAIRED_LOW" if ranks[-1] in ranks[:-1] else "NEW_LOW"


def _low_choices(ctx: Any, action: str, previous_count: int | None, possible: bool | None,
                 catch: str) -> list[tuple[str, bool | None, bool, str | None]]:
    if previous_count is None:
        return [("stud8_low_continue", None, False, "public_cards_unknown")]
    if not previous_count or not possible:
        return []
    right = ctx.can_call if ctx.rule_provenance else None
    fold_right = ctx.can_fold if ctx.rule_provenance else None
    choices: list[tuple[str, bool | None, bool, str | None]] = [
        ("stud8_low_continue", right, action in _CALLS | _RAISES, None)
    ]
    if catch == "HIGH_BRICK":
        choices.append(("stud8_fold_low_brick", fold_right, action in _FOLDS, None))
    elif catch == "PAIRED_LOW":
        choices.append(("stud8_fold_low_pair", fold_right, action in _FOLDS, None))
    return choices


def stud8_public_decisions(
    hand: Any, *, rules_by_street: Mapping[int, FixedLimitRules] | None = None,
) -> tuple[Stud8PublicDecision, ...] | None:
    """Return heads-up low-continuation and brick/pair fold choices.

    Unknown cards or rights stay unresolved. Seventh street adds no public
    catch. Multiway decisions are explicitly excluded from these heads-up rates.
    """
    game = getattr(hand, "gametype", {}) or {}
    if game.get("category") != "studhilo" or game.get("limitType") != "fl":
        return None
    stats = prepared_draw_stats(hand)
    if stats is None or not stats.getHandsPlayers() or not stats.getHandsActions():
        return None
    streets = hand.actionStreets
    stacks = {str(player[1]): Decimal(str(player[2])) for player in hand.players}
    sizes = {street: rule.bet_size for street, rule in (rules_by_street or {}).items()}
    legal = fixed_limit_timeline(
        hand.actions, streets, stacks, sizes, None, rules_by_street=rules_by_street,
    ) if rules_by_street else {}
    contexts = decision_contexts(
        hand, stats.getHandsPlayers(), stats.getHandsActions(), legal,
        normalized_rows=stats.getNormalizedActionRows(), situations=stats.getSituations(),
    )
    actions = {int(row["actionNo"]): str(row.get("actionType") or "").lower()
               for row in stats.getHandsActions().values()}
    result = []
    for ctx in contexts:
        action = actions.get(ctx.action_no, "")
        if ctx.street not in {1, 2, 3, 4} or action not in _FOLDS | _CALLS | _RAISES:
            continue
        if not ctx.to_call or ctx.to_call <= 0 or ctx.facing_player not in ctx.active_opponents:
            continue
        board = stud8_public_board_at_decision(replace(ctx, opponents_able_to_respond=ctx.active_opponents))
        own = board.ranks(ctx.player_id) if board else None
        opponent = board.ranks(ctx.facing_player) if board else None
        previous = own if ctx.street >= 4 else own[:-1] if own else None
        previous_count = _low_count(previous)
        catch = _catch(own, ctx.street)
        possible = _possible(own)
        provenance = ctx.rule_provenance
        # A legal call establishes the response population even if raising
        # is capped. Fold metrics use their own pre-action right.
        metrics = _low_choices(ctx, action, previous_count, possible, catch)
        for metric, eligible, occurred, reason in metrics:
            if len(ctx.active_opponents) != 1:
                eligible, reason = False, "heads_up_required"
            result.append(Stud8PublicDecision(
                ctx.hand_id, ctx.player_id, ctx.street, ctx.action_no, metric, action, eligible, occurred,
                reason or ("legality_unknown" if eligible is None else None), catch, previous_count,
                _low_count(opponent), possible, own, opponent, provenance,
            ))
    return tuple(result)


def summarize_stud8_public(rows: Iterable[Stud8PublicDecision]) -> dict[tuple[int, str], StudRate]:
    """Keep street populations separate and preserve unresolved decisions."""
    groups: dict[tuple[int, str], list[tuple[bool | None, bool]]] = {}
    for row in rows:
        groups.setdefault((row.street, row.metric), []).append((row.eligible, row.occurred))
    return {key: _rate(choices) for key, choices in groups.items()}


def stud8_low_segment(row: Stud8PublicDecision) -> Stud8LowSegment | None:
    """Return the public segment used for both aggregation and ledger selection."""
    if row.metric not in _LOW_METRICS:
        return None
    return Stud8LowSegment(
        row.metric, row.street, row.catch, row.previous_low_count,
        row.opposing_low_count, row.low_still_possible, _possible(row.opposing_ranks),
    )


def summarize_stud8_low_segments(rows: Iterable[Stud8PublicDecision]) -> dict[Stud8LowSegment, StudRate]:
    """Split low decisions by pre-action public ranks, preserving unknown rights.

    A possible low is an upper bound from exposed cards. It never asserts
    that either player holds a qualifying hand.
    """
    groups: dict[Stud8LowSegment, list[tuple[bool | None, bool]]] = {}
    for row in rows:
        key = stud8_low_segment(row)
        if key is None:
            continue
        groups.setdefault(key, []).append((row.eligible, row.occurred))
    return {key: _rate(choices) for key, choices in groups.items()}


def stud8_research_decisions(
    hand: Any, *, rules_by_street: Mapping[int, FixedLimitRules] | None = None,
) -> tuple[Stud8PublicDecision, ...] | None:
    """Combine third-street door and later public decisions for Research."""
    later = stud8_public_decisions(hand, rules_by_street=rules_by_street)
    if later is None:
        return None
    ledger = stud_first_in_for_hand(hand, rules_by_street=rules_by_street)
    rows = list(later)
    for row in ledger.first_in if ledger else ():
        rank = public_rank(row.door_card)
        for metric, ranks in (
            ("stud8_low_complete", range(1, 9)),
            ("stud8_high_complete", range(9, 14)),
            ("stud8_ace_complete", range(1, 2)),
        ):
            eligible = _stud8_door_opportunity(row, ranks)
            if eligible is False:
                continue
            rows.append(Stud8PublicDecision(
                row.hand_id, row.player, row.street, row.action_no, metric, row.action,
                eligible, row.completed, "public_or_rights_unknown" if eligible is None else None,
                "UNKNOWN" if rank is None else "LOW_DOOR" if rank <= 8 else "HIGH_DOOR",
                None, None, None, None, None, row.rule_provenance, door_rank=rank,
            ))
    for defence in ledger.defence if ledger else ():
        opener = public_rank(defence.opener_door)
        if opener is not None and opener > 8:
            continue
        eligible = defence.can_defend if opener is not None else None
        decision = Stud8PublicDecision(
            defence.hand_id, defence.player, defence.street, defence.action_no, "stud8_bi_vs_low", defence.action,
            eligible, defence.action in _CALLS | _RAISES, "public_or_rights_unknown" if eligible is None else None,
            "UNKNOWN" if opener is None else "LOW_DOOR", None, None, None, None, None,
            defence.rule_provenance, door_rank=public_rank(defence.poster_door), opener_rank=opener,
        )
        rows.append(decision)
        # These are observed response shares in the same defence population.
        for label, actions in (("fold", _FOLDS), ("call", _CALLS), ("raise", _RAISES)):
            right = defence.can_reraise if label == "raise" else eligible
            if opener is None and right is not False:
                right = None
            rows.append(replace(decision, metric=f"stud8_bi_{label}_vs_low", eligible=right,
                                reason="public_or_rights_unknown" if right is None else None,
                                occurred=defence.action in actions))
    return tuple(sorted(rows, key=lambda row: (row.action_no, row.metric)))
