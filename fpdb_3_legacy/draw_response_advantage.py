"""Decision-level Draw raise response metrics.

These pure classifiers consume a strict pre-action context. The caller must
provide draw evidence from the same exact draw round and a legal-action result
computed from the rule profile available at that decision. Missing rights are
UNKNOWN; this module does not infer a room cap or reopening rule.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

_MAX_DRAW_BY_VARIANT = {
    # Test/API aliases retained alongside normalized hand-category values.
    "27_td": 5,
    "a5_td": 5,
    "27_1draw": 5,
    "27_3draw": 5,
    "a5_1draw": 5,
    "a5_3draw": 5,
    "fivedraw": 5,
    "badugi": 4,
    "badacey": 4,
    "badeucey": 4,
}
_RESPONSES = frozenset({"calls", "folds", "raises"})


@dataclass(frozen=True)
class DrawBettingAction:
    """One normalized betting action in strict ActionNo order."""

    action_no: int
    player_id: str
    action_type: str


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
    if variant not in _MAX_DRAW_BY_VARIANT:
        return _unsupported("variant")

    draw_round = getattr(context, "draw_number", None)
    if type(draw_round) is not int or draw_round not in (1, 2, 3):
        return _unknown("draw_round")

    hero_id = getattr(context, "player_id", None)
    if not isinstance(hero_id, str) or not hero_id:
        return _unknown("hero_identity")

    bettor = getattr(context, "facing_player", None)
    if not isinstance(bettor, str) or not bettor or bettor == hero_id:
        return _unknown("facing_bettor")

    active = getattr(context, "active_opponents", None)
    if not isinstance(active, (tuple, list, set, frozenset)):
        return _unknown("active_opponents")
    if bettor not in active:
        return _unsupported("bettor_not_active")
    return hero_id, bettor, draw_round


def _unique_evidence(rows, player: str, reason: str):
    if not isinstance(rows, (tuple, list)):
        return _unknown(reason)
    matches = [value for row_player, value in rows if row_player == player]
    if len(matches) != 1:
        return _unknown(reason)
    return matches[0]


def _draw_pair(context) -> tuple[str, int, int] | DrawResponseResult:
    identity = _decision_identity(context)
    if isinstance(identity, DrawResponseResult):
        return identity
    hero_id, bettor, draw_round = identity

    hero_count = getattr(context, "cards_drawn", None)
    max_draw = _MAX_DRAW_BY_VARIANT[context.variant]
    if type(hero_count) is not int or not 0 <= hero_count <= max_draw:
        return _unknown("hero_draw_count")

    opponent_count = _unique_evidence(getattr(context, "opponent_cards_drawn", None), bettor, "bettor_draw_count")
    if isinstance(opponent_count, DrawResponseResult):
        return opponent_count
    if type(opponent_count) is not int or not 0 <= opponent_count <= max_draw:
        return _unknown("bettor_draw_count")

    opponent_round = _unique_evidence(getattr(context, "opponent_draw_rounds", None), bettor, "bettor_round")
    if isinstance(opponent_round, DrawResponseResult):
        return opponent_round
    if type(opponent_round) is not int:
        return _unknown("bettor_round")
    if opponent_round != draw_round:
        return _unknown("bettor_round")

    return bettor, hero_count, opponent_count


def _response_gate(context, action_type: str) -> DrawResponseResult | None:
    if action_type not in _RESPONSES:
        return _unsupported("not_a_response_action")

    facing = getattr(context, "facing_action", None)
    if facing is None:
        return _unknown("facing_action")
    if facing != "bets":
        return _unsupported("not_facing_opening_bet")

    to_call = getattr(context, "to_call", None)
    if to_call is None:
        return _unknown("facing_price")
    if isinstance(to_call, bool) or not isinstance(to_call, (int, float, Decimal)):
        return _unknown("facing_price")
    if to_call <= 0:
        return _unsupported("no_facing_price")

    return None


def _raise_rights_gate(context, action_type: str) -> DrawResponseResult | None:
    rule_version = getattr(context, "rule_version", None) or getattr(context, "rule_provenance", None)
    if not isinstance(rule_version, str) or not rule_version.strip():
        return _unknown("rule_provenance")

    can_raise = getattr(context, "can_raise", None)
    if can_raise is None:
        return _unknown("raise_eligibility")
    if can_raise is not True:
        return _unsupported("raise_not_legal")

    response_right = getattr(context, "can_call" if action_type == "calls" else "can_fold" if action_type == "folds" else "can_raise", None)
    if response_right is None:
        return _unknown("response_eligibility")
    if response_right is not True:
        return _unsupported("response_not_legal")
    return None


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
    rights = _raise_rights_gate(context, action_type)
    if rights is not None:
        return rights

    rule_version = getattr(context, "rule_version", None) or getattr(context, "rule_provenance", None)
    return DrawResponseResult(True, action_type == "raises", rule_version=rule_version)


def _strict_action_prefix(context) -> tuple[DrawBettingAction, ...] | DrawResponseResult:
    actions = getattr(context, "prior_actions", None)
    target_no = getattr(context, "action_no", None)
    if not isinstance(actions, (tuple, list)) or type(target_no) is not int:
        return _unknown("action_prefix")
    if any(not isinstance(action, DrawBettingAction) for action in actions):
        return _unknown("action_prefix")
    action_nos = [action.action_no for action in actions]
    if any(type(number) is not int or number <= 0 or number >= target_no for number in action_nos):
        return _unknown("action_prefix")
    if len(action_nos) != len(set(action_nos)):
        return _unknown("action_prefix")
    return tuple(sorted(actions, key=lambda action: action.action_no))


def _has_check_raise_prefix(context) -> bool | DrawResponseResult:
    prefix = _strict_action_prefix(context)
    if isinstance(prefix, DrawResponseResult):
        return prefix
    hero_id = context.player_id
    hero_checks = [index for index, action in enumerate(prefix) if action.player_id == hero_id and action.action_type == "checks"]
    if not hero_checks:
        return False
    check_index = hero_checks[-1]

    # The check must have been made on an unopened betting round.
    if any(action.action_type in {"bets", "raises", "completes"} for action in prefix[:check_index]):
        return False

    # No later Hero action can intervene; the action being classified is the
    # first Hero decision after a bet returns to them.
    if any(action.player_id == hero_id for action in prefix[check_index + 1 :]):
        return False

    bettor = getattr(context, "facing_player", None)
    later = prefix[check_index + 1 :]
    bets = [action for action in later if action.action_type == "bets"]
    if len(bets) != 1 or bets[0].player_id != bettor:
        return False
    if any(action.action_type in {"raises", "completes"} for action in later):
        return False
    if any(action.action_type not in {"bets", "calls", "folds", "checks"} for action in later):
        return False
    return True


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
    if isinstance(prefix, DrawResponseResult):
        return prefix
    if not prefix:
        return _unsupported("missing_initial_check")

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
