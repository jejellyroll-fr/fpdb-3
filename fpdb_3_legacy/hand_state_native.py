"""The native Omaha hand features, typed, for four-card Omaha high (#1059).

``pe_hand_features.h`` answers, in C and behind ``pokereval``'s
``hand_features``, the questions :mod:`fpdb_3_legacy.hand_state_omaha` derives
in Python: the made hand under Omaha's two-plus-three rule, the pair detail, the
flush and straight draws, the nuts, and structural blockers. poker-eval exposes
them to Python from 1.3.5; this module is the whole of fpdb's reading of that
API, so a report, a study or a later classifier reads one typed record instead
of a dict of C field names.

What it deliberately is **not**:

* **not a second evaluator.** Nothing here derives a hand. The values are the
  engine's, translated into this project's vocabulary and nothing else: a rank
  that arrives as a 0-based index leaves as the 2-to-14 rank
  :func:`fpdb_3_legacy.board_features.card_rank` returns, and the per-suit array
  that arrives in the C layer's ``c, d, h, s`` order leaves in the ``h, d, c,
  s`` order every card string in fpdb uses (see the last section of this
  docstring). Those two translations are the whole of the module's arithmetic,
  and each is checked against the engine's own answer in
  ``tests/test_hand_state_native.py``.
* **not a fallback.** When the API is missing, or answers with a version this
  module does not know, :class:`NativeFeaturesUnavailable` names the reason and
  nothing is read. It never degrades quietly to the Python derivation:
  ``hand_state_omaha`` stays where it is, and stays the reference the native
  answer is checked against.
* **not a claim about five- and six-card Omaha.** The engine answers them and
  :func:`hand_features` will read them, but :data:`CLAIMED_HOLE_COUNTS` is what
  this project may present, and it is four cards until a later slice verifies
  the bigger games.

Known cards only: a placeholder, an unreadable string or a card that appears
twice is refused, and no hole-card count but the engine's four to six is
accepted, so a partial or unshown hand is never classified into a bucket it was
never in.

The suit order the engine does not translate
--------------------------------------------

Two of the board's fields are per suit: ``suit_count`` and ``nut_flush_card``.
Both are filled by the C layer in its own suit order, ``c, d, h, s``, while
``pokereval.card2string`` -- and therefore every card string in this project --
reads the same index as ``h, d, c, s``. Measured on four thousand random
boards, the engine's array is right in ``c, d, h, s`` and wrong if it is fed to
``card2string``: on ``Ah Kh Qh`` the engine's ``nut_flush_card`` is ``[12, 25,
35, 51]``, which is ``Ac, Ad, Jh, As`` in its own order -- the jack of hearts,
correctly, because the ace, king and queen are on the board -- and ``Ah, Ad,
Jc, As`` if ``card2string`` is asked to name them. The engine's own unit test
documents the same order in a comment (``# Ac, Ad, Ah, As`` for ``[12, 25, 38,
51]``). So this module decodes them explicitly, and
:meth:`BoardFeatures.nut_flush_card` is the accessor to use: it agrees with
:func:`fpdb_3_legacy.hand_state.nut_flush_card` on every board, which is the
test that keeps the decode honest.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum, IntFlag
from functools import lru_cache
from typing import Any, Final

from .equity import load_poker_eval
from .hand_state import EvaluatorUnavailable, HandStateError, UnknownHoleCards, _normalize, street_of

#: ``pe_hand_features.h``'s own version, carried into Python as
#: ``hand_features_version()``. A change here is a change of shape, not of build,
#: so it is refused rather than read.
HAND_FEATURES_VERSION: Final = 1

#: The hole-card counts the engine answers (``PE_HF_MIN_HOLE`` to
#: ``PE_HF_MAX_HOLE``).
ENGINE_HOLE_COUNTS: Final[frozenset[int]] = frozenset({4, 5, 6})

#: The hole-card counts this project may present as classified. Four cards is
#: PLO4 high, the only game this slice verifies; five and six are gated until
#: their own rule fixtures and holding-count performance gates exist (#1059).
CLAIMED_HOLE_COUNTS: Final[frozenset[int]] = frozenset({4})

#: The suits in the order the engine's C layer counts them, and in the order
#: every card string in this project is spelled. Only the per-suit arrays need
#: both; ``nut_flush_card`` is the field that arrives in the first and is used in
#: the second.
ENGINE_SUIT_ORDER: Final = "cdhs"
SUIT_ORDER: Final = "hdcs"

_RANKS: Final = "23456789TJQKA"
#: The engine's ranks are 0 for the deuce; this project's are 2 to 14.
_RANK_OFFSET: Final = 2
_CARDS_PER_RANK: Final = 13
_DECK: Final = 52

#: The engine's callables, each of which this module would otherwise discover by
#: AttributeError three layers down.
_REQUIRED_CALLABLES: Final = ("hand_features_version", "hand_features_board", "hand_features")

#: The fields the engine carries as a 0/1 flag, which this module types as bool.
_FLAG_FIELDS: Final = (
    "evaluated",
    "is_nuts",
    "nut_flush",
    "double_flush_draw",
    "combo_draw",
    "redraw",
    "straight_draw_to_nuts",
)


class NativeFeaturesUnavailable(EvaluatorUnavailable):
    """The installed engine cannot answer the typed Omaha hand features.

    Missing, older or reshaped, the reason is in the message, and there is no
    fallback: this project has one evaluator and does not answer a hand twice.

    It is an :class:`~fpdb_3_legacy.hand_state.EvaluatorUnavailable` and not just
    a :class:`~fpdb_3_legacy.hand_state.HandStateError` because the classifier now
    reads the hand through it: the store re-raises an environment fault instead
    of writing no row, and a whole population must not lose its rows because an
    engine is missing or old.
    """


# --------------------------------------------------------------------------- #
# The engine's vocabularies, as the integers it reports.
# --------------------------------------------------------------------------- #


class MadeHand(IntEnum):
    """``pe_hf_made_t``: the best hand from two hole and three board cards."""

    HIGH_CARD = 0
    PAIR = 1
    TWO_PAIR = 2
    TRIPS = 3
    STRAIGHT = 4
    FLUSH = 5
    FULL_HOUSE = 6
    QUADS = 7
    STRAIGHT_FLUSH = 8


class PairDetail(IntEnum):
    """``pe_hf_detail_t``: where the made hand sits against the board.

    "Top", "second" and "low" are positions among the board's *distinct* ranks,
    highest first: the highest is the top, the second highest the second, and
    anything below it the low. Since version 4 these are the stored names, so
    ``SECOND_PAIR`` is ``second_pair`` and ``LOW_PAIR`` is ``low_pair`` in
    ``hand_state.PAIR_DETAILS`` too (#1059).
    """

    NONE = 0
    OVERPAIR = 1
    UNDERPAIR = 2
    TOP_PAIR = 3
    SECOND_PAIR = 4
    LOW_PAIR = 5
    BOARD_PAIR = 6
    TOP_TWO_PAIR = 7
    TOP_SET = 8
    MIDDLE_SET = 9
    BOTTOM_SET = 10
    TRIPS = 11
    BOARD_TRIPS = 12


class FlushDraw(IntEnum):
    """``pe_hf_flush_draw_t``: the best flush draw over the four suits."""

    NONE = 0
    BACKDOOR = 1
    REGULAR = 2
    NUT = 3


class StraightDraw(IntEnum):
    """``pe_hf_straight_draw_t``: how many ranks complete a (higher) straight."""

    NONE = 0
    GUTSHOT = 1
    OPEN_ENDED = 2
    WRAP = 3


class Connectivity(IntEnum):
    """``pe_hf_connectivity_t``: the missing ranks inside the hole's tightest span."""

    NONE = 0
    RUNDOWN = 1
    HIGH = 2
    MEDIUM = 3
    LOW = 4


class Blocker(IntFlag):
    """``PE_HF_BLOCKS_*``: structural statements about the cards held."""

    NUT_FLUSH = 1
    NUT_STRAIGHT = 2
    BOARD_PAIR = 4
    TOP_CARD = 8


# --------------------------------------------------------------------------- #
# The typed records.
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class BoardFeatures:  # pylint: disable=too-many-instance-attributes  # one board's whole texture
    """What the engine knows about a board before any hand is dealt against it."""

    card_count: int
    #: Board cards of each rank, 13 entries, the deuce first: the engine's index
    #: order, which a dict would only restate.
    rank_count: tuple[int, ...]
    #: Board cards of each suit, in :data:`SUIT_ORDER` (``h, d, c, s``).
    suit_count: tuple[int, ...]
    rank_mask: int
    distinct_ranks: int
    #: The board's highest, second-highest and lowest distinct rank, as 2-to-14
    #: poker ranks, or ``None`` where the engine has no such rank.
    top_rank: int | None
    second_rank: int | None
    bottom_rank: int | None
    paired: bool
    max_suit: int
    monotone: bool
    flush_possible: bool
    straight_windows: int
    #: The top of the highest straight any two cards make with this board, and
    #: the ranks that straight has to take from the hole.
    nut_straight_top: int | None
    nut_straight_ranks: tuple[int, ...]
    #: Per suit, in :data:`SUIT_ORDER`: the highest card of that suit not on the
    #: board. Read it with :meth:`nut_flush_card`, which is what it is for.
    nut_flush_cards: tuple[str, str, str, str]
    nut_value: int

    def nut_flush_card(self, suit: str) -> str:
        """The card that makes the best flush in ``suit``, given this board."""
        if suit not in SUIT_ORDER:
            raise HandStateError(f"Unknown suit {suit!r}; a suit is one of {sorted(SUIT_ORDER)}")
        return self.nut_flush_cards[SUIT_ORDER.index(suit)]


@dataclass(frozen=True)
class HandFeatures:  # pylint: disable=too-many-instance-attributes  # one hand's whole reading
    """One four-to-six-card Omaha hand, as the engine reads it on a board."""

    hole_count: int
    #: Private structure: the hole cards alone, defined with or without a board.
    distinct_ranks: int
    highest_rank: int | None
    broadway_count: int
    paired_ranks: int
    trips_ranks: int
    rank_gaps: int
    rank_components: int
    longest_run: int
    #: Cards per suit, most first -- a shape, so ordered by count, not by suit.
    suit_shape: tuple[int, ...]
    suited_groups: int
    connectivity: Connectivity
    connectivity_name: str
    #: Evaluated: what the hand does on this board, under the two-plus-three rule.
    evaluated: bool
    made: MadeHand
    made_name: str
    made_value: int
    detail: PairDetail
    detail_name: str
    is_nuts: bool
    nut_flush: bool
    flush_draw: FlushDraw
    flush_draw_name: str
    double_flush_draw: bool
    straight_draw: StraightDraw
    straight_draw_name: str
    #: Unseen *cards* that complete the higher straight, not ranks: this
    #: project's own draw vocabulary counts ranks, and the two differ.
    straight_outs: int
    straight_draw_to_nuts: bool
    combo_draw: bool
    redraw: bool
    blockers: Blocker
    blocker_names: tuple[str, ...]


# --------------------------------------------------------------------------- #
# The engine, loaded once and checked.
# --------------------------------------------------------------------------- #


def _checked(backend: Any) -> Any:
    """The backend, once it is known to answer the shape this module reads."""
    if backend is None:
        raise NativeFeaturesUnavailable(
            "pokereval (pypoker-eval) could not be loaded, so the native Omaha hand features "
            "are unavailable; this project has no second evaluator",
        )
    missing = [name for name in _REQUIRED_CALLABLES if not callable(getattr(backend, name, None))]
    if missing:
        raise NativeFeaturesUnavailable(
            f"this pokereval exposes no typed Omaha hand features (it has no {', '.join(missing)}); "
            f"fpdb reads hand features version {HAND_FEATURES_VERSION}, exposed since poker-eval 1.3.5",
        )
    version = backend.hand_features_version()
    if version != HAND_FEATURES_VERSION:
        raise NativeFeaturesUnavailable(
            f"this pokereval answers hand features version {version} and fpdb reads version "
            f"{HAND_FEATURES_VERSION}: the shape of the answer changed, so none of it is read",
        )
    return backend


@lru_cache(maxsize=1)
def engine() -> Any:
    """The native backend, loaded and checked once per process.

    Raises :class:`NativeFeaturesUnavailable` -- it never returns ``None`` -- so
    a caller that expects features cannot find out later that there were none.
    """
    return _checked(load_poker_eval())


def available() -> bool:
    """Whether the native features can be read here. Never raises."""
    try:
        engine()
    except NativeFeaturesUnavailable:
        return False
    return True


def claimed(hole_count: int) -> bool:
    """Whether this project may present a hand of that many hole cards yet."""
    return hole_count in CLAIMED_HOLE_COUNTS


# --------------------------------------------------------------------------- #
# Cards, and the engine's two index conventions.
# --------------------------------------------------------------------------- #


def _engine_card(card: Any) -> str:
    """A card the engine encoded as ``rank + 13 * suit``, spelled as fpdb spells it.

    The rank half is the same in both encodings; the suit half is not, so the
    suit letter comes from :data:`ENGINE_SUIT_ORDER` and never from
    ``card2string``. See the module docstring.
    """
    value = int(card)
    if not 0 <= value < _DECK:
        raise HandStateError(f"The engine reported card {value}, which is not a card of the deck")
    suit, rank = divmod(value, _CARDS_PER_RANK)
    return f"{_RANKS[rank]}{ENGINE_SUIT_ORDER[suit]}"


def _rank_value(rank: Any) -> int | None:
    """A rank the engine reported as a 0-based index, as fpdb's 2-to-14 value."""
    value = int(rank)
    if value < 0:
        return None
    if value >= len(_RANKS):
        raise HandStateError(f"The engine reported rank {value}, which is not a rank")
    return value + _RANK_OFFSET


def _mask_ranks(rank_mask: Any) -> tuple[int, ...]:
    """The ranks a bitmask the engine reported holds, as 2-to-14 values, lowest first."""
    mask = int(rank_mask)
    return tuple(index + _RANK_OFFSET for index in range(len(_RANKS)) if mask >> index & 1)


def _nut_flush_cards(raw: Sequence[Any]) -> tuple[str, str, str, str]:
    """The board's four nut flush cards, in :data:`SUIT_ORDER`, decoded from the engine's order."""
    first, second, third, fourth = (_engine_card(raw[ENGINE_SUIT_ORDER.index(suit)]) for suit in SUIT_ORDER)
    return first, second, third, fourth


def _flag(features: dict[str, Any], name: str) -> bool:
    """One of the engine's 0/1 flags, as a bool; a missing one is a shape change."""
    if name not in features:
        raise HandStateError(f"The engine answered no {name!r} for this hand")
    return bool(int(features[name]))


def _refuse_a_duplicate(cards: Sequence[str]) -> None:
    """A card cannot appear twice: the engine answers that with a bare ``ValueError``.

    Checking first is what keeps every refusal a :class:`HandStateError`, with the
    duplicate in the message, instead of one from the C argument check leaking
    through whichever entry point forgot to look.
    """
    if len(set(cards)) != len(cards):
        raise HandStateError(f"Duplicate cards cannot be classified: {list(cards)}")


def _board_cards(board: Sequence[str]) -> tuple[str, ...]:
    """The board's cards, refused unless they are distinct and three to five of them."""
    cards = _normalize(board)
    street_of(cards)  # raises NotPostflop for anything but a flop, turn or river
    # The board alone has no second place for a card either, so every entry point
    # refuses a repeat here -- ``board_features`` included, which has no hand to
    # check it against.
    _refuse_a_duplicate(cards)
    return cards


def _hole_cards(hole: Sequence[str]) -> tuple[str, ...]:
    """The hole cards, refused unless the engine would answer them."""
    cards = _normalize(hole)
    if len(cards) not in ENGINE_HOLE_COUNTS:
        raise UnknownHoleCards(
            f"A native Omaha hand needs four, five or six known hole cards, not {len(cards)}; "
            f"a partial hand is not classified",
        )
    return cards


def _refuse_a_shared_card(board: Sequence[str], hole: Sequence[str]) -> None:
    """No card twice, and none in both places: the hole and the board are one set."""
    _refuse_a_duplicate([*hole, *board])


# --------------------------------------------------------------------------- #
# The reader.
# --------------------------------------------------------------------------- #


def _board_features(raw: dict[str, Any]) -> BoardFeatures:
    """One board, translated from the engine's dict into this project's spelling."""
    return BoardFeatures(
        card_count=int(raw["card_count"]),
        rank_count=tuple(int(count) for count in raw["rank_count"]),
        suit_count=tuple(int(raw["suit_count"][ENGINE_SUIT_ORDER.index(suit)]) for suit in SUIT_ORDER),
        rank_mask=int(raw["rank_mask"]),
        distinct_ranks=int(raw["distinct_ranks"]),
        top_rank=_rank_value(raw["top_rank"]),
        second_rank=_rank_value(raw["second_rank"]),
        bottom_rank=_rank_value(raw["bottom_rank"]),
        paired=_flag(raw, "paired"),
        max_suit=int(raw["max_suit"]),
        monotone=_flag(raw, "monotone"),
        flush_possible=_flag(raw, "flush_possible"),
        straight_windows=int(raw["straight_windows"]),
        nut_straight_top=_rank_value(raw["nut_straight_top"]),
        nut_straight_ranks=_mask_ranks(raw["nut_straight_need"]),
        nut_flush_cards=_nut_flush_cards(raw["nut_flush_card"]),
        nut_value=int(raw["nut_value"]),
    )


def _hand_features(raw: dict[str, Any]) -> HandFeatures:
    """One hand, translated from the engine's dict into this project's spelling."""
    features = HandFeatures(
        hole_count=int(raw["hole_count"]),
        distinct_ranks=int(raw["distinct_ranks"]),
        highest_rank=_rank_value(raw["highest_rank"]),
        broadway_count=int(raw["broadway_count"]),
        paired_ranks=int(raw["paired_ranks"]),
        trips_ranks=int(raw["trips_ranks"]),
        rank_gaps=int(raw["rank_gaps"]),
        rank_components=int(raw["rank_components"]),
        longest_run=int(raw["longest_run"]),
        suit_shape=tuple(int(count) for count in raw["suit_shape"]),
        suited_groups=int(raw["suited_groups"]),
        connectivity=Connectivity(raw["connectivity"]),
        connectivity_name=str(raw["connectivity_name"]),
        evaluated=_flag(raw, "evaluated"),
        made=MadeHand(raw["made"]),
        made_name=str(raw["made_name"]),
        made_value=int(raw["made_value"]),
        detail=PairDetail(raw["detail"]),
        detail_name=str(raw["detail_name"]),
        is_nuts=_flag(raw, "is_nuts"),
        nut_flush=_flag(raw, "nut_flush"),
        flush_draw=FlushDraw(raw["flush_draw"]),
        flush_draw_name=str(raw["flush_draw_name"]),
        double_flush_draw=_flag(raw, "double_flush_draw"),
        straight_draw=StraightDraw(raw["straight_draw"]),
        straight_draw_name=str(raw["straight_draw_name"]),
        straight_outs=int(raw["straight_outs"]),
        straight_draw_to_nuts=_flag(raw, "straight_draw_to_nuts"),
        combo_draw=_flag(raw, "combo_draw"),
        redraw=_flag(raw, "redraw"),
        blockers=Blocker(raw["blockers"]),
        blocker_names=tuple(str(name) for name in raw["blocker_names"]),
    )
    if not features.evaluated:  # pragma: no cover - the engine sets it from three board cards up
        raise HandStateError(
            f"The engine did not evaluate {features.hole_count} hole cards on a postflop board",
        )
    return features


# --------------------------------------------------------------------------- #
# What the rest of the project calls.
# --------------------------------------------------------------------------- #


def board_features(board: Sequence[str]) -> BoardFeatures:
    """The board's own texture, from three cards up.

    A board of no cards has private structure and no made hand, which is not a
    hand state; :func:`hand_features` is what a postflop caller wants anyway.
    """
    cards = _board_cards(board)
    return _board_features(engine().hand_features_board(list(cards)))


def hand_features(board: Sequence[str], hole: Sequence[str]) -> HandFeatures:
    """One hand on one board, under Omaha's two-plus-three rule.

    ``hole`` is four, five or six known cards -- the engine accepts all three,
    and :data:`CLAIMED_HOLE_COUNTS` says which of them this project presents. A
    duplicated card, a placeholder or a card in both places is refused with the
    reason rather than passed to the engine's argument check.
    """
    cards = _board_cards(board)
    holes = _hole_cards(hole)
    _refuse_a_shared_card(cards, holes)
    return _hand_features(engine().hand_features(list(cards), list(holes)))


def hand_features_batch(board: Sequence[str], hands: Sequence[Sequence[str]]) -> tuple[HandFeatures, ...]:
    """The same answer for many hands on one board, which is what a report reads."""
    cards = _board_cards(board)
    hole_sets = tuple(_hole_cards(hole) for hole in hands)
    for holes in hole_sets:
        _refuse_a_shared_card(cards, holes)
    raw = engine().hand_features_batch(list(cards), [list(holes) for holes in hole_sets])
    return tuple(_hand_features(features) for features in raw)


__all__ = [
    "CLAIMED_HOLE_COUNTS",
    "ENGINE_HOLE_COUNTS",
    "ENGINE_SUIT_ORDER",
    "HAND_FEATURES_VERSION",
    "SUIT_ORDER",
    "Blocker",
    "BoardFeatures",
    "Connectivity",
    "FlushDraw",
    "HandFeatures",
    "MadeHand",
    "NativeFeaturesUnavailable",
    "PairDetail",
    "StraightDraw",
    "available",
    "board_features",
    "claimed",
    "engine",
    "hand_features",
    "hand_features_batch",
]
