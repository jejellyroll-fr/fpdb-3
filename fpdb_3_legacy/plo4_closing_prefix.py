"""Local, prefix-only export of closing PLO4 cash flop decisions (#1282)."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .hand_review_payload import HandReviewError, _Table, build_hand_review

SCHEMA = "fpdb-3/plo4-closing-flop"
VERSION = 1


class PrefixRefusal(ValueError):
    """A stable reason why a hand cannot safely be exported."""


def _cents(value: Decimal) -> int:
    scaled = value * 100
    if not scaled.is_finite() or scaled != scaled.to_integral_value() or scaled < 0:
        raise PrefixRefusal("ambiguous_amount")
    return int(scaled)


def _reference(key: bytes, site: str, hand_number: str, seat: int, index: int) -> str:
    if len(key) < 16 or not site or not hand_number:
        raise PrefixRefusal("missing_identity")
    identity = json.dumps([SCHEMA, VERSION, site, hand_number, "FLOP", seat, index], separators=(",", ":"))
    return hmac.new(key, identity.encode(), hashlib.sha256).hexdigest()


def _public_action(action: Any, index: int) -> dict[str, Any]:
    return {"index": index, "street": action.street, "seat": action.position, "kind": action.kind,
            "added_cents": _cents(action.amount),
            "to_cents": _cents(action.to) if action.to is not None else None}


@dataclass(frozen=True)
class ClosingPrefix:
    """Public facts and a separate local lookup value."""

    public: dict[str, Any]
    database_hand_id: int | None


@dataclass
class _Prepared:  # pylint: disable=too-many-instance-attributes
    review: Any
    table: _Table
    position: dict[str, str]
    seat_no: dict[str, int]
    stacks: dict[str, Decimal]
    order: list[str]
    posts: list[dict[str, Any]]
    actions: list[dict[str, Any]]


def _validate_raise(raw: tuple, amount: Decimal, call: Decimal, increment: Decimal) -> None:
    try:
        raise_by, called = Decimal(str(raw[2])), Decimal(str(raw[4]))
    except (IndexError, ArithmeticError, ValueError) as exc:
        raise PrefixRefusal("ambiguous_amount") from exc
    if raise_by != increment or called != call or raise_by + called != amount:
        raise PrefixRefusal("ambiguous_amount")


def _validate_action_size(action: Any, kind: str, call: Decimal, behind: Decimal,
                          old_level: Decimal, maximum_added: Decimal) -> None:
    if (action.all_in and behind != 0) or (kind == "bets" and old_level != 0):
        raise PrefixRefusal("ambiguous_amount")
    if kind == "checks" and call:
        raise PrefixRefusal("ambiguous_amount")
    if kind == "calls" and (not call or action.amount != min(call, action.amount + behind)):
        raise PrefixRefusal("ambiguous_amount")
    if kind in ("bets", "raises") and action.to is None:
        raise PrefixRefusal("ambiguous_amount")
    if kind in ("bets", "raises") and action.amount > maximum_added:
        raise PrefixRefusal("over_pot")


def _advance(table: _Table, raw: tuple, index: int, street: str, queue: list[str],
             order: list[str], minimum: Decimal) -> tuple[Any, list[str], Decimal]:
    if not raw or len(raw) < 2 or not queue or raw[0] != queue[0]:
        raise PrefixRefusal("missing_or_unordered_actions")
    player, kind = raw[:2]
    call = max(Decimal(0), table.level - table.contributed[player])
    old_level = table.level
    maximum_added = table.pot + 2 * call
    try:
        action = table.act(raw, index, street)
    except (HandReviewError, IndexError, TypeError, ArithmeticError, ValueError) as exc:
        raise PrefixRefusal("ambiguous_amount") from exc
    _validate_action_size(action, kind, call, table.behind[player], old_level, maximum_added)
    if kind == "raises":
        _validate_raise(raw, action.amount, call, table.level - old_level)
    if kind in ("bets", "raises"):
        increment = table.level - old_level
        if increment <= 0 or (increment < minimum and table.behind[player] != 0):
            raise PrefixRefusal("ambiguous_amount")
        minimum = max(minimum, increment)
        pivot = order.index(player)
        queue = order[pivot + 1:] + order[:pivot]
    else:
        queue = queue[1:]
    queue = [name for name in queue if name not in table.folded and table.behind[name] > 0]
    live_with_chips = [name for name in table.in_hand() if table.behind[name] > 0]
    if len(live_with_chips) == 1 and table.contributed[live_with_chips[0]] >= table.level:
        queue = []
    return action, queue, minimum


def _validate_hand(hand: Any, hero: str) -> None:
    if not hero or getattr(hand, "hero", None) != hero:
        raise PrefixRefusal("hero_outside_scope")
    gametype = getattr(hand, "gametype", {}) or {}
    if (gametype.get("category"), gametype.get("limitType"), gametype.get("type")) != ("omahahi", "pl", "ring"):
        raise PrefixRefusal("unsupported_game")
    if int(getattr(hand, "runItTimes", 0) or 0) >= 2:
        raise PrefixRefusal("multiple_boards")
    if getattr(hand, "cashOutAmounts", None) or getattr(hand, "cashOutFees", None):
        raise PrefixRefusal("cash_out")
    if getattr(hand, "bombPot", 0) or getattr(hand, "splashPot", 0):
        raise PrefixRefusal("unsupported_posts")


def _prepare(hand: Any, hero: str) -> _Prepared:
    _validate_hand(hand, hero)
    try:
        review = build_hand_review(hand, hero=hero)
    except HandReviewError as exc:
        raise PrefixRefusal("preflop_" + exc.code) from exc
    if len(review.currency) != 3 or not review.currency.isascii() or not review.currency.isalpha():
        raise PrefixRefusal("unknown_currency")
    names = {int(player[0]): player[1] for player in hand.players}
    position = {names[seat.seat_no]: seat.position for seat in review.seats}
    seat_no = {names[seat.seat_no]: seat.seat_no for seat in review.seats}
    stacks = {names[seat.seat_no]: seat.stack for seat in review.seats}
    table = _Table(position, seat_no, hero, stacks)
    posts = list(hand.actions.get("BLINDSANTES", []) or [])
    table.post(posts)
    public_posts = [{"seat": position[post[0]], "kind": post[1], "added_cents": _cents(Decimal(str(post[2])))}
                    for post in posts]
    pre_order = [names[seat.seat_no] for seat in review.seats]
    queue = [name for name in pre_order if table.behind[name] > 0]
    prefix: list[dict[str, Any]] = []
    minimum = review.big_blind
    for raw in hand.actions.get("PREFLOP", []) or []:
        action, queue, minimum = _advance(table, raw, len(prefix), "PREFLOP", queue, pre_order, minimum)
        prefix.append(_public_action(action, len(prefix)))
    if queue or len(table.in_hand()) < 2:
        raise PrefixRefusal("missing_or_unordered_actions")
    contributions = sorted(table.contributed.values(), reverse=True)
    if len(contributions) > 1 and contributions[0] != contributions[1]:
        raise PrefixRefusal("ambiguous_return")
    table.new_street()
    return _Prepared(review, table, position, seat_no, stacks, pre_order, public_posts, prefix)


def _closing_public(state: _Prepared, hero: str, key: bytes, index: int, board: tuple[str, ...],
                    call: Decimal) -> ClosingPrefix:
    table, stacks, review = state.table, state.stacks, state.review
    if table.behind[hero] < call:
        raise PrefixRefusal("side_pot_or_return")
    totals = {name: stacks[name] - table.behind[name] + (call if name == hero else 0)
              for name in table.in_hand()}
    if len(set(totals.values())) != 1 or any(
        stacks[name] - table.behind[name] > min(totals.values()) for name in table.folded
    ):
        raise PrefixRefusal("side_pot_or_return")
    reference = _reference(key, review.site, review.site_hand_no, state.seat_no[hero], index)
    public = {
        "schema": SCHEMA, "version": VERSION, "decision_id": reference, "street": "FLOP",
        "actor": state.position[hero], "flop_action_index": index, "board": list(board),
        "hero_cards": list(review.hero_cards), "unit": "currency_cents",
        "currency": review.currency, "posts": state.posts,
        "small_blind_cents": _cents(review.small_blind), "big_blind_cents": _cents(review.big_blind),
        "gross_pot_cents": _cents(table.pot), "to_call_cents": _cents(call),
        "legal_options": ["fold", "call"],
        "pot_after_call_cents": _cents(table.pot + call), "actions": state.actions,
        "seats": [{"seat": state.position[name], "eligible": name not in table.folded,
                   "total_cents": _cents(stacks[name] - table.behind[name]),
                   "street_cents": _cents(table.contributed[name]),
                   "behind_cents": _cents(table.behind[name])} for name in state.order],
    }
    return ClosingPrefix(public, review.fpdb_hand_id)


def extract_closing_prefix(hand: Any, *, hero: str, key: bytes) -> ClosingPrefix:
    """Read only the actions and cards available before Hero's closing flop decision."""
    state = _prepare(hand, hero)
    table = state.table
    board = tuple(str(card) for card in (getattr(hand, "board", {}) or {}).get("FLOP", []) or [])
    cards = board + state.review.hero_cards
    if (len(board) != 3 or len(set(cards)) != 7
            or any(len(card) != 2 or card[0] not in "23456789TJQKA" or card[1] not in "cdhs" for card in cards)):
        raise PrefixRefusal("missing_or_invalid_board")
    order = (state.order[::-1] if len(state.order) == 2
             else state.order[-2:] + state.order[:-2])
    queue = [name for name in order if name not in table.folded and table.behind[name] > 0]
    minimum = state.review.big_blind
    for index, raw in enumerate(hand.actions.get("FLOP", []) or []):
        if not raw or not queue or raw[0] != queue[0]:
            raise PrefixRefusal("missing_or_unordered_actions")
        actor = raw[0]
        call = max(Decimal(0), table.level - table.contributed[actor])
        others = [name for name in table.in_hand() if name != actor]
        if actor == hero and call > 0 and others and all(table.behind[name] == 0 for name in others):
            return _closing_public(state, hero, key, index, board, call)
        action, queue, minimum = _advance(table, raw, len(state.actions), "FLOP", queue, order, minimum)
        state.actions.append(_public_action(action, len(state.actions)))
    raise PrefixRefusal("no_closing_decision")


def export_closing_prefixes(hand_ids: Iterable[int], load_hand: Callable[[int], Any], *,
                            hero: str, key: bytes) -> tuple[dict[str, Any], dict[str, int]]:
    """Export an explicitly scoped list once per source decision. Keep the lookup local."""
    if len(key) < 16:
        raise ValueError("A local key of at least 16 bytes is required")
    seen_hands: set[int] = set()
    decisions: dict[str, dict[str, Any]] = {}
    lookup: dict[str, int] = {}
    skipped: Counter[str] = Counter()
    eligible = 0
    for hand_id in sorted(hand_ids):
        if not isinstance(hand_id, int) or isinstance(hand_id, bool) or hand_id < 1:
            raise ValueError("A positive database hand ID is required")
        if hand_id in seen_hands:
            skipped["duplicate_hand"] += 1
            continue
        seen_hands.add(hand_id)
        hand = load_hand(hand_id)
        if hand is None:
            skipped["missing_hand"] += 1
            continue
        try:
            result = extract_closing_prefix(hand, hero=hero, key=key)
        except PrefixRefusal as exc:
            skipped[str(exc)] += 1
            continue
        eligible += 1
        reference = result.public["decision_id"]
        if reference in decisions:
            skipped["duplicate_decision"] += 1
            continue
        decisions[reference] = result.public
        lookup[reference] = hand_id
    document = {"schema": SCHEMA, "version": VERSION,
                "decisions": [decisions[key] for key in sorted(decisions)],
                "coverage": {"hands_in_scope": len(seen_hands), "exported": len(decisions), "eligible": eligible,
                             "skipped": dict(sorted(skipped.items()))}}
    return document, lookup


def prefix_bytes(document: dict[str, Any]) -> bytes:
    """Canonical UTF-8 bytes for hashing and offline transfer."""
    return (json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()
