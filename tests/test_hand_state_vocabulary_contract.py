"""The stored pair-detail vocabulary, as a contract (#1059).

The engine's ``pe_hf_detail_t`` and this project's vocabulary do not line up.
The engine splits sets by position and names the board's own pair and trips,
which fpdb leaves ``NULL`` — a gain — but it has **no name for two pair** except
the narrow "both pairs are the board's top two ranks, each held once": every
other two pair is ``DETAIL_NONE`` to it. Adopting its names verbatim would push
roughly a quarter of pair hands into ``NULL``, and ``NULL`` in the
``pair_detail`` dimension means "no pair detail to give", which is not true of
those hands: in 3 000 random PLO4 river decisions, 1 078 are two pair (553 top
two, 256 bottom two, 269 middle two), 57 % of the decisions that carry any pair
detail at all. ``docs/hand-state.md`` records the decision and the sample.

So the stored vocabulary is the engine's names wherever it has state, plus the
three two-pair names it lacks. This module makes that contract executable:

* :data:`fpdb_3_legacy.hand_state_omaha.STORED_PAIR_DETAILS` is the vocabulary;
* :data:`fpdb_3_legacy.hand_state_omaha.NATIVE_DETAIL_TO_STORED` maps each of
  the engine's detail states onto it, with ``None`` for the one state that needs
  the derivation;
* :data:`fpdb_3_legacy.hand_state_omaha.DERIVED_PAIR_DETAILS` is exactly the set
  of names that derivation may produce, and the sweeps below fail if it creeps.

Nothing here changes a stored value: the vocabulary lands in the version-4
slice, which re-derives every row. This module is what makes that slice
mechanical, and what stops the residual derivation from growing.
"""

from __future__ import annotations

import itertools
from collections import Counter
from typing import Final

import pytest

from fpdb_3_legacy import hand_state_native as native
from fpdb_3_legacy import hand_state_omaha as omaha
from fpdb_3_legacy.board_features import card_rank
from fpdb_3_legacy.equity import load_poker_eval
from fpdb_3_legacy.hand_state import PAIR_DETAILS

pytestmark = pytest.mark.skipif(
    load_poker_eval() is None,
    reason="the native equity backend is not installed",
)

RANKS: Final = "23456789TJQKA"
SUITS: Final = "hdcs"

#: The engine's detail names, as it spells them: the enum member names lowered,
#: which is exactly what ``detail_name`` carries.
ENGINE_NAMES: Final[frozenset[str]] = frozenset(
    member.name.lower() for member in native.PairDetail if member is not native.PairDetail.NONE
)

#: The made hands that owe an answer to the ``pair_detail`` dimension.
PAIR_MADE_HANDS: Final = frozenset({native.MadeHand.PAIR, native.MadeHand.TWO_PAIR, native.MadeHand.TRIPS})


# --------------------------------------------------------------------------- #
# Concrete cards from rank patterns, with no flush reachable.
# --------------------------------------------------------------------------- #


def _take(used: set[str], rank: int, offset: int) -> str:
    for step in range(len(SUITS)):
        card = RANKS[rank] + SUITS[(offset + step) % len(SUITS)]
        if card not in used:
            used.add(card)
            return card
    raise AssertionError(f"rank {RANKS[rank]} has no card left")


def _cards(board_ranks: tuple[int, ...], hole_ranks: tuple[int, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """One concrete board and hand for these rank patterns, in rotating suits.

    The suits rotate so that **no suit reaches three board cards**, which is what
    makes a flush impossible: under Omaha's rule a flush takes three board cards
    of one suit. Every case below therefore exercises the pair detail rather than
    a made flush, and ``test_no_swept_case_can_make_a_flush`` asserts that the
    construction really does exclude them.
    """
    used: set[str] = set()
    board = tuple(_take(used, rank, position) for position, rank in enumerate(board_ranks))
    hole = tuple(_take(used, rank, 2) for rank in hole_ranks)
    return board, hole


def _board_patterns(size: int) -> list[tuple[int, ...]]:
    """Every multiset of ``size`` ranks out of thirteen, no rank five times over."""
    return [
        pattern
        for pattern in itertools.combinations_with_replacement(range(len(RANKS)), size)
        if max(pattern.count(rank) for rank in pattern) <= len(SUITS)
    ]


def _positions(pattern: tuple[int, ...]) -> tuple[int, int, int]:
    """(top, second, bottom) of a board's distinct ranks, the engine's own three.

    ``second`` is the **second highest** distinct rank, which is what
    ``hand_features_board`` reports as ``second_rank`` -- not the second lowest.
    """
    distinct = sorted(set(pattern))
    return distinct[-1], distinct[-2] if len(distinct) > 1 else distinct[0], distinct[0]


def _off_board(pattern: tuple[int, ...]) -> list[int]:
    return [index for index in range(len(RANKS)) if index not in pattern]


#: Every board rank shape on every street: 455 flops, 1 820 turns, 6 188 rivers.
BOARD_PATTERNS: Final[dict[int, list[tuple[int, ...]]]] = {size: _board_patterns(size) for size in (3, 4, 5)}


def _features(board: tuple[str, ...], hole: tuple[str, ...]) -> native.HandFeatures:
    return native.hand_features(board, hole)


def _current_two_pair_name(board: tuple[str, ...], hole: tuple[str, ...]) -> str:
    """What the derivation in place today calls this two-pair hand.

    The contract does not re-implement two pair; it pins the implementation that
    already exists, so the residual cannot become a second derivation.
    """
    evaluator = native.engine()
    made = [evaluator.card2string(card) for card in evaluator.best_hand("hi", list(hole), list(board))[1:]]
    counts = Counter(card_rank(card) for card in made)
    board_sorted = sorted({card_rank(card) for card in board}, reverse=True)
    return omaha._two_pair_detail(counts, board_sorted)


def _stored_detail(board: tuple[str, ...], hole: tuple[str, ...], features: native.HandFeatures) -> str | None:
    """The name the version-4 rows will carry, or ``None`` for a hand with no detail."""
    stored = omaha.NATIVE_DETAIL_TO_STORED[features.detail]
    if stored is not None:
        return stored
    if features.made is native.MadeHand.TWO_PAIR:
        return _current_two_pair_name(board, hole)
    return None


# --------------------------------------------------------------------------- #
# The contract: the table, its totality, its bounds.
# --------------------------------------------------------------------------- #


#: The one engine name the vocabulary absorbs: ``top_two_pair`` is the narrow
#: case of ``top_two``, and a dimension needs one name per fact, not two.
ABSORBED: Final = "top_two_pair"


def test_the_vocabulary_is_the_engine_s_names_plus_three() -> None:
    """One source of names, one name per fact, and the extension list as documented."""
    assert set(omaha.STORED_PAIR_DETAILS) == (ENGINE_NAMES - {ABSORBED}) | omaha.DERIVED_PAIR_DETAILS
    assert len(omaha.STORED_PAIR_DETAILS) == len(set(omaha.STORED_PAIR_DETAILS)), "a vocabulary, not a bag"


def test_the_absorbed_name_is_the_narrow_case_of_the_derived_one() -> None:
    """``top_two_pair`` is not dropped: every hand that gets it is a ``top_two``."""
    assert omaha.NATIVE_DETAIL_TO_STORED[native.PairDetail.TOP_TWO_PAIR] == "top_two"


def test_the_extension_names_are_the_ones_the_engine_cannot_say() -> None:
    """The three extensions are two-pair names, and the engine has no state for them."""
    assert omaha.DERIVED_PAIR_DETAILS == frozenset({"top_two", "middle_two", "bottom_two"})
    for name in omaha.DERIVED_PAIR_DETAILS:
        assert name not in ENGINE_NAMES, name


def test_the_map_covers_every_detail_state_and_lands_in_the_vocabulary() -> None:
    """Total on the engine's side, and no state is invented or dropped."""
    assert set(omaha.NATIVE_DETAIL_TO_STORED) == set(native.PairDetail)
    for state, stored in omaha.NATIVE_DETAIL_TO_STORED.items():
        if state is native.PairDetail.NONE:
            assert stored is None, "the one state the derivation has to answer"
        else:
            assert stored in omaha.STORED_PAIR_DETAILS, state


def test_exactly_one_state_needs_the_derivation() -> None:
    """A second ``None`` would be a second hole in the vocabulary."""
    unanswered = [state for state, stored in omaha.NATIVE_DETAIL_TO_STORED.items() if stored is None]
    assert unanswered == [native.PairDetail.NONE]


def test_every_stored_name_fits_the_column() -> None:
    """``pairDetail`` is ``VARCHAR(24)``; the vocabulary must not outgrow it."""
    assert max(len(name) for name in omaha.STORED_PAIR_DETAILS) <= 24


#: The vocabulary version 3 stored, as a record: no classifier produces these
#: names any more, and ``tests/helpers/hand_state_omaha_golden.py`` keeps one
#: version-3 name per corpus hand.
PAIR_DETAILS_V3: Final[tuple[str, ...]] = (
    "overpair",
    "top_pair",
    "middle_pair",
    "bottom_pair",
    "pocket_pair_below_board",
    "top_two",
    "middle_two",
    "bottom_two",
    "set",
    "trips",
)


def test_the_vocabulary_is_no_longer_than_the_one_it_replaces() -> None:
    """Every name fits the column version 3 already stored its longest name in."""
    assert max(len(name) for name in omaha.STORED_PAIR_DETAILS) <= max(len(name) for name in PAIR_DETAILS_V3)


# --------------------------------------------------------------------------- #
# The contract read as a poker player, one case at a time.
# --------------------------------------------------------------------------- #

#: Each case is a hand a player can read off the Omaha rule, with the name that
#: fact deserves. The expected value comes from the rule, not from today's code.
POKER_READ: Final[tuple[tuple[tuple[str, ...], tuple[str, ...], str | None], ...]] = (
    # One pair, by where the paired rank sits among the board's distinct ranks.
    (("Kd", "9h", "2c"), ("Kh", "Qc", "3d", "4s"), "top_pair"),
    (("Kd", "9h", "2c"), ("9c", "Qc", "3d", "4s"), "second_pair"),
    (("Kd", "9h", "8c", "3s"), ("8h", "Qc", "4d", "5c"), "low_pair"),
    (("Kd", "9h", "8c", "3s"), ("3h", "Qc", "4d", "5c"), "low_pair"),
    # A pocket pair above or below a board it does not touch.
    (("9h", "7d", "2c"), ("Ah", "Ac", "3h", "4s"), "overpair"),
    (("9h", "7d", "2c"), ("5h", "5c", "3h", "4s"), "underpair"),
    # A set is a pocket pair that meets the board; its name is the rank's position.
    (("Ah", "9d", "2c"), ("Ad", "As", "3h", "4s"), "top_set"),
    (("Ad", "Kd", "9d", "2c"), ("Ks", "Kh", "3h", "4s"), "middle_set"),
    (("Kd", "9d", "2c"), ("2h", "2s", "3h", "4s"), "bottom_set"),
    (("9h", "9d", "2c"), ("9c", "Qc", "3h", "4s"), "trips"),
    # The board's own pair and trips are facts of the board, and are named as such.
    (("9h", "9d", "2c"), ("Qh", "Jc", "3h", "4s"), "board_pair"),
    (("9h", "9d", "9c"), ("Qh", "Jc", "3h", "4s"), "board_trips"),
    # Two pair: the one shape the engine names, and the three it cannot name.
    (("Kd", "9h", "2c"), ("Kh", "9c", "3d", "4s"), "top_two"),
    (("Ah", "8d", "3c", "2s"), ("8h", "3d", "5d", "6c"), "middle_two"),
    (("Ah", "Kd", "3c", "2s"), ("3h", "2d", "9d", "9c"), "bottom_two"),
    # A pair of a rank the board already holds twice is a set with a hole card.
    (("Ah", "Kd", "7c"), ("Ad", "As", "2h", "3s"), "top_set"),
    # No pair at all: no pair detail to give.
    (("Ah", "Kd", "7c"), ("Qh", "Jc", "2h", "3s"), None),
)


@pytest.mark.parametrize(("board", "hole", "expected"), POKER_READ)
def test_the_name_a_poker_player_reads_off_the_rule(
    board: tuple[str, ...],
    hole: tuple[str, ...],
    expected: str | None,
) -> None:
    """Each case is read off the rule; the engine and the derivation must agree with it."""
    assert _stored_detail(board, hole, _features(board, hole)) == expected


def test_the_table_covers_the_whole_vocabulary() -> None:
    """Every name in the vocabulary is read off the rule above, and none is left out."""
    assert {name for _board, _hole, name in POKER_READ} == set(omaha.STORED_PAIR_DETAILS) | {None}


# --------------------------------------------------------------------------- #
# The sweeps: every board rank shape, and every branch of the detail tree.
# --------------------------------------------------------------------------- #


def _unpaired(pattern: tuple[int, ...]) -> bool:
    return max(pattern.count(rank) for rank in pattern) == 1


def _feasible(pattern: tuple[int, ...], hole_ranks: tuple[int, ...]) -> bool:
    """No rank can appear five times over a board and a hand together."""
    return all(pattern.count(rank) + hole_ranks.count(rank) <= len(SUITS) for rank in set(hole_ranks))


def _hole_shapes(pattern: tuple[int, ...]) -> list[tuple[int, ...]]:
    """One hand per branch of the detail tree, on this board.

    Three single pairs by position, three two-pairs, three pocket pairs (the
    board's top rank, one above it and one below it) and an unpaired hand.
    """
    top, second, bottom = _positions(pattern)
    distinct = sorted(set(pattern))
    third = distinct[-3] if len(distinct) >= 3 else distinct[0]
    off = _off_board(pattern)
    return [
        (top, *off[:3]),
        (second, *off[:3]),
        (bottom, *off[:3]),
        (top, second, *off[:2]),
        (second, third, *off[:2]),
        (third, bottom, *off[:2]),
        (top, top, *off[:2]),
        (off[-1], off[-1], *off[:2]),
        (off[0], off[0], *off[1:3]),
        (off[0], *off[1:4]),
    ]


def test_a_single_pair_on_an_unpaired_board_gets_its_position_name() -> None:
    """Every unpaired board rank shape, with the hole pairing exactly one rank once.

    Three off-board kickers make that rank the made hand's only pair, so the
    answer is the engine's ``top``/``second``/``low`` position and nothing else.
    """
    checked = 0
    promoted = 0  # the three kickers completed a straight, which outranks the pair
    for patterns in BOARD_PATTERNS.values():
        for pattern in patterns:
            if not _unpaired(pattern):
                continue  # a paired board makes two pair or trips with one hole card
            top, second, bottom = _positions(pattern)
            for rank in (top, second, bottom):
                board, hole = _cards(pattern, (rank, *_off_board(pattern)[:3]))
                features = _features(board, hole)
                if features.made is not native.MadeHand.PAIR:
                    # Three consecutive kickers beside a low board make a straight
                    # with two hole cards; a straight has no pair detail, and those
                    # hands are the no-gap sweep's business, not this one's.
                    assert features.made is native.MadeHand.STRAIGHT, (board, hole, features.made_name)
                    promoted += 1
                    continue
                expected = "top_pair" if rank == top else "second_pair" if rank == second else "low_pair"
                assert omaha.NATIVE_DETAIL_TO_STORED[features.detail] == expected, (
                    board,
                    hole,
                    features.detail_name,
                    expected,
                )
                checked += 1

    assert checked > 4_000, f"the sweep shrank: {checked} pairs over every unpaired board rank shape"
    assert promoted < checked, "most shapes must be a pair, or the construction is wrong"


def test_no_swept_case_can_make_a_flush() -> None:
    """The construction's own invariant, so a flush is never mistaken for a detail."""
    for patterns in BOARD_PATTERNS.values():
        for pattern in patterns:
            board, hole = _cards(pattern, tuple(_off_board(pattern)[:4]))
            board_suits = [card[1] for card in board]
            assert max(board_suits.count(suit) for suit in board_suits) < 3, board
            assert _features(board, hole).made not in (native.MadeHand.FLUSH, native.MadeHand.STRAIGHT_FLUSH)


def test_every_pair_hand_gets_a_stored_name() -> None:
    """No shape on any board leaves a pair, two pair or trips without a name.

    Whatever the engine cannot name goes through the derivation, which may only
    answer with the three recorded names -- this is what fails if it creeps.
    """
    residual: Counter[str] = Counter()
    for patterns in BOARD_PATTERNS.values():
        for pattern in patterns:
            for hole_ranks in _hole_shapes(pattern):
                if not _feasible(pattern, hole_ranks):
                    continue
                board, hole = _cards(pattern, hole_ranks)
                features = _features(board, hole)
                if features.made not in PAIR_MADE_HANDS:
                    continue
                stored = _stored_detail(board, hole, features)
                assert stored is not None, (board, hole, features.made_name)
                if omaha.NATIVE_DETAIL_TO_STORED[features.detail] is None:
                    assert stored in omaha.DERIVED_PAIR_DETAILS, (board, hole, stored)
                    residual[stored] += 1

    assert set(residual) == set(omaha.DERIVED_PAIR_DETAILS), sorted(residual)


def test_the_three_extensions_are_the_names_the_rule_gives_them() -> None:
    """Each extension is reached, and on the boards the rule says, not on luck.

    On an unpaired board with four or more distinct ranks: the top two ranks
    held make the top two; the second and third make a middle two; the third
    and the board's own bottom make a bottom two.
    """
    reached: set[str] = set()
    for patterns in BOARD_PATTERNS.values():
        for pattern in patterns:
            distinct = sorted(set(pattern))
            if len(distinct) < 4 or not _unpaired(pattern):  # noqa: PLR2004 - four distinct ranks
                continue
            top, second, bottom = _positions(pattern)
            third = distinct[-3]
            for hole_ranks, expected in (
                ((top, second), "top_two"),
                ((second, third), "middle_two"),
                ((third, bottom), "bottom_two"),
            ):
                board, hole = _cards(pattern, (*hole_ranks, *_off_board(pattern)[:2]))
                features = _features(board, hole)
                if features.made is not native.MadeHand.TWO_PAIR:
                    continue  # a straight outranks the two pair this shape makes
                assert _stored_detail(board, hole, features) == expected, (board, hole, expected)
                reached.add(expected)

    assert reached == set(omaha.DERIVED_PAIR_DETAILS), sorted(reached)


def test_the_position_names_narrow_the_old_middle_band_on_deep_boards() -> None:
    """The one place the new vocabulary is not a pure rename.

    Version 3 called every pair that was neither the board's top nor its bottom
    rank ``middle_pair``. Version 4 names only the **second highest** rank
    ``second_pair`` and calls everything below it ``low_pair``, so on a board
    with four or more distinct ranks a pair in between changes fact, not just
    wording: over every unpaired board rank shape on every street with a single
    pair, 1 976 of 6 551 shapes (30 %) move from ``middle_pair`` to ``low_pair``
    and 1 525 (23 %) keep the fact and change its word to ``second_pair``.
    ``tests/test_hand_state_omaha_golden.py`` pins the same move on the corpus,
    one recorded version-3 name at a time; this is the pair of hands that reads
    the rule most plainly.
    """
    # A-8-7-3 board: the pair of threes is below the second highest rank.
    assert omaha.classify_omaha_high(("3c", "4c", "5c", "6c"), ("2h", "3d", "7c", "8s")).pair_detail == "low_pair"
    # A-3-7 board: the pair of threes IS the second highest rank of three.
    assert omaha.classify_omaha_high(("3c", "4c", "5c", "6c"), ("2h", "3d", "7c")).pair_detail == "second_pair"
    assert omaha.classify_omaha_high(("2c", "4c", "5c", "6c"), ("2h", "3d", "7c")).pair_detail == "low_pair"


def test_every_version_3_name_has_a_place_in_the_new_vocabulary() -> None:
    """No version-3 name is left without a home, so the migration loses no fact.

    Three of the new names are fpdb's already (``top_two``, ``middle_two``,
    ``bottom_two``): the engine has no name for two pair, so they stay. The rest
    replace a version-3 name or name a fact the board states, which version 3
    left ``NULL``.
    """
    correspondence = {
        "top_pair": {"top_pair"},
        "middle_pair": {"second_pair", "low_pair"},
        "bottom_pair": {"low_pair"},
        "overpair": {"overpair"},
        "pocket_pair_below_board": {"underpair"},
        "top_two": {"top_two"},
        "middle_two": {"middle_two"},
        "bottom_two": {"bottom_two"},
        "set": {"top_set", "middle_set", "bottom_set"},
        "trips": {"trips"},
    }
    assert set(correspondence) == set(PAIR_DETAILS_V3), "the map covers the version-3 vocabulary exactly"
    counterparts = set().union(*correspondence.values())
    assert counterparts <= set(PAIR_DETAILS)
    assert set(PAIR_DETAILS) - counterparts == {"board_pair", "board_trips"}, "the two names version 3 could not say"
