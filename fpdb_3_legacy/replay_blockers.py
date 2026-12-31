"""Card removal from an explicit Hold'em range at a visible replay frame."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from fpdb_3_legacy.equity import WeightedPocket, _normalize_cards
from fpdb_3_legacy.hand_state import holdem_made_and_draws
from fpdb_3_legacy.replay_weighted_equity import _describe_range


@dataclass(frozen=True)
class RemovedPocket:
    pocket: WeightedPocket
    hero_cards: tuple[str, ...]


@dataclass(frozen=True)
class BlockerEffects:
    """Weights are relative to the original range after public-card removal."""

    baseline: tuple[WeightedPocket, ...]
    removed: tuple[RemovedPocket, ...]
    remaining: tuple[WeightedPocket, ...]
    normalized_weights: tuple[Decimal, ...]
    baseline_weight: Decimal
    removed_weight: Decimal
    remaining_weight: Decimal


def blocker_effects(
    entries: Sequence[WeightedPocket], hero: Sequence[str], board: Sequence[str], dead: Sequence[str] = (), *, game: str = "holdem",
) -> BlockerEffects:
    """Remove public conflicts once, then measure the additional effect of Hero."""
    hero_cards = _normalize_cards(hero)
    public = frozenset((*_normalize_cards(board), *_normalize_cards(dead)))
    legal, _, blocked, _ = _describe_range(entries, hero_cards, _normalize_cards(board), _normalize_cards(dead), game)
    # The shared range validator canonicalizes duplicate pockets and excludes
    # zero weights. Its blocked list includes both public and Hero conflicts.
    baseline = tuple(sorted(
        (p for p in (*legal, *blocked) if public.isdisjoint(p.cards)), key=lambda p: p.cards,
    ))
    hero_set = frozenset(hero_cards)
    removed = tuple(
        RemovedPocket(p, tuple(c for c in p.cards if c in hero_set)) for p in baseline if not hero_set.isdisjoint(p.cards)
    )
    remaining = tuple(p for p in baseline if hero_set.isdisjoint(p.cards))
    baseline_weight = sum((p.weight for p in baseline), Decimal(0))
    removed_weight = sum((r.pocket.weight for r in removed), Decimal(0))
    remaining_weight = sum((p.weight for p in remaining), Decimal(0))
    return BlockerEffects(
        baseline, removed, remaining, tuple(p.weight / remaining_weight for p in remaining),
        baseline_weight, removed_weight, remaining_weight,
    )


@dataclass(frozen=True)
class RangeFeatures:
    """Made hands partition the range. Draws can overlap."""

    pockets: dict[tuple[str, ...], tuple[str, frozenset[str]]]
    made_counts: Counter[str]
    made_weights: dict[str, Decimal]
    draw_counts: Counter[str]
    draw_weights: dict[str, Decimal]


def range_features(legal: Sequence[WeightedPocket], board: Sequence[str]) -> RangeFeatures:
    """Describe only legal Hold'em combinations on the currently visible board."""
    pockets = {}
    made_counts: Counter[str] = Counter()
    draw_counts: Counter[str] = Counter()
    made_weights: dict[str, Decimal] = {}
    draw_weights: dict[str, Decimal] = {}
    for pocket in legal:
        made, draws = holdem_made_and_draws(pocket.cards, board)
        pockets[pocket.cards] = (made, draws)
        made_counts[made] += 1
        made_weights[made] = made_weights.get(made, Decimal(0)) + pocket.weight
        for draw in draws:
            draw_counts[draw] += 1
            draw_weights[draw] = draw_weights.get(draw, Decimal(0)) + pocket.weight
    return RangeFeatures(pockets, made_counts, made_weights, draw_counts, draw_weights)
