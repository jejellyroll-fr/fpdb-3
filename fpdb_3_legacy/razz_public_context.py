"""Prefix-safe public-card classification helpers for standard A-5 Razz.

These helpers accept only cards exposed by the decision prefix. They never
inspect a player's private cards or later streets. Rule v1 treats Ace through
Eight as low and Nine through King as high; this is an analysis classification,
not a hand-qualification rule.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol, cast

from fpdb_3_legacy import Card

RULE_VERSION = "razz-a5-public-ranks-v1"

_RANKS = {"A": 1, **{str(rank): rank for rank in range(2, 10)}, "T": 10, "J": 11, "Q": 12, "K": 13}
_RAZZ_EXPOSED_STREETS = ("THIRD", "FOURTH", "FIFTH", "SIXTH")


def public_rank(card: str | None) -> int | None:
    """Return A=1..K=13 for a single exposed card; unknown/malformed => None."""
    if not isinstance(card, str) or len(card) != 2:
        return None
    token = f"{card[0].upper()}{card[1].lower()}"
    if Card.encodeCard(token) == 0:
        return None
    return _RANKS.get(token[0])


@dataclass(frozen=True)
class RazzPublicBoard:
    """Public rank facts at one action prefix, keyed only by eligible players."""

    ranks_by_player: tuple[tuple[str, tuple[int, ...]], ...]
    unknown_players: tuple[str, ...]
    low_cutoff: int
    rule_version: str = RULE_VERSION

    def ranks(self, player: str) -> tuple[int, ...] | None:
        return next((ranks for name, ranks in self.ranks_by_player if name == player), None)

    def paired(self, player: str) -> bool | None:
        ranks = self.ranks(player)
        return None if ranks is None else len(set(ranks)) < len(ranks)

    def low_count_behind(self, player: str) -> int | None:
        if (
            self.ranks(player) is None
            or player in self.unknown_players
            or any(name != player for name in self.unknown_players)
        ):
            return None
        return sum(rank <= self.low_cutoff for name, ranks in self.ranks_by_player if name != player for rank in ranks[:1])

    def higher_count_behind(self, player: str) -> int | None:
        if player in self.unknown_players or any(name != player for name in self.unknown_players):
            return None
        own = self.ranks(player)
        if not own:
            return None
        door = own[0]
        return sum(rank > door for name, ranks in self.ranks_by_player if name != player for rank in ranks[:1])


class _RazzDecisionContext(Protocol):
    """The minimum public projection consumed from a real decision context."""

    @property
    def player_id(self) -> str: ...

    @property
    def variant(self) -> str: ...

    @property
    def street(self) -> int: ...

    @property
    def opponents_able_to_respond(self) -> tuple[str, ...] | None: ...

    @property
    def exposed_upcards(self) -> tuple[tuple[str, str, tuple[str, ...]], ...] | None: ...


def razz_public_board_at_decision(
    context: _RazzDecisionContext,
    *,
    low_cutoff: int = 8,
) -> RazzPublicBoard | None:
    """Project only cards visible to the actor and known responders pre-action.

    ``DecisionContext.exposed_upcards`` is already sliced before the action.
    The action street maps to one through four exposed cards; seventh street
    is private and therefore does not add a fifth exposed card. A missing
    responder list leaves the player-to-act population unknown, so no board is
    returned for a public frequency consumer.
    """
    if str(context.variant).lower() != "razz":
        return None
    return _stud_public_board_at_decision(context, low_cutoff=low_cutoff)


def stud8_public_board_at_decision(context: _RazzDecisionContext) -> RazzPublicBoard | None:
    """Public Stud Hi/Lo ranks, using ace-to-eight for low potential only."""
    if str(context.variant).lower() != "studhilo":
        return None
    board = _stud_public_board_at_decision(context, low_cutoff=8)
    return replace(board, rule_version="stud8-public-ranks-v1") if board is not None else None


def _stud_public_board_at_decision(context: _RazzDecisionContext, *, low_cutoff: int) -> RazzPublicBoard | None:
    if context.exposed_upcards is None:
        return None
    if context.opponents_able_to_respond is None or context.street < 0:
        return None

    players_to_act = tuple(dict.fromkeys((context.player_id, *context.opponents_able_to_respond)))
    expected_exposed_count = min(context.street + 1, 4)
    if expected_exposed_count < 1:
        return None
    expected_streets = _RAZZ_EXPOSED_STREETS[:expected_exposed_count]
    entries_by_player: dict[str, dict[str, list[tuple[str, ...]]]] = {}
    for player, street_name, cards in context.exposed_upcards:
        canonical_street = str(street_name).upper()
        if player in players_to_act and canonical_street in expected_streets:
            card_values = tuple(cards) if isinstance(cards, (tuple, list)) else ()
            entries_by_player.setdefault(player, {}).setdefault(canonical_street, []).append(card_values)

    # Card records may arrive in parser/DB line order, which can differ from
    # deal order. A valid decision prefix needs exactly one public upcard for
    # each required street; duplicate FOURTH rows cannot stand in for a
    # missing THIRD row. Flatten only in canonical street order.
    exposed_by_player: dict[str, list[str | None]] = {}
    for player in players_to_act:
        by_street = entries_by_player.get(player, {})
        if any(len(by_street.get(street, ())) != 1 for street in expected_streets):
            continue
        street_cards = [by_street[street][0] for street in expected_streets]
        if any(len(cards_for_street) != 1 for cards_for_street in street_cards):
            continue
        exposed_by_player[player] = [cards_for_street[0] for cards_for_street in street_cards]
    return razz_public_board(
        exposed_by_player,
        players_to_act,
        low_cutoff=low_cutoff,
        expected_exposed_count=expected_exposed_count,
    )


def razz_public_board(
    exposed_by_player: Mapping[str, Sequence[str | None]],
    players_to_act: Sequence[str],
    *,
    low_cutoff: int = 8,
    expected_exposed_count: int | None = None,
) -> RazzPublicBoard:
    """Build a public state from exposed-card prefixes for players still to act.

    Callers must pass only street cards dealt before the target action and only
    players who remain eligible to act. Missing upcards stay UNKNOWN instead
    of being borrowed from a later street or a folded player's final cards.
    """
    if not 1 <= low_cutoff <= 13:
        raise ValueError("low_cutoff must be between Ace (1) and King (13)")
    if expected_exposed_count is not None and not 1 <= expected_exposed_count <= 7:
        raise ValueError("expected_exposed_count must be between 1 and 7")
    ranks_by_player: list[tuple[str, tuple[int, ...]]] = []
    unknown: list[str] = []
    visible_tokens = {
        player: tuple(f"{cast(str, card)[0].upper()}{cast(str, card)[1].lower()}" for card in
                      (exposed_by_player.get(player) or ())[:expected_exposed_count] if public_rank(card) is not None)
        for player in players_to_act
    }
    counts = Counter(token for tokens in visible_tokens.values() for token in tokens)
    for player in players_to_act:
        cards = exposed_by_player.get(player)
        if any(counts[token] > 1 for token in visible_tokens[player]) or cards is None or not cards or (
            expected_exposed_count is not None and len(cards) < expected_exposed_count
        ):
            unknown.append(player)
            continue
        visible_cards = cards[:expected_exposed_count] if expected_exposed_count is not None else cards
        ranks = tuple(rank for card in visible_cards if (rank := public_rank(card)) is not None)
        if len(ranks) != len(visible_cards):
            unknown.append(player)
        else:
            ranks_by_player.append((player, ranks))
    return RazzPublicBoard(tuple(ranks_by_player), tuple(unknown), low_cutoff)


def fourth_street_catch(
    previous_exposed: Sequence[str | None],
    fourth_card: str | None,
    *,
    low_cutoff: int = 8,
) -> str:
    """Classify one public fourth-street card as low, high brick, pair, or unknown.

    A paired door is kept distinct from a high-card brick. No hidden-card data
    is accepted by this function.
    """
    if not 1 <= low_cutoff <= 13:
        raise ValueError("low_cutoff must be between Ace (1) and King (13)")
    ranks = [public_rank(card) for card in previous_exposed]
    new_rank = public_rank(fourth_card)
    if not previous_exposed or new_rank is None or any(rank is None for rank in ranks):
        return "UNKNOWN"
    if new_rank in ranks:
        return "PAIRED"
    return "LOW" if new_rank <= low_cutoff else "HIGH_BRICK"


def fourth_street_response_context(
    player_catch: str,
    opponent_catch: str,
    *,
    facing_bet: bool,
) -> str:
    """Return a narrow heads-up response cell, or UNKNOWN for ambiguous state."""
    if player_catch not in {"LOW", "HIGH_BRICK", "PAIRED"} or opponent_catch not in {"LOW", "HIGH_BRICK", "PAIRED"}:
        return "UNKNOWN"
    if player_catch == "PAIRED" or opponent_catch == "PAIRED":
        return "PAIRED_SEPARATE"
    if player_catch == opponent_catch:
        return "SAME_CATCH_CLASS"
    if player_catch == "HIGH_BRICK" and opponent_catch == "LOW":
        return "FACING_BET_HIGH_VS_LOW" if facing_bet else "BET_CHECK_HIGH_VS_LOW"
    if player_catch == "LOW" and opponent_catch == "HIGH_BRICK":
        return "FACING_BET_LOW_VS_HIGH" if facing_bet else "BET_CHECK_LOW_VS_HIGH"
    return "UNKNOWN"
