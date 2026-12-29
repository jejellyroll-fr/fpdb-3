"""Scoped identities for reviewed hand-history batches (#1627).

Callers supply parser-observed seats and verified private-deal Hero evidence.
This module does not parse or rewrite text and never persists a reverse map.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fpdb_3_legacy.anonymize_hh import Parsed


class IdentityConflict(ValueError):
    """A redacted identity error that prevents publication."""


@dataclass(frozen=True, order=True)
class IdentityScope:
    """An explicitly identified room/account pair. Never infer it from a seat."""

    room: str
    account: str


@dataclass(frozen=True)
class HandIdentities:
    """Identity evidence from one parsed hand, including action-only names."""

    scope: IdentityScope
    seats: tuple[tuple[int, str], ...]
    event_names: tuple[str, ...] = ()
    private_hero: str | None = None


@dataclass(frozen=True)
class ScopedAliases:
    """Private, in-memory aliases. Do not include this object in diagnostics."""

    names: dict[tuple[IdentityScope, str], str] = field(repr=False)

    def alias(self, scope: IdentityScope, name: str) -> str:
        """Return a previously allocated alias; unknown identities fail closed."""
        try:
            return self.names[scope, name]
        except KeyError:
            raise IdentityConflict("unknown player identity") from None


def _check_hand(hand: HandIdentities) -> set[str]:
    if not hand.scope.room or not hand.scope.account:
        raise IdentityConflict("missing account scope")
    seats: dict[int, str] = {}
    occupants: dict[str, int] = {}
    for seat, name in hand.seats:
        if seat <= 0 or not name.strip():
            raise IdentityConflict("invalid seat identity")
        if (seat in seats and seats[seat] != name) or (name in occupants and occupants[name] != seat):
            raise IdentityConflict("conflicting seat identities")
        seats[seat] = name
        occupants[name] = seat
    if hand.private_hero and hand.private_hero not in occupants:
        raise IdentityConflict("private deal does not match an occupied seat")
    if any(not name.strip() for name in hand.event_names):
        raise IdentityConflict("invalid event identity")
    return set(occupants) | set(hand.event_names)


def identities_from_pokerstars(parsed: Parsed, scope: IdentityScope) -> tuple[HandIdentities, ...]:
    """Adapt observed PokerStars seats and private deals from the existing parser.

    Other rooms require their own verified private-deal semantics. An
    incomplete parse cannot supply identities for a publishable batch.
    """
    if scope.room != "PokerStars" or parsed.failed:
        raise IdentityConflict("unsupported or incomplete identity evidence")
    result = []
    observed_tokens = set()
    for hand in parsed.hands:
        token = getattr(hand, "seat_observation_token", None)
        if token not in parsed.seat_evidence_by_hand or token in observed_tokens:
            raise IdentityConflict("missing hand identity evidence")
        observed_tokens.add(token)
        evidence = parsed.seat_evidence_by_hand[token]
        seats = tuple((seat, name) for seat, name in evidence if seat is not None)
        events = tuple(name for seat, name in evidence if seat is None)
        # PokerStars marks only the private initial deal as dealt.
        hero = hand.hero if hand.hero and hand.hero in hand.dealt else None
        result.append(HandIdentities(scope, seats, events, hero))
    if observed_tokens != set(parsed.seat_evidence_by_hand):
        raise IdentityConflict("unmatched hand identity evidence")
    return tuple(result)


def build_scoped_aliases(
    hands: Iterable[HandIdentities],
    *,
    selected_heroes: Mapping[IdentityScope, str] | None = None,
    account_heroes: Mapping[IdentityScope, str] | None = None,
) -> ScopedAliases:
    """Reconcile trusted evidence before allocating any aliases.

    A missing private deal does not establish a Hero. Explicit selections and
    account evidence must agree with private deals in their own scope. The
    caller is responsible for authenticating account evidence.
    """
    names: dict[IdentityScope, set[str]] = {}
    seated: dict[IdentityScope, set[str]] = {}
    heroes: dict[IdentityScope, str] = {}

    def record_hero(scope: IdentityScope, name: str) -> None:
        if not name.strip() or (scope in heroes and heroes[scope] != name):
            raise IdentityConflict("conflicting hero evidence")
        heroes[scope] = name

    for hand in hands:
        observed = _check_hand(hand)
        names.setdefault(hand.scope, set()).update(observed)
        seated.setdefault(hand.scope, set()).update(name for _, name in hand.seats)
        if hand.private_hero:
            record_hero(hand.scope, hand.private_hero)

    for evidence in (selected_heroes or {}, account_heroes or {}):
        for scope, name in evidence.items():
            if name not in seated.get(scope, set()):
                raise IdentityConflict("hero evidence has no matching seat")
            record_hero(scope, name)

    return _allocate_aliases(names, heroes)


def _allocate_aliases(names: dict[IdentityScope, set[str]], heroes: dict[IdentityScope, str]) -> ScopedAliases:
    reserved = {name.casefold() for group in names.values() for name in group}
    used: set[str] = set()
    aliases: dict[tuple[IdentityScope, str], str] = {}
    hero_number = player_number = 0

    def allocate(hero: bool) -> str:
        nonlocal hero_number, player_number
        while True:
            if hero:
                hero_number += 1
                candidate = "Hero" if hero_number == 1 else f"Hero{hero_number}"
            else:
                player_number += 1
                candidate = f"Player{player_number:04d}"
            folded = candidate.casefold()
            if folded not in reserved and folded not in used:
                used.add(folded)
                return candidate

    for scope in sorted(names):
        for name in sorted(names[scope], key=lambda value: (value.casefold(), value)):
            aliases[scope, name] = allocate(heroes.get(scope) == name)
    return ScopedAliases(aliases)
