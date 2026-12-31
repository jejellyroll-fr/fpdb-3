"""Reconstruct one draw from observed cards without inferring hidden cards."""

from __future__ import annotations

import re
from dataclasses import dataclass

_CARD = re.compile(r"[2-9TJQKA][cdhs]")
UNKNOWN = "0x"


class DrawExchangeExportWarning(UserWarning):
    """The destination cannot express the observed partial exchange."""


@dataclass(frozen=True)
class DrawExchangeKey:
    hand: str
    variant: str
    player: str
    draw: str


@dataclass(frozen=True)
class DrawExchange:
    key: DrawExchangeKey
    count: int | None
    explicit_pat: bool
    kept: tuple[str, ...]
    replacements: tuple[str, ...]
    discarded: tuple[str, ...]
    source_actions: tuple[int, ...]


def _validate_cards(*groups: tuple[str, ...] | None) -> None:
    for group in groups:
        if group is not None and (
            any(not isinstance(c, str) or not _CARD.fullmatch(c) for c in group) or len(set(group)) != len(group)
        ):
            raise ValueError("invalid_draw_cards")


def _kept_cards(
    previous: tuple[str, ...] | None, discarded: tuple[str, ...], kept: tuple[str, ...] | None, count: int
) -> tuple[str, ...] | None:
    if previous is None:
        return kept
    if not set(discarded) <= set(previous):
        raise ValueError("discard_not_in_previous")
    if discarded and len(discarded) == count:
        observed = tuple(c for c in previous if c not in discarded)
        if kept is not None and set(kept) != set(observed):
            raise ValueError("conflicting_kept_cards")
        return observed
    if count == 0:
        if kept is not None and set(kept) != set(previous):
            raise ValueError("conflicting_kept_cards")
        return previous
    if kept is not None and not set(kept) <= set(previous):
        raise ValueError("conflicting_kept_cards")
    return kept


def _validate_exchange_identity(count: int | None, hand_size: int, source_actions: tuple[int, ...]) -> None:
    if not isinstance(hand_size, int) or isinstance(hand_size, bool) or hand_size not in (4, 5):
        raise ValueError("invalid_draw_count")
    if count is not None and (not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= hand_size):
        raise ValueError("invalid_draw_count")
    if (any(not isinstance(n, int) or isinstance(n, bool) or n <= 0 for n in source_actions)
            or len(set(source_actions)) != len(source_actions)):
        raise ValueError("invalid_draw_source_actions")


def reconstruct_exchange(
    key: DrawExchangeKey,
    *,
    count: int | None,
    hand_size: int,
    previous: tuple[str, ...] | None = None,
    discarded: tuple[str, ...] = (),
    replacements: tuple[str, ...] = (),
    kept: tuple[str, ...] | None = None,
    explicit_pat: bool = False,
    source_actions: tuple[int, ...] = (),
) -> DrawExchange:
    """Pair observed discard and replacement facts for one player and draw.

    Unknown slots remain unknown. A missing count does not establish a pat.
    A discarded card may be drawn again when the observations permit it.
    """
    _validate_exchange_identity(count, hand_size, source_actions)
    if explicit_pat and count != 0:
        raise ValueError("conflicting_pat_count")
    _validate_cards(previous, discarded, replacements, kept)
    if count is None:
        if discarded or replacements or kept is not None:
            raise ValueError("missing_draw_count")
        return DrawExchange(key, None, False, (), (), (), source_actions)
    if len(discarded) > count or len(replacements) > count:
        raise ValueError("draw_count_mismatch")
    if previous is not None and len(previous) != hand_size:
        raise ValueError("invalid_previous_hand")
    if kept is not None and len(kept) != hand_size - count:
        raise ValueError("invalid_kept_count")
    kept = _kept_cards(previous, discarded, kept, count)
    if kept is not None and (set(kept) & set(discarded) or set(kept) & set(replacements)):
        raise ValueError("conflicting_kept_cards")
    return DrawExchange(
        key,
        count,
        explicit_pat,
        kept if kept is not None else (UNKNOWN,) * (hand_size - count),
        replacements + (UNKNOWN,) * (count - len(replacements)),
        discarded,
        source_actions,
    )
