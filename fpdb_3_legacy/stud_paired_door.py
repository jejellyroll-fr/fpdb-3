"""Stud High fourth-street paired-door observations (#1503)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .player_situations import DecisionContext
from .razz_public_context import fourth_street_catch

DecisionKey = tuple[int, str, int, int, int]


@dataclass(frozen=True)
class PairedDoorObservation:
    key: DecisionKey
    metric: str
    eligible: bool | None
    event: bool | None
    action: str
    reason: str
    choice: str | None = None


@dataclass(frozen=True)
class PairedDoorRate:
    events: int
    opportunities: int
    unknown: int
    excluded: int
    choices: Mapping[str, int]


def summarize_paired_door(rows: Sequence[PairedDoorObservation]) -> dict[str, PairedDoorRate]:
    """Keep unknown rights and observed full-size choices in separate counts."""
    grouped: dict[str, list[PairedDoorObservation]] = {}
    seen: set[tuple[DecisionKey, str]] = set()
    for row in rows:
        identity = row.key, row.metric
        if identity in seen:
            raise ValueError("duplicate paired-door metric")
        seen.add(identity)
        grouped.setdefault(row.metric, []).append(row)
    result = {}
    for metric, items in grouped.items():
        known = [row for row in items if row.eligible is True and row.event is not None]
        result[metric] = PairedDoorRate(
            sum(row.event is True for row in known), len(known),
            sum(row.eligible is None or (row.eligible is True and row.event is None) for row in items),
            sum(row.eligible is False for row in items),
            dict(Counter(row.choice for row in known if row.choice is not None)),
        )
    return result


def _paired(context: DecisionContext, player: str) -> bool | None:
    if context.exposed_upcards is None:
        return None
    cards: dict[str, list[str]] = {}
    for name, street, exposed in context.exposed_upcards:
        if name == player and street in {"THIRD", "FOURTH"}:
            if street in cards:
                return None
            cards[street] = list(exposed)
    if len(cards.get("THIRD", [])) != 1 or len(cards.get("FOURTH", [])) != 1:
        return None
    catch = fourth_street_catch(cards["THIRD"], cards["FOURTH"][0])
    return None if catch == "UNKNOWN" else catch == "PAIRED"


def _opening(context: DecisionContext, row: Mapping[str, Any], small: int, big: int,
             permission: bool | None) -> tuple[PairedDoorObservation, ...]:
    pair = _paired(context, context.player_id)
    if pair is False:
        return ()
    action = str(row.get("actionType") or "")
    key = context.decision_key
    eligible = context.can_bet if pair is True else None
    event = action == "bets" if eligible is True and action in {"checks", "bets"} else None
    opening = PairedDoorObservation(key, "stud_pair_door_bet", eligible, event, action,
                                    "paired_door_opening" if pair else "unknown_door")
    size_eligible = eligible
    if eligible is True:
        if context.remaining_stack is None:
            size_eligible = None
        elif context.remaining_stack * Decimal(100) < big:
            size_eligible = False
        else:
            size_eligible = permission
    choice = None
    if size_eligible is True:
        if action == "checks":
            choice = "check"
        elif action == "bets" and row.get("amount") in {small, big}:
            choice = "big" if row["amount"] == big else "small"
        else:
            size_eligible = None
    size = PairedDoorObservation(key, "stud_double_bet_4th", size_eligible,
                                 choice == "big" if choice is not None else None, action,
                                 "full_size_choice" if size_eligible else "size_right_unavailable", choice)
    return opening, size


def _response(context: DecisionContext, action: str) -> tuple[PairedDoorObservation, ...]:
    if not context.facing_player:
        return ()
    pair = _paired(context, context.facing_player)
    if pair is False:
        return ()
    eligible = context.can_fold if pair is True else None
    event = action == "folds" if eligible is True and action in {"folds", "calls", "raises"} else None
    return (PairedDoorObservation(context.decision_key, "stud_fold_vs_pair", eligible, event, action,
                                  "paired_door_bettor" if pair else "unknown_bettor_door"),)


def paired_door_observations(
    contexts: Sequence[DecisionContext], actions: Mapping[int, Mapping[str, Any]], *,
    small_bet_cents: int, big_bet_cents: int,
    double_allowed: Mapping[DecisionKey, bool | None],
) -> tuple[PairedDoorObservation, ...]:
    """Project exact fourth-street decisions using explicit room sizing rights.

    The opening window and a full-size choice have separate denominators.
    Rights are supplied by a verified room policy for this exact decision.
    """
    if not 0 < small_bet_cents < big_bet_cents:
        raise ValueError("positive, distinct small and big bet sizes are required")
    result: list[PairedDoorObservation] = []
    seen: set[DecisionKey] = set()
    for context in contexts:
        if context.variant != "studhi" or context.street != 1:
            continue
        key = context.decision_key
        if key in seen:
            raise ValueError("duplicate decision identity")
        seen.add(key)
        row = actions.get(context.action_no)
        if (not row or row.get("player") != context.player_id or row.get("street") != 1
                or row.get("actionNo") != context.action_no
                or row.get("streetActionNo") != context.street_action_index + 1):
            continue
        if context.to_call == 0 and context.facing_action is None:
            result.extend(_opening(context, row, small_bet_cents, big_bet_cents, double_allowed.get(key)))
        elif context.to_call > 0 and context.facing_action == "bets" and context.facing_player:
            result.extend(_response(context, str(row.get("actionType") or "")))
    return tuple(result)
