"""Stud High fifth- and seventh-street observations (#1503)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .player_situations import DecisionContext

DecisionKey = tuple[int, str, int, int, int]


@dataclass(frozen=True)
class StudLateObservation:
    key: DecisionKey
    metric: str
    board: str
    bettor_board: str | None
    eligible: bool | None
    action: str | None
    reason: str


@dataclass(frozen=True)
class StudLateCount:
    opportunities: int
    choices: Mapping[str, int]
    unknown: int
    excluded: int


def _board(context: DecisionContext, player: str) -> str:
    """Classify only the player's public cards available before the action."""
    if context.exposed_upcards is None:
        return "unknown"
    streets = ("THIRD", "FOURTH", "FIFTH", "SIXTH")[:min(context.street + 1, 4)]
    cards: list[str] = []
    for street in streets:
        matches = [values for name, name_street, values in context.exposed_upcards
                   if name == player and name_street == street]
        if len(matches) != 1 or len(matches[0]) != 1:
            return "unknown"
        card = matches[0][0]
        if len(card) != 2 or card[0] not in "23456789TJQKA" or card[1] not in "cdhs":
            return "unknown"
        cards.append(card)
    if len(set(cards)) != len(cards):
        return "unknown"
    return "paired" if len({card[0] for card in cards}) < len(cards) else "unpaired"


def _action_matches(context: DecisionContext, row: Mapping[str, Any] | None) -> bool:
    return bool(row and row.get("player") == context.player_id and row.get("street") == context.street
                and row.get("actionNo") == context.action_no
                and row.get("streetActionNo") == context.street_action_index + 1)


def _source_row(context: DecisionContext, actions: Mapping[int, Mapping[str, Any]]) -> Mapping[str, Any] | None:
    source = context.facing_wager
    if source is None or source.street != context.street or source.player != context.facing_player:
        return None
    row = actions.get(source.action_no)
    if not row or source.action_no >= context.action_no:
        return None
    if (row.get("street"), row.get("player"), row.get("actionNo"), row.get("actionType")) != (
        source.street, source.player, source.action_no, source.kind,
    ):
        return None
    return row


def _facing_observations(context: DecisionContext, action: str, source_row: Mapping[str, Any] | None,
                         actions: Mapping[int, Mapping[str, Any]], big_bet_cents: int) -> list[StudLateObservation]:
    source = context.facing_wager
    board = _board(context, context.player_id)
    bettor_board = _board(context, source.player) if source_row and source else None
    eligible = context.can_call if context.can_fold is True else context.can_fold
    choice = action if action in {"folds", "calls", "raises"} else None
    if context.street == 2:
        if not (source_row and source and source.kind == "bets" and source_row.get("amount") == big_bet_cents):
            return []
        return [StudLateObservation(context.decision_key, "stud_commit_5th", board, bettor_board, eligible,
                                    choice, "direct_full_big_bet")]
    result = [StudLateObservation(context.decision_key, "stud_7th_response", board, bettor_board,
                                  eligible if source_row else None, choice,
                                  "facing_wager" if source_row else "unknown_wager")]
    # Cap units depend on the room policy. Establish the wager ordinal from
    # the street actions instead of using the cap counter.
    earlier_wagers = sorted(
        (row for row in actions.values() if source and row.get("street") == context.street
         and isinstance(row.get("actionNo"), int) and row["actionNo"] < source.action_no
         and row.get("actionType") in {"bets", "raises"}),
        key=lambda row: row["actionNo"],
    )
    opening = (len(earlier_wagers) == 1 and earlier_wagers[0].get("actionType") == "bets"
               and earlier_wagers[0].get("amount") == big_bet_cents)
    if not source_row or not source or not opening or context.live_price is None:
        return result
    if (source.kind == "raises" and source_row.get("raiseTo") == 2 * big_bet_cents
            and context.live_price * 100 == 2 * big_bet_cents):
        result.append(StudLateObservation(context.decision_key, "stud_7th_3bet", board, bettor_board,
                                          context.can_raise, choice, "facing_full_first_raise"))
    return result


def stud_late_observations(
    contexts: Sequence[DecisionContext], actions: Mapping[int, Mapping[str, Any]], *, big_bet_cents: int,
) -> tuple[StudLateObservation, ...]:
    """Use exact wager identities and pre-action rights. Amounts are in cents.

    Fifth counts direct responses to a full opening big bet. Seventh retains
    every decision and separately identifies a legal third bet after a full
    opening bet and full raise. Missing evidence remains unknown.
    """
    if big_bet_cents <= 0:
        raise ValueError("positive big bet required")
    result: list[StudLateObservation] = []
    seen: set[DecisionKey] = set()
    for context in contexts:
        if context.variant != "studhi" or context.street not in {2, 4}:
            continue
        key = context.decision_key
        if key in seen:
            raise ValueError("duplicate Stud High decision")
        seen.add(key)
        row = actions.get(context.action_no)
        if not _action_matches(context, row) or row is None:
            continue
        raw_action = row.get("actionType")
        action = raw_action if isinstance(raw_action, str) else ""
        board = _board(context, context.player_id)
        if context.street == 4 and context.to_call == 0 and context.facing_action is None:
            choice = action if action in {"checks", "bets"} else None
            result.append(StudLateObservation(key, "stud_7th_unopened", board, None, context.can_bet,
                                              choice, "unopened"))
        elif context.to_call > 0:
            result.extend(_facing_observations(context, action, _source_row(context, actions), actions, big_bet_cents))
    return tuple(result)


def summarize_stud_late(rows: Sequence[StudLateObservation]) -> dict[tuple[str, str, str | None], StudLateCount]:
    """Count actions by metric and public board state, retaining unknown rights."""
    groups: dict[tuple[str, str, str | None], list[StudLateObservation]] = {}
    seen: set[tuple[DecisionKey, str]] = set()
    for row in rows:
        identity = row.key, row.metric
        if identity in seen:
            raise ValueError("duplicate Stud High metric")
        seen.add(identity)
        groups.setdefault((row.metric, row.board, row.bettor_board), []).append(row)
    result = {}
    for group, items in groups.items():
        known = [row for row in items if row.eligible is True and row.action is not None]
        result[group] = StudLateCount(len(known), dict(Counter(row.action for row in known if row.action)),
                                      sum(row.eligible is None or (row.eligible is True and row.action is None)
                                          for row in items), sum(row.eligible is False for row in items))
    return result
