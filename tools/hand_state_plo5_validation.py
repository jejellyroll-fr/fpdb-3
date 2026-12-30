"""Measure PLO5-high Research validation without enabling it (#1281, slice 1).

    python tools/hand_state_plo5_validation.py
    python tools/hand_state_plo5_validation.py --boards 2 --hands-per-board 4 --repeats 3

This is a research projection, not a second production classifier. It reads the
native typed features, maps them with an independent per-suit draw reference,
and counts every five-card opponent holding for nutness. The production
classifier, ``native_flush_draws``, store, Study Explorer and exports remain
unchanged and continue to refuse PLO5. No database is opened and no row is
written, so extraction, migration, idempotency and PostgreSQL parity are not
measured here.

The first repeat clears the pair-value cache (cold); later repeats retain it
(warm). Every repeat reports wall time, ``tracemalloc``'s peak and, where the
platform exposes it, process RSS. The direct brute-force function is the
independent correctness reference for the faster projected count.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import tomllib
import tracemalloc
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from math import comb
from pathlib import Path
from time import perf_counter
from typing import Any, Final

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from fpdb_3_legacy import board_features  # noqa: E402  # pylint: disable=wrong-import-position
from fpdb_3_legacy import hand_state as hs  # noqa: E402  # pylint: disable=wrong-import-position
from fpdb_3_legacy import hand_state_native as native  # noqa: E402  # pylint: disable=wrong-import-position
from fpdb_3_legacy import hand_state_omaha as omaha  # noqa: E402  # pylint: disable=wrong-import-position
from fpdb_3_legacy.equity import load_poker_eval  # noqa: E402  # pylint: disable=wrong-import-position

HOLE_CARDS: Final = 5
PAIR_VALUE_CACHE_BOARDS: Final = 16
RANKS: Final = "23456789TJQKA"
SUITS: Final = "hdcs"
DECK_SIZE: Final = 52

MADE_NAMES: Final[dict[native.MadeHand, str]] = {
    native.MadeHand.HIGH_CARD: "high_card",
    native.MadeHand.PAIR: "one_pair",
    native.MadeHand.TWO_PAIR: "two_pair",
    native.MadeHand.TRIPS: "three_of_a_kind",
    native.MadeHand.STRAIGHT: "straight",
    native.MadeHand.FLUSH: "flush",
    native.MadeHand.FULL_HOUSE: "full_house",
    native.MadeHand.QUADS: "four_of_a_kind",
    native.MadeHand.STRAIGHT_FLUSH: "straight_flush",
}
STRAIGHT_NAMES: Final[dict[native.StraightDraw, str]] = {
    native.StraightDraw.GUTSHOT: "gutshot",
    native.StraightDraw.OPEN_ENDED: "open_ended_straight_draw",
    native.StraightDraw.WRAP: "wrap",
}
BLOCKER_NAMES: Final[dict[native.Blocker, str]] = {
    native.Blocker.NUT_FLUSH: "nut_flush_blocker",
    native.Blocker.NUT_STRAIGHT: "nut_straight_blocker",
    native.Blocker.BOARD_PAIR: "paired_board_blocker",
}
PAST_STRAIGHT: Final[frozenset[str]] = frozenset({"flush", "full_house", "four_of_a_kind", "straight_flush"})

BENCHMARK_BOARDS: Final[tuple[tuple[str, ...], ...]] = (
    ("Ah", "Kd", "7c"),
    ("Ah", "Kh", "Qh"),
    ("9h", "Ts", "Jd"),
    ("8c", "9d", "2h"),
    ("3d", "2c", "3s"),
    ("7h", "7d", "2c"),
    ("Ah", "Kd", "8c", "3s"),
    ("9h", "Th", "8c", "2d"),
    ("9h", "4h", "Ts", "3s"),
    ("Ah", "Kh", "Qh", "Jh"),
    ("2h", "5h", "8h", "9h", "Ts"),
    ("3d", "2c", "3s", "Kc", "8d"),
)


@dataclass(frozen=True)
class ProjectedFeatures:
    """One validation-only reading; this is not a stored ``HandState``."""

    made_hand: str
    pair_detail: str | None
    draws: frozenset[str]
    blockers: frozenset[str]
    value: int


def declared_engine_tag() -> tuple[int, ...]:
    """The exact poker-eval tag this evidence was measured against."""
    document = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    requirements = document["project"]["dependencies"]
    pins = [requirement for requirement in requirements if requirement.startswith("pypoker-eval")]
    if not pins:
        raise ValueError("pyproject.toml no longer declares pypoker-eval")
    match = re.search(r"@v?(\d+(?:\.\d+)*)$", pins[0])
    if match is None:
        ref = pins[0].rsplit("@", 1)[-1]
        if not re.fullmatch(r"[0-9a-f]{40}", ref):
            raise ValueError(f"the pypoker-eval pin names no version or commit: {pins[0]!r}")
        lock = tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))
        package = next(p for p in lock["package"] if p["name"] == "pypoker-eval")
        if f"?rev={ref}#{ref}" not in package["source"]["git"]:
            raise ValueError("the pypoker-eval lock does not match the declared commit")
        version = package["version"]
    else:
        version = match.group(1)
    return tuple(int(part) for part in version.split("."))


def eligible_holdings(board_cards: int) -> int:
    """Every five-card opponent holding after the board and our five are removed."""
    if board_cards not in (3, 4, 5):
        raise ValueError(f"A postflop board has three, four or five cards, not {board_cards}")
    return comb(DECK_SIZE - board_cards - HOLE_CARDS, HOLE_CARDS)


def _normalized(cards: Sequence[Any]) -> tuple[str, ...]:
    normalized: list[str] = []
    for card in cards:
        text = board_features.card_string(card)
        if text.startswith("10"):
            text = "T" + text[2:]
        if len(text) != 2 or text[0].upper() not in RANKS or text[1].lower() not in SUITS:
            raise hs.UnknownHoleCards(f"Not a card: {card!r}")
        normalized.append(text[0].upper() + text[1].lower())
    return tuple(normalized)


def _validated(hole: Sequence[Any], board: Sequence[Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    hole_cards = _normalized(hole)
    board_cards = _normalized(board)
    if len(hole_cards) != HOLE_CARDS:
        raise hs.UnknownHoleCards(
            f"PLO5 validation needs exactly five known hole cards, not {len(hole_cards)}; a partial hand is not classified",
        )
    hs.street_of(board_cards)
    cards = [*hole_cards, *board_cards]
    if len(set(cards)) != len(cards):
        raise hs.HandStateError(f"Duplicate cards cannot be classified: {cards}")
    return hole_cards, board_cards


def _evaluator() -> Any:
    evaluator = load_poker_eval()
    if evaluator is None:
        raise hs.EvaluatorUnavailable("pokereval is required for the PLO5 validation projection")
    return evaluator


def _pair_detail(features: native.HandFeatures, board: tuple[str, ...], used: Sequence[str]) -> str | None:
    stored = omaha.NATIVE_DETAIL_TO_STORED[features.detail]
    if stored is not None:
        return stored
    if features.made is not native.MadeHand.TWO_PAIR:
        return None
    made_counts = Counter(board_features.card_rank(card) for card in used)
    pairs = sorted((rank for rank, count in made_counts.items() if count >= 2), reverse=True)
    board_ranks = sorted({board_features.card_rank(card) for card in board}, reverse=True)
    if pairs[0] >= board_ranks[0]:
        return "top_two"
    if pairs[-1] <= board_ranks[-1]:
        return "bottom_two"
    return "middle_two"


def _reference_flush_draws(hole: tuple[str, ...], board: tuple[str, ...], street: str) -> set[str]:
    """Per-suit reference bits, deliberately not the gated production mapping."""
    hole_suits = Counter(board_features.card_suit(card) for card in hole)
    board_suits = Counter(board_features.card_suit(card) for card in board)
    regular = sorted(suit for suit, count in hole_suits.items() if count >= 2 and board_suits[suit] == 2)
    draws: set[str] = set()
    for suit in regular:
        nut_card = hs.nut_flush_card(suit, board)
        draws.add("nut_flush_draw" if nut_card in hole else "flush_draw")
    if len(regular) >= 2:
        draws.add("double_flush_draw")
    if (
        street == "flop"
        and not regular
        and any(count >= 2 and board_suits[suit] == 1 for suit, count in hole_suits.items())
    ):
        draws.add("backdoor_flush_draw")
    return draws


def _backdoor_straight(hole: tuple[str, ...], board: tuple[str, ...]) -> bool:
    hole_ranks = [board_features.card_rank(card) for card in hole]
    board_ranks = [board_features.card_rank(card) for card in board]
    return any(
        omaha.straight_tops(hole_ranks, [*board_ranks, first, second])
        for first in range(2, 15)
        for second in range(first + 1, 15)
    )


def _reference_draws(
    features: native.HandFeatures,
    made_hand: str,
    hole: tuple[str, ...],
    board: tuple[str, ...],
) -> frozenset[str]:
    street = hs.street_of(board)
    if street == "river" or made_hand in PAST_STRAIGHT:
        return frozenset()
    draws = _reference_flush_draws(hole, board, street)
    straight = STRAIGHT_NAMES.get(features.straight_draw)
    if straight is not None:
        draws.add(straight)
    elif made_hand != "straight" and street == "flop" and _backdoor_straight(hole, board):
        draws.add("backdoor_straight_draw")
    if features.combo_draw:
        draws.add("combo_draw")
    if features.redraw:
        draws.add("redraw")
    return frozenset(draws)


def _reference_blockers(
    features: native.HandFeatures,
    hole: tuple[str, ...],
    board: tuple[str, ...],
) -> frozenset[str]:
    # Native TOP_CARD is a board-rank fact, not fpdb's overcard fact; it is
    # deliberately absent from this mapping just as it is in the PLO4 classifier.
    blockers = {name for bit, name in BLOCKER_NAMES.items() if features.blockers & bit}
    if max(board_features.card_rank(card) for card in hole) > max(board_features.card_rank(card) for card in board):
        blockers.add("overcard_blocker")
    return frozenset(blockers)


def projected_features(hole: Sequence[Any], board: Sequence[Any]) -> ProjectedFeatures:
    """Map native features through the validation-only reference vocabulary."""
    hole_cards, board_cards = _validated(hole, board)
    features = native.hand_features(board_cards, hole_cards)
    evaluator = _evaluator()
    _, *used = evaluator.best_hand("hi", list(hole_cards), list(board_cards))
    used_cards = tuple(evaluator.card2string(card) for card in used)
    if len(set(used_cards) & set(hole_cards)) != 2:
        raise hs.HandStateError(f"pokereval's best Omaha hand {used_cards} does not play exactly two hole cards")
    made_hand = MADE_NAMES[features.made]
    return ProjectedFeatures(
        made_hand=made_hand,
        pair_detail=_pair_detail(features, board_cards, used_cards),
        draws=_reference_draws(features, made_hand, hole_cards, board_cards),
        blockers=_reference_blockers(features, hole_cards, board_cards),
        value=features.made_value,
    )


@lru_cache(maxsize=PAIR_VALUE_CACHE_BOARDS)
def _pair_values(board: tuple[str, ...]) -> tuple[tuple[str, ...], dict[tuple[str, str], int]]:
    """What each two unseen cards make with three board cards, cached per board."""
    evaluator = _evaluator()
    pool = tuple(evaluator.card2string(card) for card in evaluator.deck() if evaluator.card2string(card) not in board)
    threes = tuple(combinations(board, 3))
    values = {
        (first, second): max(int(evaluator.evaln([first, second, *three])) for three in threes)
        for first, second in combinations(pool, 2)
    }
    return pool, values


def _five_cliques_below(
    cards: Sequence[str],
    values: dict[tuple[str, str], int],
    ceiling: int,
    *,
    strict: bool,
) -> int:  # pylint: disable=too-many-locals,too-many-nested-blocks  # five ordered clique levels
    """Count five-card holdings whose every two-card pair is below ``ceiling``."""
    index = {card: position for position, card in enumerate(cards)}
    low = [0] * len(cards)
    for (first, second), value in values.items():
        if first in index and second in index and (value < ceiling if strict else value <= ceiling):
            a, b = index[first], index[second]
            low[a] |= 1 << b
            low[b] |= 1 << a
    count = 0
    for a, neighbours in enumerate(low):
        after_a = neighbours >> (a + 1) << (a + 1)
        while after_a:
            bit_b = after_a & -after_a
            after_a ^= bit_b
            b = bit_b.bit_length() - 1
            common = neighbours & low[b] >> (b + 1) << (b + 1)
            rest = common
            while rest:
                bit_c = rest & -rest
                rest ^= bit_c
                c = bit_c.bit_length() - 1
                common_c = common & low[c] >> (c + 1) << (c + 1)
                rest_c = common_c
                while rest_c:
                    bit_d = rest_c & -rest_c
                    rest_c ^= bit_d
                    d = bit_d.bit_length() - 1
                    count += ((common_c & low[d]) >> (d + 1)).bit_count()
    return count


def projected_nutness(value: int, hole: Sequence[Any], board: Sequence[Any]) -> tuple[str, int, int]:
    """The fpdb-style band over every five-card holding an opponent can hold."""
    hole_cards, board_cards = _validated(hole, board)
    pool, values = _pair_values(board_cards)
    available = [card for card in pool if card not in set(hole_cards)]
    total = comb(len(available), HOLE_CARDS)
    if total != eligible_holdings(len(board_cards)):
        raise hs.HandStateError("The PLO5 eligible-holding denominator does not match the visible cards")
    beats = _five_cliques_below(available, values, value, strict=True)
    better = total - _five_cliques_below(available, values, value, strict=False)
    if not better:
        return "nuts", beats, total
    usable = set(available)
    nut_value = max(value_ for (first, second), value_ in values.items() if first in usable and second in usable)
    at_the_nuts = total - _five_cliques_below(available, values, nut_value, strict=True)
    if better == at_the_nuts:
        return "near_nuts", beats, total
    fraction = beats / total if total else 0.0
    if fraction >= hs.STRONG_PERCENTILE:
        return "strong", beats, total
    if fraction >= hs.MEDIUM_PERCENTILE:
        return "medium", beats, total
    return "weak", beats, total


def brute_force_nutness(hole: Sequence[Any], board: Sequence[Any]) -> tuple[str, int, int]:
    """Evaluate every five-card opponent holding directly, without the fast count."""
    hole_cards, board_cards = _validated(hole, board)
    evaluator = _evaluator()
    # Card numbers, not names: pypoker-eval 1.3.6 never frees the copies it makes
    # of every card name it parses, some 250 MB over one board's enumeration.
    ours = evaluator.string2card(list(hole_cards))
    shared = evaluator.string2card(list(board_cards))
    available = [card for card in evaluator.deck() if card not in ours and card not in shared]
    value = evaluator.best_hand_value("hi", ours, shared)
    distribution = Counter(
        evaluator.best_hand_value("hi", list(five), shared) for five in combinations(available, HOLE_CARDS)
    )
    total = sum(distribution.values())
    if total != eligible_holdings(len(board_cards)):
        raise hs.HandStateError("The direct PLO5 enumeration has the wrong denominator")
    beats = sum(count for other, count in distribution.items() if other < value)
    better = {other for other in distribution if other > value}
    if not better:
        return "nuts", beats, total
    if better == {max(distribution)}:
        return "near_nuts", beats, total
    fraction = beats / total if total else 0.0
    if fraction >= hs.STRONG_PERCENTILE:
        return "strong", beats, total
    if fraction >= hs.MEDIUM_PERCENTILE:
        return "medium", beats, total
    return "weak", beats, total


def benchmark_corpus(
    *, boards: int | None = None, hands_per_board: int = 8
) -> tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]:
    """A deterministic mixture of rank shapes, suit shapes and streets."""
    if boards is not None and not 0 <= boards <= len(BENCHMARK_BOARDS):
        raise ValueError(f"boards must be between 0 and {len(BENCHMARK_BOARDS)}, not {boards}")
    if isinstance(hands_per_board, bool) or not isinstance(hands_per_board, int) or hands_per_board < 1:
        raise ValueError("hands_per_board must be a positive integer")
    selected = BENCHMARK_BOARDS if boards is None else BENCHMARK_BOARDS[:boards]
    corpus = []
    for board in selected:
        pool = [rank + suit for rank in RANKS for suit in SUITS if rank + suit not in set(board)]
        for start in range(hands_per_board):
            hole = tuple(pool[(start * 11 + offset) % len(pool)] for offset in range(HOLE_CARDS))
            corpus.append((board, hole))
    return tuple(corpus)


def _rss_bytes() -> int | None:
    if importlib.util.find_spec("resource") is None:
        return None
    resource = importlib.import_module("resource")
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    # macOS reports bytes; Linux and the other Unix runners report KiB.
    return raw if sys.platform == "darwin" else raw * 1024


def _benchmark_repeat(
    corpus: Sequence[tuple[tuple[str, ...], tuple[str, ...]]],
    *,
    cache: str,
    repeat: int,
) -> dict[str, Any]:
    started_tracing = not tracemalloc.is_tracing()
    if started_tracing:
        tracemalloc.start()
    else:
        tracemalloc.reset_peak()
    rss_start = _rss_bytes()
    started = perf_counter()
    completed = 0
    unsupported: list[dict[str, Any]] = []
    try:
        for board, hole in corpus:
            try:
                projected = projected_features(hole, board)
                projected_nutness(projected.value, hole, board)
            except omaha.UnsupportedFlushDraw as exc:
                unsupported.append({"board": board, "hole": hole, "reason": str(exc)})
            else:
                completed += 1
        seconds = perf_counter() - started
        _current, peak = tracemalloc.get_traced_memory()
        attempted = len(corpus)
        return {
            "repeat": repeat,
            "cache": cache,
            "attempted": attempted,
            "completed": completed,
            "unsupported": len(unsupported),
            "unsupported_examples": unsupported[:3],
            "seconds": seconds,
            "attempted_hands_per_second": attempted / seconds if seconds else 0.0,
            "completed_hands_per_second": completed / seconds if seconds else 0.0,
            "tracemalloc_peak_bytes": peak,
            "ru_maxrss_start_bytes": rss_start,
            "ru_maxrss_end_bytes": _rss_bytes(),
        }
    finally:
        if started_tracing and tracemalloc.is_tracing():
            tracemalloc.stop()


def benchmark(
    corpus: Sequence[tuple[tuple[str, ...], tuple[str, ...]]],
    *,
    repeats: int = 3,
) -> dict[str, Any]:
    """Time the projection, never a production rebuild or a database write."""
    if isinstance(repeats, bool) or not isinstance(repeats, int) or repeats < 1:
        raise ValueError("repeats must be a positive integer")
    if not corpus:
        raise ValueError("the PLO5 benchmark corpus is empty")
    reports = []
    for index in range(repeats):
        if index == 0:
            _pair_values.cache_clear()
        reports.append(_benchmark_repeat(corpus, cache="cold" if index == 0 else "warm", repeat=index + 1))
    first = reports[0]
    return {
        "variant": "5_omahahi",
        "projection": True,
        "database_writes": 0,
        "engine_tag": declared_engine_tag(),
        "hand_features_version": native.HAND_FEATURES_VERSION,
        "extractor_version": 4,
        "claimed_hole_counts": sorted(native.CLAIMED_HOLE_COUNTS),
        "classified_games": sorted(hs.CLASSIFIED_GAMES),
        "eligible_holdings": {
            "flop": eligible_holdings(3),
            "turn": eligible_holdings(4),
            "river": eligible_holdings(5),
        },
        "attempted": first["attempted"],
        "completed": first["completed"],
        "unsupported": first["unsupported"],
        "repeats": reports,
        "notes": [
            "Projection only: the production classifier, flush mapping, store, UI and exports remain gated.",
            "Draws use the independent per-suit reference; native_flush_draws refuses PLO5.",
            "No database rows are written; extraction, migration, idempotency and PostgreSQL parity are not measured.",
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--boards", type=int, default=None, help=f"use only the first N of {len(BENCHMARK_BOARDS)} boards"
    )
    parser.add_argument("--hands-per-board", type=int, default=8, help="deterministic five-card hands per board")
    parser.add_argument("--repeats", type=int, default=3, help="first repeat cold, later repeats warm")
    args = parser.parse_args(argv)
    corpus = benchmark_corpus(boards=args.boards, hands_per_board=args.hands_per_board)
    print(json.dumps(benchmark(corpus, repeats=args.repeats), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
