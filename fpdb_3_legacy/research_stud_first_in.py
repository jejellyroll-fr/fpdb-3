"""Study third street completions using the same pre-action rights as the betting timeline.

Rules must be supplied for the hand's actual room and format. Without a
provenance-bearing third-street policy, observed actions remain available and
legal opportunities remain unknown. This module does not change legacy stats.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .fixed_limit_eligibility import FixedLimitDecision, FixedLimitRules, fixed_limit_timeline
from .razz_public_context import public_rank
from .stud_cfi import (
    StudBringInAudit,
    StudBringInPolicy,
    StudDoorComparison,
    audit_stud_bring_in,
    stud_bring_in_responses,
    stud_cfi_decisions,
    stud_door_comparison,
)

_VARIANTS = frozenset({"studhi", "studhilo", "razz"})
_FOLDS = frozenset({"fold", "folds"})
_CALLS = frozenset({"call", "calls"})
_RAISES = frozenset({"raise", "raises"})


@dataclass(frozen=True)
class StudFirstInRow:
    """One first-in decision, with its source identity and public door comparison."""

    hand_id: str
    variant: str
    street: int
    action_no: int
    player: str
    action: str
    can_complete: bool | None
    completed: bool
    reason: str
    rule_provenance: str | None
    doors: StudDoorComparison | None
    immediate_success: bool | None
    door_card: str | None = None
    completion_target: Decimal | None = None
    completion_required: Decimal | None = None
    short_completion_all_in: bool | None = None


@dataclass(frozen=True)
class StudDefenceRow:
    """A bring-in poster's response before any subsequent raise."""

    hand_id: str
    variant: str
    street: int
    action_no: int
    player: str
    opener: str
    action: str
    to_call: Decimal | None
    can_defend: bool | None
    can_reraise: bool | None
    intervening_callers: tuple[str, ...]
    rule_provenance: str | None
    poster_door: str | None
    opener_door: str | None


@dataclass(frozen=True)
class StudFirstInLedger:
    first_in: tuple[StudFirstInRow, ...]
    defence: tuple[StudDefenceRow, ...]
    bring_in_audit: StudBringInAudit | None = None


@dataclass(frozen=True)
class StudRate:
    """Known successes and opportunities, with unresolved decisions counted separately."""

    numerator: int
    denominator: int
    unknown: int

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.denominator and not self.unknown else None


def _action(raw: Sequence[Any]) -> str:
    return str(raw[1]).strip().lower() if len(raw) >= 2 else ""


def _proven(right: FixedLimitDecision | None) -> FixedLimitDecision | None:
    return right if right is not None and right.rule_provenance and right.rule_provenance.strip() else None


def _doors(hand: Any, players: Mapping[str, Decimal]) -> dict[str, str | None]:
    third = (getattr(hand, "holecards", None) or {}).get("THIRD", {})
    result: dict[str, str | None] = {}
    for player in players:
        cards = third.get(player) if isinstance(third, Mapping) else None
        exposed = cards[0] if isinstance(cards, (tuple, list)) and cards else None
        result[player] = (
            exposed[0]
            if isinstance(exposed, (tuple, list)) and len(exposed) == 1 and isinstance(exposed[0], str)
            else None
        )
    return result


def _steal_result(
    actions: Sequence[Sequence[Any]], index: int, right: FixedLimitDecision | None
) -> bool | None:
    if right is None or not right.responders:
        return None
    # A live all-in opponent cannot fold to the completion.
    if right.nonfolded_count > len(right.responders) + 1:
        return False
    pending = set(right.responders)
    for raw in actions[index + 1 :]:
        if len(raw) < 2 or str(raw[0]) not in pending:
            continue
        action = _action(raw)
        if action in _FOLDS:
            pending.remove(str(raw[0]))
            if not pending:
                return True
        elif action in _CALLS | _RAISES | {"complete", "completes", "bet", "bets"}:
            return False
    return None


def _stacks(hand: Any) -> dict[str, Decimal] | None:
    stacks: dict[str, Decimal] = {}
    try:
        for player in hand.players:
            name, stack = str(player[1]), Decimal(str(player[2]))
            if not name or name in stacks or not stack.is_finite() or stack < 0:
                return None
            stacks[name] = stack
    except (AttributeError, IndexError, TypeError, InvalidOperation):
        return None
    return stacks or None


def stud_first_in_for_hand(
    hand: Any, *, rules_by_street: Mapping[int, FixedLimitRules] | None = None,
    bring_in_policy: StudBringInPolicy | None = None,
    ante_all_in: Mapping[str, bool] | None = None, clockwise_order: Sequence[str] | None = None,
) -> StudFirstInLedger | None:
    """Build a drillable ledger from one parsed fixed limit Stud hand.

    Street indices match ``fixed_limit_timeline``. A missing policy preserves
    observations while leaving legal denominators unknown. Later cards and
    payouts are never used to determine a decision's rights or door ranks.
    """
    game = getattr(hand, "gametype", {}) or {}
    variant = str(game.get("category") or "").lower()
    streets = getattr(hand, "actionStreets", ()) or ()
    actions = getattr(hand, "actions", {}) or {}
    stacks = _stacks(hand)
    if variant not in _VARIANTS or game.get("limitType") != "fl" or "THIRD" not in streets or not stacks:
        return None
    third_index = streets.index("THIRD")
    street = third_index - 1
    third = actions.get("THIRD", ())
    if not third or any(len(raw) < 2 for raw in third):
        return None
    posters = [str(raw[0]) for raw in third if _action(raw) in {"bringin", "bring-in", "bring in"}]
    if len(posters) != 1:
        return None
    start = sum(len(actions.get(name, ())) for name in streets[:third_index]) + 1
    numbers = tuple(range(start, start + len(third)))
    rules = (rules_by_street or {}).get(street)
    sizes = {index: rule.bet_size for index, rule in (rules_by_street or {}).items()}
    rights = (
        fixed_limit_timeline(actions, streets, stacks, sizes, None, rules_by_street=rules_by_street)
        if rules is not None
        else {}
    )
    proven = {key: right for key, right in rights.items() if _proven(right) is not None}
    decisions = stud_cfi_decisions(
        third,
        variant=variant,
        action_nos=numbers,
        street_index=street,
        small_bet=rules.bet_size if rules else None,
        full_completion_legal={key: right.can_complete for key, right in proven.items()},
    )
    responses = stud_bring_in_responses(
        third,
        variant=variant,
        small_bet=rules.bet_size if rules else None,
        action_nos=numbers,
        street_index=street,
        decisions=proven,
    )
    if decisions is None:
        return None
    hand_id = str(getattr(hand, "handid", ""))
    doors = _doors(hand, stacks)
    indices = {number: index for index, number in enumerate(numbers)}
    first_in = []
    for decision in decisions:
        index = indices[decision.action_index]
        right = proven.get((street, decision.action_index))
        folded = tuple(str(raw[0]) for raw in third[:index] if _action(raw) in _FOLDS)
        comparison = (
            stud_door_comparison(
                decision.player, doors, remaining=(decision.player, *right.responders), folded=folded, variant=variant
            )
            if right is not None
            else None
        )
        first_in.append(
            StudFirstInRow(
                hand_id, variant, street, decision.action_index, decision.player, decision.action,
                decision.opportunity, decision.completed,
                right.completion_reason or "completion_unknown" if right else "legality_unknown",
                right.rule_provenance if right else None, comparison,
                _steal_result(third, index, right) if decision.completed else None,
                doors.get(decision.player),
                right.completion_target if right else None,
                right.completion_required if right else None,
                right.short_completion_all_in if right else None,
            )
        )
    defence = []
    for response in responses or ():
        right = proven.get((street, response.action_index))
        defence.append(
            StudDefenceRow(
                hand_id, variant, street, response.action_index, response.player, response.opener, response.action,
                right.to_call if right else None,
                right.can_fold if right else None,
                right.can_raise if right else None,
                response.intervening_callers, right.rule_provenance if right else None,
                doors.get(response.player), doors.get(response.opener),
            )
        )
    audit = None
    if bring_in_policy is not None:
        policy = bring_in_policy if bring_in_policy.variant == variant else None
        audit = audit_stud_bring_in(
            doors, posters[0], policy, ante_all_in=ante_all_in, clockwise_order=clockwise_order
        )
    return StudFirstInLedger(tuple(first_in), tuple(defence), audit)


def _rate(choices: Iterable[tuple[bool | None, bool]]) -> StudRate:
    numerator = denominator = unknown = 0
    for eligible, event in choices:
        if eligible is None:
            unknown += 1
        elif eligible:
            denominator += 1
            numerator += int(event)
    return StudRate(numerator, denominator, unknown)


def _door_opportunity(row: StudFirstInRow, *, unique: bool) -> bool | None:
    if row.can_complete is False:
        return False
    if row.doors is None:
        return None
    if row.doors.highest_remaining is False or (unique and row.doors.tied):
        return False
    if row.doors.highest_remaining is None:
        return None
    return row.can_complete


def _stud8_door_opportunity(row: StudFirstInRow, ranks: range) -> bool | None:
    if row.can_complete is False:
        return False
    rank = public_rank(row.door_card)
    if rank is None:
        return None
    return row.can_complete if rank in ranks else False


def summarize_stud8_doors(ledgers: Iterable[StudFirstInLedger]) -> dict[str, StudRate]:
    """Stud8 first-in and bring-in rates using only the visible third-street door.

    An ace is included in the low-door population and also reported separately.
    A low door does not establish a qualifying low hand. Unknown doors or
    unproven rights remain unresolved, and other Stud variants are excluded.
    """
    ledgers = tuple(ledgers)
    first = [row for ledger in ledgers for row in ledger.first_in if row.variant == "studhilo"]
    defence = [row for ledger in ledgers for row in ledger.defence if row.variant == "studhilo"]
    result = {
        "stud8_low_complete": _rate((_stud8_door_opportunity(row, range(1, 9)), row.completed) for row in first),
        "stud8_high_complete": _rate((_stud8_door_opportunity(row, range(9, 14)), row.completed) for row in first),
        "stud8_ace_complete": _rate((_stud8_door_opportunity(row, range(1, 2)), row.completed) for row in first),
    }
    choices = []
    for row in defence:
        rank = public_rank(row.opener_door)
        eligible = row.can_defend if rank is not None and rank <= 8 else None if rank is None else False
        if row.can_defend is False:
            eligible = False
        choices.append((eligible, row.action in _CALLS | _RAISES))
    result["stud8_bi_vs_low"] = _rate(choices)
    return result


def summarize_stud8_bring_in_splits(
    ledgers: Iterable[StudFirstInLedger],
) -> dict[tuple[int | None, int | None], dict[str, StudRate]]:
    """Break responses to low-door completions down by poster and opener rank.

    Unknown opener ranks get an unresolved bucket. Raises use the separate
    re-raise right, including the betting cap.
    """
    groups: dict[tuple[int | None, int | None], list[StudDefenceRow]] = {}
    for ledger in ledgers:
        for row in ledger.defence:
            if row.variant != "studhilo":
                continue
            opener = public_rank(row.opener_door)
            if opener is not None and opener > 8:
                continue
            groups.setdefault((public_rank(row.poster_door), opener), []).append(row)
    return {
        key: {
            action: _rate(
                (_stud8_split_right(row, action, key[1]), row.action in actions)
                for row in rows
            )
            for action, actions in (("fold", _FOLDS), ("call", _CALLS), ("raise", _RAISES))
        }
        for key, rows in groups.items()
    }


def _stud8_split_right(row: StudDefenceRow, action: str, opener: int | None) -> bool | None:
    right = row.can_reraise if action == "raise" else row.can_defend
    return False if right is False else None if opener is None else right


def summarize_stud_first_in(
    hands: Iterable[Any], *, rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None = None
) -> dict[str, dict[str, StudRate]]:
    """Summarize each variant independently; unknown rights never enter a denominator."""
    ledgers: dict[str, list[StudFirstInLedger]] = {}
    for hand in hands:
        ledger = stud_first_in_for_hand(hand, rules_by_street=rules_for_hand(hand) if rules_for_hand else None)
        if ledger is not None and (ledger.first_in or ledger.defence):
            variant = (ledger.first_in or ledger.defence)[0].variant
            ledgers.setdefault(variant, []).append(ledger)
    result: dict[str, dict[str, StudRate]] = {}
    for variant, group in ledgers.items():
        first = [row for ledger in group for row in ledger.first_in]
        defence = [row for ledger in group for row in ledger.defence]
        result[variant] = {
            "first_in_completion": _rate((row.can_complete, row.completed) for row in first),
            "highest_door_completion": _rate(
                (_door_opportunity(row, unique=False), row.completed) for row in first
            ),
            "door_steal_attempt": _rate(
                (_door_opportunity(row, unique=True), row.completed) for row in first
            ),
            "door_steal_success": _rate(
                (True if row.immediate_success is not None else None, row.immediate_success is True)
                for row in first if row.completed and _door_opportunity(row, unique=True) is True
            ),
            "bring_in_defence": _rate(
                (row.can_defend, row.action in _CALLS | _RAISES) for row in defence
            ),
            "bring_in_reraise": _rate((row.can_reraise, row.action in _RAISES) for row in defence),
        }
        if variant == "studhilo":
            result[variant].update(summarize_stud8_doors(group))
    return result


@dataclass(frozen=True)
class StudFirstInBatchResult:
    """Existing Stud rates and request-local, non-identifying read diagnostics."""

    rates: dict[str, dict[str, StudRate]]
    diagnostics: dict[str, Any]


def summarize_stud_first_in_from_ids(
    db: Any,
    hand_ids: Sequence[int],
    *,
    variant: str,
    rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None = None,
    use_batch: bool = True,
) -> StudFirstInBatchResult:
    """Run the existing first-in summary over explicitly selected Stud hands.

    The caller selects internal IDs for one variant. Unsupported hands are
    loaded individually and excluded from this variant's rates.
    """
    from .Hand import hand_factory
    from .research_hand_batch import MIN_BATCH_HANDS, BatchHandLoader

    variant = variant.lower()
    if variant not in {"studhi", "razz"}:
        raise ValueError("This batch slice supports Stud High and Razz only")
    ids = tuple(hand_ids)
    batched = use_batch and len(ids) >= MIN_BATCH_HANDS
    batch_loader = (
        BatchHandLoader(db, ids, allowed_variants=frozenset({variant}), required_limit_type="fl")
        if batched else None
    )

    def loader(hand_id: int) -> Any:
        if batch_loader is not None:
            return batch_loader(hand_id)
        return hand_factory(hand_id, db.config, db)

    matched = 0

    def selected_hands() -> Iterator[Any]:
        nonlocal matched
        for hand_id in ids:
            hand = loader(hand_id)
            game = getattr(hand, "gametype", {}) or {}
            if str(game.get("category") or "").lower() == variant and game.get("limitType") == "fl":
                matched += 1
                yield hand

    rates = summarize_stud_first_in(selected_hands(), rules_for_hand=rules_for_hand)
    reads = dict(batch_loader.read_counts) if batch_loader is not None else {}
    fallbacks = batch_loader.fallback_counts if batch_loader is not None else {}
    return StudFirstInBatchResult(rates, {
        "selected_hands": len(ids),
        "matched_hands": matched,
        "batch_enabled": batched,
        "batch_queries": reads,
        "fallbacks": [
            {"operation": operation, "reason": reason, "count": count}
            for (operation, reason), count in sorted(fallbacks.items())
        ],
    })


def summarize_stud_door_splits(
    ledgers: Iterable[StudFirstInLedger],
) -> dict[tuple[str, str, int, int, int], StudRate]:
    """Split first-in choices by door rank, higher, tied and lower live doors.

    Rows with unknown door comparisons remain in the ledger for inspection and
    are not assigned to a known rank bucket. The caller can filter ledgers by
    room, ante structure and rule version before combining them.
    """
    groups: dict[tuple[str, str, int, int, int], list[tuple[bool | None, bool]]] = {}
    for ledger in ledgers:
        for row in ledger.first_in:
            doors = row.doors
            if doors is None or doors.actor_door is None or doors.unknown:
                continue
            key = (row.variant, doors.actor_door, len(doors.higher), len(doors.tied), len(doors.lower))
            groups.setdefault(key, []).append((row.can_complete, row.completed))
    return {key: _rate(choices) for key, choices in groups.items()}


def summarize_stud_defence_splits(
    ledgers: Iterable[StudFirstInLedger],
) -> dict[tuple[str, str, str, bool], dict[str, StudRate]]:
    """Split bring-in responses by poster door, opener door and intervening calls."""
    groups: dict[tuple[str, str, str, bool], list[StudDefenceRow]] = {}
    for ledger in ledgers:
        for row in ledger.defence:
            if not row.poster_door or not row.opener_door:
                continue
            key = (row.variant, row.poster_door, row.opener_door, bool(row.intervening_callers))
            groups.setdefault(key, []).append(row)
    return {
        key: {
            "fold": _rate((row.can_defend, row.action in _FOLDS) for row in rows),
            "call": _rate((row.can_defend, row.action in _CALLS) for row in rows),
            "defend": _rate((row.can_defend, row.action in _CALLS | _RAISES) for row in rows),
            "reraise": _rate((row.can_reraise, row.action in _RAISES) for row in rows),
        }
        for key, rows in groups.items()
    }
