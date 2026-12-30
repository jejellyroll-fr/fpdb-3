"""Decision-level Draw raise response metrics.

These pure classifiers consume a strict pre-action context. The caller must
provide draw evidence from the same exact draw round and a legal-action result
computed from the rule profile available at that decision. Missing rights are
UNKNOWN; this module does not infer a room cap or reopening rule.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import cast

from .draw_evidence import MAX_DRAW_BY_VARIANT, EvidenceState, resolve_hero_draw, resolve_opponent_draw
from .research_action_index import PrefixView

_RESPONSES = frozenset({"calls", "folds", "raises"})


@dataclass(frozen=True)
class DrawBettingAction:
    """One normalized betting action in strict ActionNo order."""

    action_no: int
    player_id: str
    action_type: str


class _VerifiedDrawPrefix(PrefixView[DrawBettingAction]):
    """A prefix whose action types and increasing numbers were checked once."""


class DrawActionIndex:
    """Validate a street once and share its ordered actions between decisions."""

    def __init__(self, actions: tuple[DrawBettingAction, ...]):
        self.actions = actions
        self.valid_end = 0
        previous = 0
        for action in actions:
            if (not isinstance(action, DrawBettingAction) or not isinstance(action.action_no, int)
                    or isinstance(action.action_no, bool) or action.action_no <= previous):
                break
            previous = action.action_no
            self.valid_end += 1

    def prefix(self, end: int) -> PrefixView[DrawBettingAction] | None:
        if not 0 <= end <= len(self.actions):
            raise ValueError("Invalid draw prefix boundary")
        if end > self.valid_end:
            return None
        return _VerifiedDrawPrefix(self.actions, range(end))


@dataclass(frozen=True)
class DrawResponseResult:
    """One decision's contribution to a legal raise-response rate."""

    eligible: bool
    numerator: bool
    reason: str | None = None
    rule_version: str | None = None


def _unknown(reason: str) -> DrawResponseResult:
    return DrawResponseResult(False, False, f"unknown_{reason}")


def _unsupported(reason: str) -> DrawResponseResult:
    return DrawResponseResult(False, False, f"unsupported_{reason}")


def _decision_identity(context) -> tuple[str, str, int] | DrawResponseResult:
    variant = getattr(context, "variant", None)
    draw_round = getattr(context, "draw_number", None)
    hero_id = getattr(context, "player_id", None)
    bettor = getattr(context, "facing_player", None)
    active = getattr(context, "active_opponents", None)
    checks = (
        (variant not in MAX_DRAW_BY_VARIANT, _unsupported("variant")),
        (not isinstance(draw_round, int) or isinstance(draw_round, bool) or draw_round not in (1, 2, 3), _unknown("draw_round")),
        (not isinstance(hero_id, str) or not hero_id, _unknown("hero_identity")),
        (not isinstance(bettor, str) or not bettor or bettor == hero_id, _unknown("facing_bettor")),
        (not isinstance(active, (tuple, list, set, frozenset)), _unknown("active_opponents")),
        (isinstance(active, (tuple, list, set, frozenset)) and bettor not in active, _unsupported("bettor_not_active")),
    )
    reason = next((result for invalid, result in checks if invalid), None)
    if reason is not None:
        return reason
    return cast(tuple[str, str, int], (hero_id, bettor, draw_round))


def _draw_pair(context) -> tuple[str, int, int] | DrawResponseResult:
    identity = _decision_identity(context)
    if isinstance(identity, DrawResponseResult):
        return identity
    _hero_id, bettor, _draw_round = identity
    hero = resolve_hero_draw(context)
    if hero.state != EvidenceState.KNOWN or hero.count is None:
        return _unknown("hero_draw_count")
    opponent = resolve_opponent_draw(context, bettor)
    if opponent.state != EvidenceState.KNOWN or opponent.count is None:
        return _unknown(
            "bettor_round" if opponent.reason == "draw_round_unknown_or_mismatched" else "bettor_draw_count"
        )
    return bettor, hero.count, opponent.count


def _response_gate(context, action_type: str) -> DrawResponseResult | None:
    facing = getattr(context, "facing_action", None)
    to_call = getattr(context, "to_call", None)
    checks = (
        (action_type not in _RESPONSES, _unsupported("not_a_response_action")),
        (facing is None, _unknown("facing_action")),
        (facing is not None and facing != "bets", _unsupported("not_facing_opening_bet")),
        (to_call is None or isinstance(to_call, bool) or not isinstance(to_call, (int, float, Decimal)), _unknown("facing_price")),
        (isinstance(to_call, (int, float, Decimal)) and not isinstance(to_call, bool) and to_call <= 0, _unsupported("no_facing_price")),
    )
    return next((result for rejected, result in checks if rejected), None)


def _raise_rights_gate(context, action_type: str) -> DrawResponseResult | None:
    rule_version = getattr(context, "rule_version", None) or getattr(context, "rule_provenance", None)
    can_raise = getattr(context, "can_raise", None)
    response_right = getattr(context, "can_call" if action_type == "calls" else "can_fold" if action_type == "folds" else "can_raise", None)
    checks = (
        (not isinstance(rule_version, str) or not rule_version.strip(), _unknown("rule_provenance")),
        (can_raise is None, _unknown("raise_eligibility")),
        (can_raise is not None and can_raise is not True, _unsupported("raise_not_legal")),
        (response_right is None, _unknown("response_eligibility")),
        (response_right is not None and response_right is not True, _unsupported("response_not_legal")),
    )
    return next((result for rejected, result in checks if rejected), None)


def classify_raise_pat_vs_draw(context, action_type: str) -> DrawResponseResult:
    """Classify one legal response to an opening bet by a drawing opponent.

    The denominator is limited to explicit Hero PAT decisions facing the
    actual active bettor's opening bet in the same round, where Hero can
    legally raise. A recorded call or fold is a non-event in that eligible
    population; an observed raise is the numerator. A raise facing a raise is
    not folded into this opening-bet metric.
    """
    pair = _draw_pair(context)
    if isinstance(pair, DrawResponseResult):
        return pair
    _, hero_count, opponent_count = pair
    if hero_count != 0:
        return _unsupported("hero_not_pat")
    if opponent_count == 0:
        return _unsupported("opponent_not_drawing")

    gate = _response_gate(context, action_type)
    if gate is not None:
        return gate
    # In a multiway pot a caller may intervene. Verify the actual opening
    # bettor from the strict prefix instead of attributing the response to
    # the last player who put chips in the pot.
    if len(getattr(context, "active_opponents", ()) or ()) > 1:
        opening = _has_open_bet_prefix(context)
        if isinstance(opening, DrawResponseResult) or not opening:
            return opening if isinstance(opening, DrawResponseResult) else _unsupported("missing_opening_bet")
    rights = _raise_rights_gate(context, action_type)
    if rights is not None:
        return rights

    rule_version = getattr(context, "rule_version", None) or getattr(context, "rule_provenance", None)
    return DrawResponseResult(True, action_type == "raises", rule_version=rule_version)


def _strict_action_prefix(context) -> Sequence[DrawBettingAction] | DrawResponseResult:
    actions = getattr(context, "prior_actions", None)
    target_no = getattr(context, "action_no", None)
    if not isinstance(actions, (tuple, list, PrefixView)) or not isinstance(target_no, int) or isinstance(target_no, bool):
        return _unknown("action_prefix")
    if isinstance(actions, _VerifiedDrawPrefix):
        if actions and actions[-1].action_no >= target_no:
            return _unknown("action_prefix")
        return actions
    if any(not isinstance(action, DrawBettingAction) for action in actions):
        return _unknown("action_prefix")
    action_nos = [action.action_no for action in actions]
    if any(not isinstance(number, int) or isinstance(number, bool) or number <= 0 or number >= target_no for number in action_nos):
        return _unknown("action_prefix")
    if len(action_nos) != len(set(action_nos)):
        return _unknown("action_prefix")
    return tuple(sorted(actions, key=lambda action: action.action_no))


def _has_open_bet_prefix(context) -> bool | DrawResponseResult:
    prefix = _strict_action_prefix(context)
    if isinstance(prefix, DrawResponseResult):
        return prefix
    # Draw declarations share the street with betting events. They do not
    # change the wager sequence.
    prefix = tuple(action for action in prefix if action.action_type not in {"stands pat", "discards"})
    bets = [index for index, action in enumerate(prefix) if action.action_type == "bets"]
    if len(bets) != 1 or prefix[bets[0]].player_id != context.facing_player:
        return False
    before, after = prefix[:bets[0]], prefix[bets[0] + 1:]
    return (
        all(action.action_type == "checks" for action in before)
        and all(action.action_type in {"calls", "folds"} for action in after)
        and not any(action.player_id == context.player_id for action in after)
    )


def _has_check_raise_prefix(context) -> bool | DrawResponseResult:
    prefix = _strict_action_prefix(context)
    if isinstance(prefix, DrawResponseResult):
        return prefix
    hero_id = context.player_id
    hero_checks = [index for index, action in enumerate(prefix) if action.player_id == hero_id and action.action_type == "checks"]
    if not hero_checks or any(
        action.action_type in {"bets", "raises", "completes"}
        for action in prefix[: hero_checks[-1]]
    ):
        return False

    check_index = hero_checks[-1]
    # No later Hero action can intervene; the action being classified is the
    # first Hero decision after a bet returns to them.
    if any(action.player_id == hero_id for action in prefix[check_index + 1 :]):
        return False

    bettor = getattr(context, "facing_player", None)
    later = prefix[check_index + 1 :]
    bets = [action for action in later if action.action_type == "bets"]
    return (
        len(bets) == 1
        and bets[0].player_id == bettor
        and not any(action.action_type in {"raises", "completes"} for action in later)
        and not any(action.action_type not in {"bets", "calls", "folds", "checks"} for action in later)
    )


def classify_check_raise_draw_disadvantage(context, action_type: str) -> DrawResponseResult:
    """Classify a check-raise after Hero drew more cards than the opener.

    Intervening calls/folds are allowed between the actual opening bet and
    Hero's return action. The strict prefix must show Hero's check first, then
    one opening bet by the attributed active opponent, with no later raise.
    The final decision contributes once, regardless of how many callers are
    in the multiway prefix.
    """
    pair = _draw_pair(context)
    if isinstance(pair, DrawResponseResult):
        return pair
    _, hero_count, opponent_count = pair
    if hero_count <= opponent_count:
        return _unsupported("hero_not_at_draw_disadvantage")

    gate = _response_gate(context, action_type)
    if gate is not None:
        return gate
    prefix = _has_check_raise_prefix(context)
    if isinstance(prefix, DrawResponseResult) or not prefix:
        return prefix if isinstance(prefix, DrawResponseResult) else _unsupported("missing_initial_check")

    rights = _raise_rights_gate(context, action_type)
    if rights is not None:
        return rights
    rule_version = getattr(context, "rule_version", None) or getattr(context, "rule_provenance", None)
    return DrawResponseResult(True, action_type == "raises", rule_version=rule_version)


def summarize_draw_raise_responses(
    decisions: Iterable[tuple[object, str]],
) -> dict[str, dict[str, dict[str, dict[str, int]]]]:
    """Summarize by variant and rule generation without pooling pairs.

    Every input is exactly one player's action decision. Each metric has its
    own conditional denominator; excluded unknown and unsupported decisions
    are tallied separately and never normalized into false or zero.
    """
    classifiers = (
        ("raise_pat_vs_draw", classify_raise_pat_vs_draw),
        ("check_raise_draw_disadvantage", classify_check_raise_draw_disadvantage),
    )
    totals: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    for context, action_type in decisions:
        variant = str(getattr(context, "variant", None) or "UNKNOWN")
        version = getattr(context, "rule_version", None) or getattr(context, "rule_provenance", None) or "UNKNOWN"
        bucket = totals.setdefault(variant, {}).setdefault(str(version), {})
        for name, classify in classifiers:
            counts = bucket.setdefault(name, {"numerator": 0, "denominator": 0, "unknown": 0, "unsupported": 0})
            result = classify(context, action_type)
            if result.eligible:
                counts["denominator"] += 1
                counts["numerator"] += int(result.numerator)
            elif result.reason and result.reason.startswith("unknown_"):
                counts["unknown"] += 1
            else:
                counts["unsupported"] += 1
    return totals
