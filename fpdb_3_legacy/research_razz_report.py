"""Database-backed Razz Research, retaining selected decision identities."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .analytics_query import Query, run_decision_ids
from .fixed_limit_eligibility import FixedLimitRules
from .research_draw_advantage import _default_hand_loader, _LoadedHands
from .research_razz_public import RazzDecision, RazzRate, razz_public_decisions


@dataclass(frozen=True)
class RazzResearchReport:
    filters: Mapping[str, Any]
    candidate_hands: int
    unavailable_hands: int
    selected_actions: int
    ledger: tuple[RazzDecision, ...]
    rates: Mapping[tuple[str, str, int | None, str | None, int | None, int | None], RazzRate]


def razz_rate_key(row: RazzDecision) -> tuple[str, str, int | None, str | None, int | None, int | None]:
    door = row.own_ranks[0] if row.street == 0 and row.own_ranks else None
    behind = min(row.low_behind, 3) if row.street == 0 and row.low_behind is not None else None
    return (row.metric, row.pot_type, door, row.door_relation, behind, row.bring_in_rank if row.street == 0 else None)


def run_razz_research(
    db: Any,
    filters: Mapping[str, Any],
    *,
    load_hand: Callable[[int], Any] | None = None,
    rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None = None,
) -> RazzResearchReport:
    """Select actions with Analytics filters, then reconstruct their full hands.

    No room policy is assumed. The optional provider must establish rules for
    each hand. Other games and unsupported limits do not enter the ledger.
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
    ledger: list[RazzDecision] = []
    unavailable = 0
    for hand_id in ids:
        hand = hands[hand_id]
        if hand is None:
            unavailable += 1
            continue
        rules = rules_for_hand(hand) if rules_for_hand else None
        rows = razz_public_decisions(hand, rules_by_street=rules)
        if rows is not None:
            ledger.extend(row for row in rows if (row.player, row.action_no) in selected[hand_id])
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
        {key: RazzRate(*value) for key, value in counts.items()},
    )
