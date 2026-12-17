"""Four-card Omaha high postflop hand state (#1059).

:mod:`fpdb_3_legacy.hand_state` classifies a Hold'em hand, where any five of
the seven cards play. An Omaha hand plays by a different rule: **exactly two**
of the hole cards and **exactly three** of the board. One suited hole card on a
four-flush board is not a flush, and a board straight that would need fewer
than two hole cards does not exist. Reading a four-card hand through the
Hold'em classifier -- or through its "best two cards" -- answers a different
game, which is why the Hold'em path refuses it.

This module answers the Omaha question with the same vocabulary and the same
:class:`~fpdb_3_legacy.hand_state.HandState`, so the store, the rebuild, the
query engine and the compositions read one model:

* **The made hand** is the evaluator's. ``pokereval``'s ``eval_hand`` applies
  the two-plus-three rule when it is given the hole cards and the board apart
  (``OmahaHiLow8_Best``), and that is the call made here. It does not report
  bad input -- two, three or seven hole cards, a duplicated card or a ``__``
  placeholder all come back as an empty hand (poker-eval #618) -- so every
  input is validated first and an empty answer is refused, never stored.
* **The pair detail** reads the two hole cards the best hand actually uses.
* **The draws** count the ranks and suits that would improve the hand under the
  same rule: a flush draw is two hole and two board cards of a suit, a straight
  out is a rank with which some two hole cards and three board cards make a
  straight. One completing rank is a gutshot, two are open-ended, three or more
  are a wrap. Draws, the nut flush card and the blockers follow poker-eval's
  ``pe_hand_features.h`` (``hand_features.c``, v1.3.3); where fpdb keeps a
  name of its own, ``docs/hand-state.md`` lists the difference.
* **Nutness** counts every four-card holding an opponent can hold -- C(45,4) =
  148,995 on the flop, C(44,4) = 135,751 on the turn, C(43,4) = 123,410 on the
  river -- exactly, not by sampling. An Omaha holding plays its best two cards,
  so it beats a hand exactly when one of its six two-card pairs does; the
  values of the two-card pairs are cached per board, and the four-card count is
  a clique count over them.
* **Blockers** are structural flags about the cards held, never a removal
  effect on a range: nothing here models what an opponent holds.

Only four-card Omaha **high** is classified. Five- and six-card Omaha and every
Hi/Lo game are refused by :func:`fpdb_3_legacy.hand_state.classify` with the
reason, rather than approximated.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from functools import lru_cache
from itertools import combinations
from math import comb
from typing import Final

from . import board_features, hand_state_native
from .hand_state import (
    _STRAIGHT_RANKS,
    MEDIUM_PERCENTILE,
    STRONG_PERCENTILE,
    HandState,
    HandStateError,
    UnknownHoleCards,
    _evaluator,
    _hand_label,
    nut_flush_card,
    street_of,
)

GAME: Final = "omahahi"

#: Hole cards in a four-card Omaha hand, and how many of them play.
HOLE_CARDS: Final = 4
PLAYING_HOLE_CARDS: Final = 2
PLAYING_BOARD_CARDS: Final = 3

#: Cards of one rank in the deck: a rank whose four cards are all visible is
#: not an out.
_CARDS_PER_RANK: Final = 4

#: Board cards of a suit that make a flush draw (two hole + two board) and a
#: backdoor (two hole + one board, two cards to come).
_FLUSH_DRAW_BOARD: Final = 2
_BACKDOOR_FLUSH_BOARD: Final = 1

_ACE: Final = 14

# --------------------------------------------------------------------------- #
# The stored vocabulary this module is moving onto (#1059).
#
# These three are a contract, not a setting: they say which names a version-4
# `HandStates` row may carry, and `tests/test_hand_state_vocabulary_contract.py`
# sweeps every board rank shape against them. The classifier does not read them
# yet -- the version-4 slice is what switches it over and re-derives the rows --
# so nothing here changes a stored value today.
# --------------------------------------------------------------------------- #

#: The pair-detail vocabulary the stored rows will carry from version 4: the
#: engine's own names wherever it has one, plus the three two-pair names it has
#: no state for (see the test module for why dropping them is not an option).
STORED_PAIR_DETAILS: Final[tuple[str, ...]] = (
    "overpair",
    "underpair",
    "top_pair",
    "second_pair",
    "low_pair",
    "board_pair",
    "top_set",
    "middle_set",
    "bottom_set",
    "trips",
    "board_trips",
    "top_two",
    "middle_two",
    "bottom_two",
)

#: The engine's ``pe_hf_detail_t`` onto that vocabulary. ``None`` is the one
#: state it cannot name -- two pair -- which the derivation still answers.
NATIVE_DETAIL_TO_STORED: Final[dict[hand_state_native.PairDetail, str | None]] = {
    hand_state_native.PairDetail.NONE: None,
    hand_state_native.PairDetail.OVERPAIR: "overpair",
    hand_state_native.PairDetail.UNDERPAIR: "underpair",
    hand_state_native.PairDetail.TOP_PAIR: "top_pair",
    hand_state_native.PairDetail.SECOND_PAIR: "second_pair",
    hand_state_native.PairDetail.LOW_PAIR: "low_pair",
    hand_state_native.PairDetail.BOARD_PAIR: "board_pair",
    hand_state_native.PairDetail.TOP_TWO_PAIR: "top_two",
    hand_state_native.PairDetail.TOP_SET: "top_set",
    hand_state_native.PairDetail.MIDDLE_SET: "middle_set",
    hand_state_native.PairDetail.BOTTOM_SET: "bottom_set",
    hand_state_native.PairDetail.TRIPS: "trips",
    hand_state_native.PairDetail.BOARD_TRIPS: "board_trips",
}

#: The only names the derivation may produce: the two-pair answer the engine has
#: no state for. A test fails if anything else starts coming out of it.
DERIVED_PAIR_DETAILS: Final[frozenset[str]] = frozenset({"top_two", "middle_two", "bottom_two"})

#: Every straight as (its top rank, its five ranks); the wheel tops at five.
_STRAIGHTS: Final[tuple[tuple[int, frozenset[int]], ...]] = tuple(
    (5 if _ACE in ranks and 2 in ranks else max(ranks), frozenset(ranks))  # noqa: PLR2004 - the wheel's two
    for ranks in _STRAIGHT_RANKS
)

#: Made hands already past a straight draw.
_PAST_STRAIGHT: Final = frozenset({"flush", "full_house", "four_of_a_kind", "straight_flush"})

#: The engine's made-hand states, in this project's name and in the evaluator's
#: own name, because the label is built from the five cards that play.
_NATIVE_MADE_HANDS: Final[dict[hand_state_native.MadeHand, tuple[str, str]]] = {
    hand_state_native.MadeHand.HIGH_CARD: ("high_card", "NoPair"),
    hand_state_native.MadeHand.PAIR: ("one_pair", "OnePair"),
    hand_state_native.MadeHand.TWO_PAIR: ("two_pair", "TwoPair"),
    hand_state_native.MadeHand.TRIPS: ("three_of_a_kind", "Trips"),
    hand_state_native.MadeHand.STRAIGHT: ("straight", "Straight"),
    hand_state_native.MadeHand.FLUSH: ("flush", "Flush"),
    hand_state_native.MadeHand.FULL_HOUSE: ("full_house", "FlHouse"),
    hand_state_native.MadeHand.QUADS: ("four_of_a_kind", "Quads"),
    hand_state_native.MadeHand.STRAIGHT_FLUSH: ("straight_flush", "StFlush"),
}

#: The engine's straight-draw states, in this project's draw names. One rank
#: completing is a gutshot, two are open-ended, three or more are a wrap.
_NATIVE_STRAIGHT_DRAWS: Final[dict[hand_state_native.StraightDraw, str]] = {
    hand_state_native.StraightDraw.GUTSHOT: "gutshot",
    hand_state_native.StraightDraw.OPEN_ENDED: "open_ended_straight_draw",
    hand_state_native.StraightDraw.WRAP: "wrap",
}

#: The blockers the engine and this project state the same way. Its ``top_card``
#: is not here: that rule is a card of the top board rank, not an overcard.
_NATIVE_BLOCKERS: Final[dict[hand_state_native.Blocker, str]] = {
    hand_state_native.Blocker.NUT_FLUSH: "nut_flush_blocker",
    hand_state_native.Blocker.NUT_STRAIGHT: "nut_straight_blocker",
    hand_state_native.Blocker.BOARD_PAIR: "paired_board_blocker",
}


# --------------------------------------------------------------------------- #
# Cards.
# --------------------------------------------------------------------------- #


def _rank(card: str) -> int:
    return board_features.card_rank(card)


def _suit(card: str) -> str:
    return board_features.card_suit(card)


def _validate(hole: Sequence[str], board: Sequence[str]) -> str:
    """The street, after refusing what the evaluator would answer silently."""
    if len(hole) != HOLE_CARDS:
        raise UnknownHoleCards(
            f"A four-card Omaha high hand state needs exactly {HOLE_CARDS} known hole cards, not {len(hole)}",
        )
    street = street_of(board)
    cards = [*hole, *board]
    if len(set(cards)) != len(cards):
        raise HandStateError(f"Duplicate cards cannot be classified: {cards}")
    return street


# --------------------------------------------------------------------------- #
# The made hand: the evaluator's, under the two-plus-three rule.
# --------------------------------------------------------------------------- #


def _made_hand(
    hole: Sequence[str],
    board: Sequence[str],
    features: hand_state_native.HandFeatures,
) -> tuple[str, str, tuple[str, ...], int]:
    """(canonical name, label, the five cards that make it, its value).

    What the hand *is* and what it is worth are the engine's answers. Which five
    cards make it is not one of them, so the evaluator is still asked for those:
    the label is built from the ranks of the cards that play. The hole cards and
    the board go *apart* -- that is what makes ``pokereval`` play exactly two and
    three of them; passed together they are one seven-to-nine-card Hold'em hand.
    """
    state = _NATIVE_MADE_HANDS.get(features.made)
    if state is None:  # pragma: no cover - the adapter reads a closed enum
        raise HandStateError(f"The engine named no made hand this project knows: {features.made!r}")
    name, handtype = state
    evaluator = _evaluator()
    _, *used = evaluator.best_hand("hi", list(hole), list(board))
    if not used:
        raise HandStateError(
            f"pokereval returned no Omaha high hand for {list(hole)} on {list(board)}",
        )
    named = tuple(evaluator.card2string(card) for card in used)
    if len(set(named) & set(hole)) != PLAYING_HOLE_CARDS:  # pragma: no cover - the evaluator's own rule
        raise HandStateError(f"pokereval's best Omaha hand {named} does not play exactly two hole cards")
    return name, _hand_label(handtype, named), named, features.made_value


def _pair_detail(
    made_hand: str,
    used_hole: Sequence[str],
    board: Sequence[str],
    made_cards: Sequence[str],
) -> str | None:
    """The pair detail, read off the two hole cards the best hand plays.

    The same names as Hold'em, with Omaha's one difference: the other two hole
    cards do not play, so they do not make a set, a pair or two pair. A pair or
    trips the board holds on its own is the board's hand, not this one's, and
    has no detail -- as a board-forced pair has none in Hold'em.
    """
    if made_hand not in ("one_pair", "two_pair", "three_of_a_kind"):
        return None
    hole_ranks = [_rank(card) for card in used_hole]
    board_ranks = [_rank(card) for card in board]
    board_sorted = sorted(set(board_ranks), reverse=True)
    made_counts = Counter(_rank(card) for card in made_cards)
    if made_hand == "three_of_a_kind":
        return _trips_detail(hole_ranks, made_counts)
    if made_hand == "two_pair":
        return _two_pair_detail(made_counts, board_sorted)
    return _one_pair_detail(hole_ranks, board_ranks, board_sorted)


def _one_pair_detail(hole_ranks: Sequence[int], board_ranks: Sequence[int], board_sorted: Sequence[int]) -> str | None:
    """Which pair a hole card makes with the board, or a pocket pair against it."""
    if hole_ranks[0] == hole_ranks[1]:
        return "overpair" if hole_ranks[0] > board_sorted[0] else "pocket_pair_below_board"
    pairing = [rank for rank in hole_ranks if rank in set(board_ranks)]
    if not pairing:
        return None
    rank = pairing[0]
    if rank == board_sorted[0]:
        return "top_pair"
    if len(board_sorted) > 1 and rank == board_sorted[-1]:
        return "bottom_pair"
    return "middle_pair"


def _trips_detail(hole_ranks: Sequence[int], made_counts: Counter[int]) -> str | None:
    """A set is the pocket pair's; trips take one hole card; the board's own trips are neither."""
    trips_rank = next(rank for rank, count in made_counts.items() if count >= 3)  # noqa: PLR2004 - trips
    if hole_ranks[0] == hole_ranks[1] == trips_rank:
        return "set"
    return "trips" if trips_rank in hole_ranks else None


def _two_pair_detail(made_counts: Counter[int], board_sorted: Sequence[int]) -> str:
    """Which two pair, by where the five cards' two pairs sit on the board (as in Hold'em)."""
    pairs = sorted((rank for rank, count in made_counts.items() if count >= 2), reverse=True)  # noqa: PLR2004
    if pairs[0] >= board_sorted[0]:
        return "top_two"
    if pairs[-1] <= board_sorted[-1]:
        return "bottom_two"
    return "middle_two"


# --------------------------------------------------------------------------- #
# Straights under the two-plus-three rule.
# --------------------------------------------------------------------------- #


def straight_tops(hole_ranks: Iterable[int], board_ranks: Iterable[int]) -> frozenset[int]:
    """The tops of every straight two hole ranks and three board ranks make.

    Two hole cards of the same rank never make a straight together, and the
    three board ranks must be the rest of the five: a board that is four cards
    into a straight gives nothing to a hand that holds only one card of it.
    """
    board_set = set(board_ranks)
    pairs = {frozenset(pair) for pair in combinations(hole_ranks, 2) if pair[0] != pair[1]}
    return frozenset(
        top for top, ranks in _STRAIGHTS if any(pair <= ranks and ranks - pair <= board_set for pair in pairs)
    )


def straight_outs(hole: Sequence[str], board: Sequence[str]) -> tuple[int, ...]:
    """The ranks one more board card of which makes a straight above any held now.

    A rank counts only while a card of it is unseen: holding or seeing all four
    of a rank leaves nothing to draw.
    """
    hole_ranks = [_rank(card) for card in hole]
    board_ranks = [_rank(card) for card in board]
    current = straight_tops(hole_ranks, board_ranks)
    best_now = max(current) if current else 0
    visible = Counter([*hole_ranks, *board_ranks])
    out: list[int] = []
    for rank in range(2, _ACE + 1):
        if visible[rank] >= _CARDS_PER_RANK:
            continue
        tops = straight_tops(hole_ranks, [*board_ranks, rank])
        if tops and max(tops) > best_now:
            out.append(rank)
    return tuple(out)


def _backdoor_straight(hole_ranks: Sequence[int], board_ranks: Sequence[int]) -> bool:
    """On the flop: two more board cards would make a straight."""
    return any(
        straight_tops(hole_ranks, [*board_ranks, first, second])
        for first in range(2, _ACE + 1)
        for second in range(first + 1, _ACE + 1)
    )


# --------------------------------------------------------------------------- #
# Draws.
# --------------------------------------------------------------------------- #


def _flush_draw_suits(hole: Sequence[str], board: Sequence[str]) -> list[str]:
    hole_suits = Counter(_suit(card) for card in hole)
    board_suits = Counter(_suit(card) for card in board)
    return sorted(
        suit
        for suit, count in hole_suits.items()
        if count >= PLAYING_HOLE_CARDS and board_suits[suit] == _FLUSH_DRAW_BOARD
    )


def _suit_draws(hole: Sequence[str], board: Sequence[str], street: str) -> set[str]:
    """Flush draws: two hole and two board cards of a suit, one card to come."""
    draws: set[str] = set()
    suits = _flush_draw_suits(hole, board)
    for suit in suits:
        draws.add("nut_flush_draw" if nut_flush_card(suit, board) in set(hole) else "flush_draw")
    if len(suits) >= 2:  # noqa: PLR2004 - two suits
        draws.add("double_flush_draw")
    if street == "flop" and not suits:
        hole_suits = Counter(_suit(card) for card in hole)
        board_suits = Counter(_suit(card) for card in board)
        if any(
            count >= PLAYING_HOLE_CARDS and board_suits[suit] == _BACKDOOR_FLUSH_BOARD
            for suit, count in hole_suits.items()
        ):
            draws.add("backdoor_flush_draw")
    return draws


def _draws(
    features: hand_state_native.HandFeatures,
    made_hand: str,
    hole: Sequence[str],
    board: Sequence[str],
    street: str,
) -> frozenset[str]:
    """Every draw the hand has on this street.

    Nothing draws on the river, and nothing draws once the hand is past a
    straight: a flush, a full house or better is not improved by one.

    The straight draws, ``combo_draw`` and ``redraw`` are the engine's. The flush
    draws are not: it reports **one** state, the best over the four suits, while
    this project stores a bit per kind of draw, so a hand drawing in two suits --
    one of them to the nut -- is ``flush_draw`` *and* ``nut_flush_draw`` here and
    the single state ``nut`` there. Which suits those are is what the engine's
    state cannot say, so :func:`_suit_draws` keeps its job. ``backdoor_straight_
    draw`` is this project's own: the engine has no flag for it.
    """
    if street == "river" or made_hand in _PAST_STRAIGHT:
        return frozenset()
    draws = _suit_draws(hole, board, street)
    straight = _NATIVE_STRAIGHT_DRAWS.get(features.straight_draw)
    if straight is not None:
        draws.add(straight)
    elif (
        made_hand != "straight"
        and street == "flop"
        and _backdoor_straight([_rank(card) for card in hole], [_rank(card) for card in board])
    ):
        draws.add("backdoor_straight_draw")
    if features.combo_draw:
        draws.add("combo_draw")
    if features.redraw:
        draws.add("redraw")
    return frozenset(draws)


# --------------------------------------------------------------------------- #
# Nutness: every four-card holding the deck allows, counted exactly.
# --------------------------------------------------------------------------- #


#: Boards whose pair values are kept. One board is ~135 KiB (1,176 tuple-keyed
#: ints on a flop), and a board repeats within a hand -- the players and the
#: streets' decisions on it -- far more than across hands, so a small cache
#: keeps the cost of a hand without holding Hold'em's 128 boards (~17 MiB).
PAIR_VALUE_CACHE_BOARDS: Final = 16


@lru_cache(maxsize=PAIR_VALUE_CACHE_BOARDS)
def _pair_values(board: tuple[str, ...]) -> tuple[tuple[str, ...], dict[tuple[str, str], int]]:
    """The cards the board leaves, and what each two of them make with three board cards.

    Cached per board, not per hand: an Omaha holding beats a hand exactly when
    one of its six two-card pairs does, so these 1,176 (flop) to 1,081 (river)
    values are everything the four-card count below needs, for every player on
    the board. One to three milliseconds, once per board.
    """
    evaluator = _evaluator()
    pool = tuple(evaluator.card2string(card) for card in evaluator.deck() if evaluator.card2string(card) not in board)
    threes = tuple(combinations(board, PLAYING_BOARD_CARDS))
    values = {
        (first, second): max(int(evaluator.evaln([first, second, *three])) for three in threes)
        for first, second in combinations(pool, 2)
    }
    return pool, values


def _holdings_all_below(cards: Sequence[str], values: dict[tuple[str, str], int], ceiling: int, *, strict: bool) -> int:
    """How many four-card holdings from ``cards`` have every pair below ``ceiling``.

    A holding's value is its best pair's, so "every pair below" is "the holding
    below". Counted as the four-cliques of the graph whose edges are those
    pairs, with bit sets: about a millisecond for the 45 cards of a flop.
    """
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
                count += ((common & low[c]) >> (c + 1)).bit_count()
    return count


def nutness(value: int, hole: Sequence[str], board: Sequence[str]) -> tuple[str, int, int]:
    """(band, holdings this hand beats, holdings an opponent can hold).

    The opponent's holdings are every four cards the board and this player's
    own four leave. ``nuts``: none of them is better. ``near_nuts``: every one
    that is better is the nuts -- the best value any holding still reaches.
    The other bands are the same percentiles of the same count as Hold'em's.
    """
    pool, values = _pair_values(tuple(board))
    available = [card for card in pool if card not in set(hole)]
    total = comb(len(available), HOLE_CARDS)
    beats = _holdings_all_below(available, values, value, strict=True)
    better = total - _holdings_all_below(available, values, value, strict=False)
    if not better:
        return "nuts", beats, total
    usable = set(available)
    nut_value = max(value_ for (first, second), value_ in values.items() if first in usable and second in usable)
    at_the_nuts = total - _holdings_all_below(available, values, nut_value, strict=True)
    if better == at_the_nuts:
        return "near_nuts", beats, total
    fraction = beats / total if total else 0.0
    if fraction >= STRONG_PERCENTILE:
        return "strong", beats, total
    if fraction >= MEDIUM_PERCENTILE:
        return "medium", beats, total
    return "weak", beats, total


# --------------------------------------------------------------------------- #
# Blockers: structural, about the cards held.
# --------------------------------------------------------------------------- #


def nut_straight_needs(board_ranks: Iterable[int]) -> frozenset[int]:
    """The ranks the best straight the board allows has to take from the hole.

    The best straight is the highest five-rank window holding at least three
    board ranks; the window's ranks the board lacks are the ones a hand must
    hold. A board that is the whole straight needs no particular rank, and a
    board with no window of three needs nothing at all.
    """
    board_set = set(board_ranks)
    for _top, ranks in sorted(_STRAIGHTS, key=lambda item: item[0], reverse=True):
        if len(ranks & board_set) >= PLAYING_BOARD_CARDS:
            return frozenset(ranks - board_set)
    return frozenset()


def _blockers(
    features: hand_state_native.HandFeatures,
    hole: Sequence[str],
    board: Sequence[str],
) -> frozenset[str]:
    """Structural flags about the cards held: the engine's three, plus ``overcard_blocker``.

    ``overcard_blocker`` is this project's own: the engine's ``top_card`` bit is
    a card of the *top board rank*, which is a different rule, and neither stands
    in for the other.
    """
    blockers = {name for bit, name in _NATIVE_BLOCKERS.items() if features.blockers & bit}
    if max(_rank(card) for card in hole) > max(_rank(card) for card in board):
        blockers.add("overcard_blocker")
    return frozenset(blockers)


# --------------------------------------------------------------------------- #
# The classifier.
# --------------------------------------------------------------------------- #


def classify_omaha_high(hole: Sequence[str], board: Sequence[str]) -> HandState:
    """Classify a known four-card Omaha high hand on a postflop board.

    ``hole`` and ``board`` are already normalized card strings; callers go
    through :func:`fpdb_3_legacy.hand_state.classify` with ``game="omahahi"``,
    which is where the game is checked.
    """
    hole = tuple(hole)
    board = tuple(board)
    street = _validate(hole, board)
    features = hand_state_native.hand_features(board, hole)
    made_hand, label, made_cards, value = _made_hand(hole, board, features)
    used_hole = tuple(card for card in made_cards if card in set(hole))
    band, beats, holdings = nutness(value, hole, board)
    return HandState(
        street=street,
        hole_cards=hole,
        board=board,
        made_hand=made_hand,
        made_hand_label=label,
        made_cards=made_cards,
        pair_detail=_pair_detail(made_hand, used_hole, board, made_cards),
        draws=_draws(features, made_hand, hole, board, street),
        nutness=band,
        beats=beats,
        holdings=holdings,
        blockers=_blockers(features, hole, board),
        game=GAME,
    )


__all__ = [
    "DERIVED_PAIR_DETAILS",
    "GAME",
    "HOLE_CARDS",
    "NATIVE_DETAIL_TO_STORED",
    "STORED_PAIR_DETAILS",
    "classify_omaha_high",
    "nut_flush_card",
    "nut_straight_needs",
    "nutness",
    "straight_outs",
    "straight_tops",
]
