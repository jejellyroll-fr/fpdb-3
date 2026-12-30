"""Variant-scoped access to existing scalar mixed-game analytics definitions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from . import analytics_definitions as analytics
from .i18n import N_

MIXED_GAMES: Final[tuple[tuple[str, str], ...]] = (
    ("studhi", N_("Seven Card Stud High")), ("studhilo", N_("Stud Eight-or-Better")),
    ("razz", N_("Razz")), ("5_studhi", N_("Five Card Stud")),
    ("27_3draw", N_("Deuce to Seven Triple Draw")), ("a5_3draw", N_("Ace to Five Triple Draw")),
    ("badugi", N_("Badugi")), ("fivedraw", N_("Five Card Draw")),
    ("27_1draw", N_("Deuce to Seven Single Draw")), ("a5_1draw", N_("Ace to Five Single Draw")),
    ("badacey", N_("Badacey")), ("badeucey", N_("Badeucey")),
)
_SEAT_DIMENSIONS = frozenset({"site", "game", "game_base", "player", "limit"})


@dataclass(frozen=True)
class MixedGameDefinition:
    game: str
    definition: analytics.StatDefinition
    filters: dict[str, object]


def game_matches(filters: Mapping[str, object], game: str) -> bool:
    """Whether an exact game belongs to a definition's declared population."""
    from .Card import games  # noqa: PLC0415

    if game not in games:
        return False
    for key, value in (("game", game), ("game_base", games[game][0])):
        allowed = filters.get(key)
        if allowed is not None and value not in (allowed if isinstance(allowed, (list, tuple)) else (allowed,)):
            return False
    return True


def mixed_game_definitions(game: str, registry: analytics.DefinitionRegistry) -> tuple[MixedGameDefinition, ...]:
    """Return scalar definitions applicable to exactly this variant.

    A distribution stays in Research. Unknown games and unscoped definitions
    are deliberately absent from the optional HUD selection.
    """
    from .Card import games  # noqa: PLC0415 - canonical game metadata

    if game not in dict(MIXED_GAMES) or game not in games:
        return ()
    result = []
    for definition in registry.all():
        query = analytics.resolve_query(definition, fragments=registry.fragments)
        filters = query.filters
        exact = filters.get("game")
        family = filters.get("game_base")
        if exact is None and family is None:
            continue
        if not game_matches(filters, game):
            continue
        if not set(query.group_by) <= _SEAT_DIMENSIONS:
            continue
        if definition.display.fmt not in {"percentage", "count", "decimal", "ratio"}:
            continue
        result.append(MixedGameDefinition(game, definition, dict(filters) | {"game": game}))
    return tuple(result)


@lru_cache(maxsize=1)
def builtin_mixed_game_definitions() -> dict[str, tuple[MixedGameDefinition, ...]]:
    """Load the shipped registry once for editor and study discovery."""
    registry = analytics.get_registry()
    return {game: mixed_game_definitions(game, registry) for game, _label in MIXED_GAMES}
