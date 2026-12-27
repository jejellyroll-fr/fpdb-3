"""Opt-in statistical projections over existing factual and legal decisions.

These contracts are independent of PT4 and do not change persisted counters.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, TypeGuard

from fpdb_3_legacy.player_situations import DecisionContext, PlayerSituation, decision_contexts, enumerate_situations
from fpdb_3_legacy.raise_eligibility import BettingDecision


@dataclass(frozen=True)
class FoldAfterOpenDecision:
    """One Fold-to-3Bet-after-open projection, retaining its source facts."""

    situation: PlayerSituation
    legality: DecisionContext | None
    event: bool | None
    opportunity: bool | None
    exclusion_reason: str | None

    @property
    def can_raise(self) -> bool | None:
        """Raise rights are independent of the ability to fold."""
        return self.legality.can_raise if self.legality is not None else None


def fold_to_3bet_after_open(situation: PlayerSituation, legality: DecisionContext | None) -> FoldAfterOpenDecision:
    """Project an opener facing the third bet, using the existing situation rules.

    A fold opportunity requires a supported legal fold. Missing legal evidence
    stays unknown. A legal raise is not required for a fold opportunity.
    This is a separate opt-in contract, not the historical f_3bet or PT4.
    """
    if legality is not None and (legality.hand_id, legality.player_id, legality.street, legality.action_no) != (
        situation.hand_id,
        situation.player,
        situation.street,
        situation.action_no,
    ):
        raise ValueError("situation and legal decision identities differ")

    if situation.street != 0 or not {"facing_3bet", "opener_vs_3bet"}.issubset(situation.labels):
        return FoldAfterOpenDecision(situation, legality, False, False, "OUTSIDE_CONTRACT")
    if situation.game != "holdem" or situation.limit_type != "nl":
        return FoldAfterOpenDecision(situation, legality, None, None, "UNSUPPORTED_BETTING_STRUCTURE")
    if legality is not None and (
        legality.variant,
        legality.to_call,
        legality.facing_action,
        legality.facing_player,
        legality.facing_all_in,
    ) != (
        situation.game,
        situation.to_call,
        situation.facing_action,
        situation.facing_player,
        situation.facing_all_in,
    ):
        raise ValueError("situation and legal context facts differ")
    if legality is None or legality.can_fold is None or not legality.rule_provenance:
        return FoldAfterOpenDecision(situation, legality, None, None, "LEGALITY_UNKNOWN")
    if not legality.can_fold:
        unavailable = None if situation.response == "fold" else False
        reason = "RESPONSE_UNSUPPORTED" if unavailable is None else "FOLD_UNAVAILABLE"
        return FoldAfterOpenDecision(situation, legality, unavailable, unavailable, reason)
    response_supported = situation.to_call > 0 and (
        situation.response == "fold"
        or (situation.response == "call" and legality.can_call is True)
        or (situation.response == "raise" and legality.can_raise is True)
    )
    if not response_supported:
        return FoldAfterOpenDecision(situation, legality, None, None, "RESPONSE_UNSUPPORTED")
    return FoldAfterOpenDecision(situation, legality, situation.response == "fold", True, None)


def _is_source_int(value: Any) -> TypeGuard[int]:
    """Accept only built-in integers, excluding booleans and int subclasses."""
    value_type = type(value)
    return value_type is int


def _same_source_type(left: Any, right: Any) -> bool:
    """Compare actual types, even when an object overrides __class__."""
    left_type, right_type = type(left), type(right)
    return left_type is right_type


def _ordered_action_rows(actions: Any) -> list[dict[str, Any]]:
    if isinstance(actions, dict):
        for key, row in actions.items():
            if not _is_source_int(key) or not isinstance(row, dict) or key != row.get("actionNo"):
                raise ValueError("action mapping key differs from actionNo")
        return [actions[key] for key in sorted(actions)]
    if isinstance(actions, (list, tuple)):
        return list(actions)
    raise ValueError("action rows required")


def _strict_action_rows(actions: Any) -> list[dict[str, Any]]:
    """Validate source numbers before the legacy walker can normalize them."""
    rows = _ordered_action_rows(actions)
    previous = 0
    street_counts: dict[int, int] = {}
    previous_street = -1
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("action row must be a mapping")
        number = row.get("actionNo")
        street = row.get("street")
        if not _is_source_int(number) or number <= previous:
            raise ValueError("ambiguous decision identity: actionNo must be a positive, strictly increasing integer")
        if number != previous + 1:
            raise ValueError("incomplete source actionNo sequence")
        if not _is_source_int(street) or street < -1 or street < previous_street:
            raise ValueError("invalid action street order")
        index = street_counts.get(street, 0) + 1
        if "streetActionNo" in row and (not _is_source_int(row["streetActionNo"]) or row["streetActionNo"] != index):
            raise ValueError("streetActionNo differs from source street index")
        street_counts[street] = index
        previous, previous_street = number, street
    return rows


@dataclass(frozen=True)
class _FoldPrefix:
    raises: tuple[str, ...]
    live_price: int | None
    commitments: dict[str, int]
    last_raise_action: int | None
    remaining: dict[str, int]


def _fold_post(row: dict[str, Any], committed: dict[str, int], price: int | None) -> int:
    amount = row.get("amount")
    if not _is_source_int(amount) or amount <= 0:
        raise ValueError("blind amount must be positive source evidence")
    player = row["player"]
    committed[player] = committed.get(player, 0) + amount
    return max(price or 0, committed[player])


def _fold_raise(row: dict[str, Any], committed: dict[str, int], price: int | None) -> int:
    target = row.get("raiseTo")
    player = row["player"]
    if not _is_source_int(target) or target <= 0:
        raise ValueError("raiseTo must be a positive source amount")
    if price is not None and target <= price:
        raise ValueError("aggression does not increase the live price")
    committed[player] = target
    return target


def _fold_call(row: dict[str, Any], committed: dict[str, int], price: int) -> None:
    amount = row.get("amount")
    player = row["player"]
    owed = max(0, price - committed.get(player, 0))
    if not _is_source_int(amount) or amount <= 0 or amount > owed or (amount < owed and row.get("allIn") is not True):
        raise ValueError("call amount differs from source price")
    committed[player] = committed.get(player, 0) + amount


def _fold_preflop_action(row: dict[str, Any], committed: dict[str, int], price: int, remaining: int | None) -> int:
    player, word = row["player"], row.get("actionType")
    if "toCall" in row:
        to_call = row["toCall"]
        expected = max(0, price - committed.get(player, 0))
        if remaining is not None:
            expected = min(expected, remaining)
        if not _is_source_int(to_call) or to_call != expected:
            raise ValueError("toCall differs from source price")
    if word in ("raises", "bets", "completes"):
        return _fold_raise(row, committed, price)
    if word == "calls":
        _fold_call(row, committed, price)
    elif word not in ("folds", "checks"):
        raise ValueError("unsupported preflop source action")
    return price


def _source_stacks(players: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Read starting stacks independently of the action's payable price."""
    remaining: dict[str, int] = {}
    for name, player in players.items():
        stack = player.get("startCash")
        if stack is not None:
            if not _is_source_int(stack) or stack < 0:
                raise ValueError("startCash must be a nonnegative source amount")
            remaining[name] = stack
    return remaining


def _consume_stack(row: dict[str, Any], before: int, committed: dict[str, int], remaining: dict[str, int]) -> None:
    player = row["player"]
    spent = committed.get(player, 0) - before
    if row.get("actionType") == "ante":
        amount = row.get("amount")
        if not _is_source_int(amount) or amount < 0:
            raise ValueError("ante must be a nonnegative source amount")
        spent = amount
    if player in remaining:
        if spent < 0 or spent > remaining[player]:
            raise ValueError("action exceeds source stack")
        remaining[player] -= spent


def _net_ante_row(row: dict[str, Any], antes: dict[str, int]) -> dict[str, Any]:
    player = row["player"]
    if row.get("actionType") != "ante" or player not in antes:
        return row
    amount = min(row["amount"], antes[player])
    if amount < 0:
        raise ValueError("invalid net ante")
    antes[player] -= amount
    return {**row, "amount": amount}


def _fold_prefix(
    rows: list[dict[str, Any]],
    stop: int,
    players: dict[str, dict[str, Any]] | None = None,
    big_blind: int = 0,
    net_antes: dict[str, int] | None = None,
) -> _FoldPrefix:
    """Replay source amounts in cents up to, and excluding, the decision."""
    raises: list[str] = []
    committed: dict[str, int] = {}
    remaining = _source_stacks(players or {})
    antes = dict(net_antes or {})
    price: int | None = None
    live_blind = False
    small_blind = False
    last_raise_action = None
    for row in rows[:stop]:
        street, word, player = row["street"], row.get("actionType"), row.get("player")
        if street not in (-1, 0):
            continue
        if not isinstance(player, str) or not player:
            raise ValueError("source action requires a player")
        before = committed.get(player, 0)
        if word in ("small blind", "big blind", "button blind", "straddle"):
            if street != -1:
                raise ValueError("blind must precede preflop decisions")
            price = _fold_post(row, committed, price)
            live_blind |= word in ("big blind", "button blind")
            small_blind |= word == "small blind"
        elif street == 0:
            if price is None or not all((live_blind, small_blind)):
                raise ValueError("small and live big blind required to establish preflop price")
            price = max(price, big_blind)
            if word in ("raises", "bets", "completes"):
                raises.append(player)
                last_raise_action = row["actionNo"]
            price = _fold_preflop_action(row, committed, price, remaining.get(player))
        elif word != "ante":
            raise ValueError("unsupported forced source action")
        _consume_stack(_net_ante_row(row, antes), before, committed, remaining)
    return _FoldPrefix(tuple(raises), price if live_blind else None, committed, last_raise_action, remaining)


def _validate_opener_active(rows: list[dict[str, Any]], player: str) -> None:
    """An opener cannot respond after folding, going all-in or already responding."""
    opened = False
    for row in rows:
        if row.get("player") != player or row["street"] not in (-1, 0):
            continue
        word = row.get("actionType")
        if row.get("allIn") in (True, 1) or word == "folds":
            raise ValueError("opener folded or all-in before decision")
        if row["street"] == 0 and word in ("raises", "bets", "completes", "calls", "checks"):
            if opened:
                raise ValueError("opener already acted after opening")
            opened = word in ("raises", "bets", "completes")


def _validate_blind_amounts(
    situation: PlayerSituation,
    rows: list[dict[str, Any]],
    players: dict[str, dict[str, Any]] | None = None,
    net_antes: dict[str, int] | None = None,
) -> None:
    remaining = _source_stacks(players or {})
    antes = dict(net_antes or {})
    for previous in rows:
        if previous["street"] != -1:
            continue
        action_type = previous.get("actionType")
        if not isinstance(action_type, str):
            raise ValueError("forced source action requires a type")
        expected = {
            "small blind": situation.small_blind,
            "big blind": situation.big_blind,
            "button blind": situation.big_blind,
        }.get(action_type)
        player = previous["player"]
        if expected is not None:
            payable = min(expected, remaining[player]) if player in remaining else expected
            if expected <= 0 or not _is_source_int(previous.get("amount")) or previous["amount"] != payable:
                raise ValueError("blind amount differs from nominal source price")
        if player in remaining:
            amount = previous["amount"]
            if action_type == "ante" and player in antes:
                amount = min(amount, antes[player])
                antes[player] -= amount
            remaining[player] -= amount


def _validate_fold_level(
    situation: PlayerSituation,
    row: dict[str, Any],
    prefix: _FoldPrefix,
    rows: list[dict[str, Any]],
    players: dict[str, dict[str, Any]],
    net_antes: dict[str, int] | None = None,
) -> None:
    """Cross-check labels and counters against independent ordered aggression."""
    _validate_opener_active(rows, situation.player)
    _validate_blind_amounts(situation, rows, players, net_antes)
    raises = prefix.raises
    if len(raises) != 2 or not {"facing_3bet", "opener_vs_3bet"}.issubset(situation.labels):
        raise ValueError("fold level differs from source raise prefix")
    if (raises[0], raises[-1]) != (situation.player, situation.facing_player) or raises[-1] == situation.player:
        raise ValueError("fold level differs from source raise prefix")
    if (situation.first_aggressor, situation.previous_raiser) != (raises[0], raises[0]):
        raise ValueError("fold level differs from source raise prefix")
    if (situation.facing_action, situation.bet_level_faced) != ("raises", 3):
        raise ValueError("fold level differs from source raise prefix")
    if "raiserCount" in row and (not _is_source_int(row["raiserCount"]) or row["raiserCount"] != len(raises)):
        raise ValueError("raiserCount differs from source raise prefix")
    _validate_raise_counts(rows)
    if prefix.live_price is not None and "toCall" in row:
        expected = max(0, prefix.live_price - prefix.commitments.get(situation.player, 0))
        if situation.player in prefix.remaining:
            expected = min(expected, prefix.remaining[situation.player])
        if not _is_source_int(row["toCall"]) or row["toCall"] != expected:
            raise ValueError("toCall differs from source raise prefix")


def _validate_raise_counts(rows: list[dict[str, Any]]) -> None:
    count = 0
    for previous in rows:
        if previous["street"] != 0:
            continue
        if "raiserCount" in previous and (
            not _is_source_int(previous["raiserCount"]) or previous["raiserCount"] != count
        ):
            raise ValueError("raiserCount differs from source raise prefix")
        if previous.get("actionType") in ("raises", "bets", "completes"):
            count += 1


def _source_fold_candidate(rows: list[dict[str, Any]], stop: int, player: str) -> bool:
    """Find a possible opener response without relying on stored labels or counters."""
    aggressors = [
        row.get("player")
        for row in rows[:stop]
        if row["street"] == 0 and row.get("actionType") in ("raises", "bets", "completes")
    ]
    return len(aggressors) == 2 and aggressors[0] == player and aggressors[-1] != player


def _validate_right_identity(key: tuple[int, str, int, int, int], legal: Any, situation: PlayerSituation) -> None:
    for attr, expected in zip(("hand_id", "player_id", "street", "street_action_index", "action_no"), key):
        if hasattr(legal, attr):
            actual = getattr(legal, attr)
            if not _same_source_type(actual, expected) or actual != expected:
                raise ValueError(f"legal {attr} differs from decision key")
    if hasattr(legal, "player") and legal.player != key[1]:
        raise ValueError("legal player differs from decision key")
    for attr, expected in (
        ("variant", situation.game),
        ("facing_action", situation.facing_action),
        ("facing_player", situation.facing_player),
        ("facing_all_in", situation.facing_all_in),
    ):
        if hasattr(legal, attr) and getattr(legal, attr) != expected:
            raise ValueError(f"legal {attr} differs from source prefix")


def _fold_source_seats(hand: Any) -> dict[str, int]:
    verified = getattr(hand, "_verified_source_seats", None)
    seats: dict[str, int] = {}
    for seat in getattr(hand, "_source_seats", ()):
        if len(seat) < 2:
            raise ValueError("invalid source seat")
        number, name = seat[0], str(seat[1])
        if verified is not None:
            number = verified.get(name)
            if number is None:
                continue
        if not _is_source_int(number) or number <= 0 or number in seats.values() or name in seats:
            raise ValueError("invalid source seat")
        seats[name] = number
    return seats


def _validate_right_source(hand: Any, key: tuple[int, str, int, int, int], legal: Any, prefix: _FoldPrefix) -> None:
    """Check a producer's nested source identity when it is available."""
    source_id = getattr(legal, "source_id", None)
    facing_seat = getattr(legal, "facing_seat", None)
    facing_action = getattr(legal, "facing_source_action", None)
    if source_id is None and facing_seat is None and facing_action is None:
        return
    seats = _fold_source_seats(hand)
    expected = (
        ("room", getattr(hand, "sitename", None)),
        ("hand", str(getattr(hand, "handid", ""))),
        ("variant", "NLHE"),
        ("seat", seats.get(key[1])),
        ("street", "preflop"),
        ("source_action", key[4]),
    )
    if source_id is not None:
        for attr, value in expected:
            actual = getattr(source_id, attr, None)
            if value is None or not _same_source_type(actual, value) or actual != value:
                raise ValueError(f"legal source_id {attr} differs from source decision")
    for attr, actual, value in (
        ("facing_seat", facing_seat, seats.get(prefix.raises[-1]) if prefix.raises else None),
        ("facing_source_action", facing_action, prefix.last_raise_action),
    ):
        if actual is not None and (value is None or not _same_source_type(actual, value) or actual != value):
            raise ValueError(f"legal {attr} differs from source decision")


def _validate_right_flags(legal: Any) -> None:
    for attr in ("can_check", "can_bet", "can_call", "can_fold", "can_raise", "can_complete"):
        value = getattr(legal, attr, None)
        value_type = type(value)
        if value is not None and value_type is not bool:
            raise ValueError(f"legal {attr} must be bool or None")
    provenance = getattr(legal, "rule_provenance", None)
    if provenance is not None:
        provenance_type = type(provenance)
        if not issubclass(provenance_type, str) or not str.strip(provenance):
            raise ValueError("legal rule_provenance must be nonempty text")
    remaining = getattr(legal, "remaining_stack", None)
    if getattr(legal, "can_fold", None) is True and remaining is not None:
        if not isinstance(remaining, Decimal) or not remaining.is_finite() or remaining <= 0:
            raise ValueError("legal fold requires a positive remaining stack")


def _validate_right_amounts(
    key: tuple[int, str, int, int, int], legal: Any, row: dict[str, Any], prefix: _FoldPrefix
) -> None:
    monetary_facts = (("live_price", prefix.live_price), ("street_commitment", prefix.commitments.get(key[1], 0)))
    if isinstance(legal, BettingDecision):
        full_price = (
            None if prefix.live_price is None else max(0, prefix.live_price - prefix.commitments.get(key[1], 0))
        )
        for attr, cents in (
            ("to_call", full_price),
            ("remaining_stack", prefix.remaining.get(key[1])),
            *monetary_facts,
        ):
            if cents is not None and getattr(legal, attr) != Decimal(cents) / 100:
                raise ValueError(f"legal {attr} differs from source prefix")
    elif isinstance(legal, DecisionContext):
        if "toCall" in row and legal.to_call != row["toCall"]:
            raise ValueError("legal to_call differs from source prefix")
        for attr, cents in monetary_facts:
            value = getattr(legal, attr)
            if value is not None and cents is not None and value != Decimal(cents) / 100:
                raise ValueError(f"legal {attr} differs from source prefix")
    elif any(hasattr(legal, attr) for attr in ("to_call", "live_price", "street_commitment")):
        raise ValueError("unsupported legal amount source")


def _validate_fold_rights(
    hand: Any,
    key: tuple[int, str, int, int, int],
    legal: Any,
    row: dict[str, Any],
    prefix: _FoldPrefix,
    situation: PlayerSituation,
) -> None:
    """Check evidence before context construction can overwrite its identity."""
    _validate_right_identity(key, legal, situation)
    _validate_right_source(hand, key, legal, prefix)
    _validate_right_flags(legal)
    _validate_right_amounts(key, legal, row, prefix)


def fold_to_3bet_after_open_for_hand(
    hand: Any,
    players: dict[str, dict[str, Any]],
    actions: Any,
    legal_decisions: dict[tuple[int, str, int, int, int], Any],
) -> tuple[tuple[tuple[int, str, int, int, int], FoldAfterOpenDecision], ...]:
    """Project using source-bound pre-action evidence for one NL Hold’em hand.

    Matching identities and available facts cannot establish snapshot provenance.
    The producer must supply rights from the same source snapshot.
    """
    if any(
        not isinstance(key, tuple)
        or len(key) != 5
        or not isinstance(key[1], str)
        or not key[1]
        or any(not _is_source_int(value) or value < 0 for value in (key[0], key[2], key[3], key[4]))
        for key in legal_decisions
    ):
        raise ValueError("canonical decision key required")
    rows = _strict_action_rows(actions)
    contexts = decision_contexts(hand, players, rows)
    by_key = {context.decision_key: context for context in contexts}
    if len(by_key) != len(contexts):
        raise ValueError("ambiguous decision identity")
    if not set(legal_decisions).issubset(by_key):
        raise ValueError("unmatched decision key")
    positions = {row["actionNo"]: index for index, row in enumerate(rows)}
    results = []
    for situation in enumerate_situations(hand, players, rows):
        if situation.street != 0:
            continue
        labeled = {"facing_3bet", "opener_vs_3bet"}.issubset(situation.labels)
        index = positions[situation.action_no]
        source_candidate = (
            situation.game == "holdem"
            and situation.limit_type == "nl"
            and _source_fold_candidate(rows, index, situation.player)
        )
        if not labeled and not source_candidate:
            continue
        key = (
            situation.hand_id,
            situation.player,
            situation.street,
            sum(row["street"] == 0 for row in rows[:index]),
            situation.action_no,
        )
        if key not in by_key:
            raise ValueError("missing decision identity")
        raw_antes = getattr(getattr(hand, "pot", None), "antes", None)
        net_antes = (
            {name: int(amount * 100) for name, amount in raw_antes.items()} if isinstance(raw_antes, dict) else None
        )
        prefix = _fold_prefix(rows, index, players, situation.big_blind, net_antes)
        _validate_fold_level(situation, rows[index], prefix, rows[:index], players, net_antes)
        legal = legal_decisions.get(key)
        context = by_key[key]
        if legal is not None:
            _validate_fold_rights(hand, key, legal, rows[index], prefix, situation)
            context = replace(
                context,
                can_check=getattr(legal, "can_check", None),
                can_bet=getattr(legal, "can_bet", None),
                can_call=getattr(legal, "can_call", None),
                can_fold=getattr(legal, "can_fold", None),
                can_raise=getattr(legal, "can_raise", None),
                can_complete=getattr(legal, "can_complete", None),
                rule_provenance=getattr(legal, "rule_provenance", None),
                remaining_stack=getattr(legal, "remaining_stack", None),
                live_price=getattr(legal, "live_price", None),
                street_commitment=getattr(legal, "street_commitment", None),
                last_full_raise=getattr(legal, "last_full_raise", None),
                full_bets_used=getattr(legal, "full_bets_used", None),
                cap=getattr(legal, "cap", None),
                eligibility_reason=getattr(legal, "reason", None),
            )
            if context.rule_provenance is None:
                context = replace(
                    context,
                    can_check=None,
                    can_bet=None,
                    can_call=None,
                    can_fold=None,
                    can_raise=None,
                    can_complete=None,
                )
        results.append((key, fold_to_3bet_after_open(situation, context)))
    return tuple(results)
