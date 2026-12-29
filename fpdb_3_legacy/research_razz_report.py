"""Database-backed Razz Research, retaining selected decision identities."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .analytics_query import Query, run_decision_ids
from .draw_decision_reference import prepared_draw_stats
from .fixed_limit_eligibility import FixedLimitRules
from .research_draw_advantage import (
    _DecisionIdentityError,
    _default_hand_loader,
    _LoadedHands,
    _selected_database_hand_id,
    _verify_persisted_actions,
)
from .research_razz_public import RazzDecision, RazzRate, razz_public_decisions


@dataclass(frozen=True)
class RazzResearchReport:
    filters: Mapping[str, Any]
    candidate_hands: int
    unavailable_hands: int
    selected_actions: int
    ledger: tuple[RazzDecision, ...]
    rates: Mapping[tuple[str, str, int | None, str | None, int | None, int | None], RazzRate]
    exclusions: Mapping[str, int] = field(default_factory=dict)


def razz_rate_key(row: RazzDecision) -> tuple[str, str, int | None, str | None, int | None, int | None]:
    door = row.own_ranks[0] if row.street == 0 and row.own_ranks else None
    behind = min(row.low_behind, 3) if row.street == 0 and row.low_behind is not None else None
    return (row.metric, row.pot_type, door, row.door_relation, behind, row.bring_in_rank if row.street == 0 else None)


def _reconstruct_razz(
    hand: Any, hand_id: int, rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None,
) -> tuple[tuple[RazzDecision, ...], set[int]]:
    _selected_database_hand_id(hand, hand_id, required=True)
    stats = prepared_draw_stats(hand)
    if stats is None:
        raise _DecisionIdentityError("missing_persisted_action_identity")
    invalid = _verify_persisted_actions(
        hand, stats.getHandsActions(), required=True, allow_street_index_mismatch=True
    )
    rules = rules_for_hand(hand) if rules_for_hand else None
    return razz_public_decisions(hand, rules_by_street=rules) or (), invalid


def _selected_razz_ledger(
    hands: Mapping[int, Any], selected: Mapping[int, set[tuple[str, int]]],
    rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None,
) -> tuple[list[RazzDecision], int, Counter[str]]:
    ledger: list[RazzDecision] = []
    unavailable = 0
    exclusions: Counter[str] = Counter()
    for hand_id in sorted(selected):
        hand = hands[hand_id]
        if hand is None:
            unavailable += 1
            exclusions["hand_unavailable"] += 1
            continue
        try:
            rows, invalid = _reconstruct_razz(hand, hand_id, rules_for_hand)
        except _DecisionIdentityError:
            unavailable += 1
            exclusions["decision_identity_unreconciled"] += 1
            continue
        except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
            unavailable += 1
            exclusions["reconstruction_failed"] += 1
            continue
        for row in rows:
            if (row.player, row.action_no) not in selected[hand_id]:
                continue
            if row.action_no in invalid:
                exclusions["street_action_index_mismatch"] += 1
                continue
            ledger.append(replace(row, database_hand_id=hand_id, site=getattr(hand, "sitename", None)))
    return ledger, unavailable, exclusions


def run_razz_research(
    db: Any,
    filters: Mapping[str, Any],
    *,
    load_hand: Callable[[int], Any] | None = None,
    rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None = None,
) -> RazzResearchReport:
    """Select actions with Analytics filters, then reconstruct their full hands.

    The default provider resolves documented cash PokerStars sizing only.
    Other formats retain unknown rights unless a caller supplies a policy.
    """
    effective = dict(filters)
    games = effective.get("game")
    if games is not None and "razz" not in ([games] if isinstance(games, str) else games):
        return RazzResearchReport(dict(filters), 0, 0, 0, (), {})
    effective["game"] = ["razz"]
    selected: dict[int, set[tuple[str, int]]] = {}
    for hand_id, player, action_no in run_decision_ids(db, Query(metric="opportunities", filters=effective)):
        selected.setdefault(hand_id, set()).add((player, action_no))
    ids = tuple(sorted(selected))
    hands = _LoadedHands(ids, load_hand or _default_hand_loader(db, ids))
    if rules_for_hand is None:
        from .razz_room_rules import razz_cash_rules

        rules_for_hand = razz_cash_rules
    ledger, unavailable, exclusions = _selected_razz_ledger(hands, selected, rules_for_hand)
    counts: dict[tuple[str, str, int | None, str | None, int | None, int | None], list[int]] = {}
    for row in ledger:
        key = razz_rate_key(row)
        tally = counts.setdefault(key, [0, 0, 0])
        if row.eligible is None:
            tally[2] += 1
        elif row.eligible:
            tally[0] += int(row.occurred)
            tally[1] += 1
    return RazzResearchReport(
        dict(filters), len(ids), unavailable, sum(map(len, selected.values())), tuple(ledger),
        {key: RazzRate(*value) for key, value in counts.items()}, dict(exclusions),
    )
