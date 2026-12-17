"""The native Omaha hand features, read through the adapter (#1059).

Two jobs, kept apart on purpose.

**Independent rule fixtures.** Each case below is a hand a poker player can read
off the rule -- *exactly two* hole cards and *exactly three* board cards -- and
the expected values are what that reading says. Where the engine and the reading
disagreed, the reading was rechecked: Omaha's "exactly two" rule is easy to
apply one card too loosely, and a draw is counted on *the next board card*, not
on the board as it stands. Both are noted where they bite.

**Equivalence with the Python derivation.** ``hand_state_omaha`` derives the same
features from the same definitions and is the reference this answer is checked
against. The two are compared on a fixed corpus, and every place they differ is
recorded by name in :data:`DETAIL_DIFFERENCES` and :data:`DRAW_DIFFERENCES`:
``test_the_difference_list_is_complete`` fails both when a new difference
appears and when a recorded one stops happening.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from fpdb_3_legacy import hand_state_native as native
from fpdb_3_legacy.board_features import card_rank
from fpdb_3_legacy.equity import load_poker_eval
from fpdb_3_legacy.hand_state import nut_flush_card as project_nut_flush_card
from fpdb_3_legacy.hand_state_omaha import classify_omaha_high, nut_straight_needs, straight_outs

RANKS = "23456789TJQKA"
SUITS = "hdcs"

#: Whether an engine is installed at all. The rule fixtures skip when there is
#: none, and **fail** when there is one that answers another feature version --
#: which is why this asks the loader rather than ``available()``.
BACKEND_INSTALLED = load_poker_eval() is not None
needs_native = pytest.mark.skipif(not BACKEND_INSTALLED, reason="the native equity backend is not installed")

#: The native made-hand names, and this project's: one order of nine hands under
#: two spellings (``pe_hf_made_t`` and ``Card.hands``).
MADE_HANDS = {
    "high_card": "high_card",
    "pair": "one_pair",
    "two_pair": "two_pair",
    "trips": "three_of_a_kind",
    "straight": "straight",
    "flush": "flush",
    "full_house": "full_house",
    "quads": "four_of_a_kind",
    "straight_flush": "straight_flush",
}

#: The detail names that state the same fact as a project detail name, as
#: ``(native, project)`` pairs. ``None`` is the project's "no detail": a pair the
#: board holds on its own has none, in either vocabulary.
SAME_DETAILS: frozenset[tuple[str, str | None]] = frozenset(
    {
        ("overpair", "overpair"),
        ("underpair", "pocket_pair_below_board"),
        ("top_pair", "top_pair"),
        ("second_pair", "middle_pair"),
        ("low_pair", "bottom_pair"),
        ("top_two_pair", "top_two"),
        ("trips", "trips"),
        ("top_set", "set"),
        ("middle_set", "set"),
        ("bottom_set", "set"),
        ("board_pair", None),
        ("board_trips", None),
        ("none", None),
    },
)

#: Where the two state a different fact, not a different word for the same one:
#: ``(native detail, project detail)`` and why the two are not the same claim.
DETAIL_DIFFERENCES: dict[tuple[str, str | None], str] = {
    ("low_pair", "middle_pair"): (
        "the native 'low' pair is any rank below the board's second-highest; fpdb calls only the "
        "board's lowest 'bottom' and every rank above it 'middle', so on a board of four or five "
        "distinct ranks a pair of the third rank is low to one and middle to the other"
    ),
    ("none", "top_two"): (
        "the native names two pair only when both pairs are the board's top two ranks, each held "
        "once; fpdb names top two whenever the higher pair is at least the board's highest, which "
        "also covers a pocket pair over a board that pairs"
    ),
    ("none", "middle_two"): "fpdb names, by position, the two pairs the native leaves unnamed",
    ("none", "bottom_two"): "and the two pairs at or under the board's lowest rank",
}

#: Every difference in the straight draws: a draw fpdb has and the native
#: features do not, keyed by the native name and the project names it lacks.
DRAW_DIFFERENCES: frozenset[tuple[str, tuple[str, ...]]] = frozenset(
    {("none", ("backdoor_straight_draw",))},
)

#: ``(native flush-draw name, project draw names)``: four states, four meanings.
FLUSH_DRAWS: dict[str, frozenset[str]] = {
    "none": frozenset(),
    "backdoor": frozenset({"backdoor_flush_draw"}),
    "regular": frozenset({"flush_draw"}),
    "nut": frozenset({"nut_flush_draw"}),
}

#: ``(native straight-draw name, project draw names)``: by how many ranks complete.
STRAIGHT_DRAWS: dict[str, frozenset[str]] = {
    "none": frozenset(),
    "gutshot": frozenset({"gutshot"}),
    "open_ended": frozenset({"open_ended_straight_draw"}),
    "wrap": frozenset({"wrap"}),
}

#: Every straight-draw name in this project's vocabulary -- including the one the
#: native features have no state for, which is what :data:`DRAW_DIFFERENCES` records.
PROJECT_STRAIGHT_DRAWS: frozenset[str] = frozenset().union(*STRAIGHT_DRAWS.values()) | {"backdoor_straight_draw"}

#: The blockers both vocabularies have. The native ``top_card`` (a hole card of
#: the *top board rank*) and fpdb's ``overcard_blocker`` (a hole card above
#: *every* board rank) are different rules, and neither is the other.
BLOCKERS_SAME = {
    "nut_flush": "nut_flush_blocker",
    "board_pair": "paired_board_blocker",
    "nut_straight": "nut_straight_blocker",
}

#: Boards covering every rank shape, every suit shape and both streets' draws.
CORPUS_BOARDS = (
    ("Ah", "Kd", "7c"),
    ("Ah", "Kh", "Qh"),
    ("9h", "Ts", "Jd"),
    ("8c", "9d", "2h"),
    ("3d", "2c", "3s"),
    ("7h", "7d", "2c"),
    ("Ac", "Kc", "7d"),
    ("Qd", "7c", "Qh"),
    ("Ah", "Kd", "8c", "3s"),
    ("Ah", "8d", "3c", "2s"),
    ("Ah", "Kd", "3c", "2s"),
    ("Ah", "Kd", "7c", "2s"),
    ("9h", "Th", "8c", "2d"),
    ("9h", "4h", "Ts", "3s"),
    ("2c", "Kh", "2h", "3d"),
    ("Qd", "8c", "4h", "2s"),
    ("Ah", "Kh", "Qh", "Jh"),
    ("2h", "5h", "8h", "9h", "Ts"),
    ("3d", "2c", "3s", "Kc", "8d"),
    ("9h", "Ts", "Jd", "2c", "4s"),
    ("Ah", "Kd", "7c", "2s", "9h"),
)

#: Hands written for the difference list: one guaranteed case per recorded
#: difference, so the list cannot be satisfied by a corpus that stops covering it.
DIFFERENCE_HANDS = (
    # A pair of eights on a board of four ranks: low to the native, middle to fpdb.
    (("Ah", "Kd", "8c", "3s"), ("8h", "5c", "4d", "2c")),
    # Aces over a paired board: fpdb's top two, unnamed by the native.
    (("Qd", "7c", "Qh"), ("Ad", "As", "5s", "6h")),
    # Eights and treys between an ace and a deuce: fpdb's middle two.
    (("Ah", "8d", "3c", "2s"), ("8h", "3d", "5d", "6c")),
    # Treys and deuces under an ace and a king: fpdb's bottom two.
    (("Ah", "Kd", "3c", "2s"), ("3h", "2d", "9d", "9c")),
    # No draw yet on the flop, but two more board cards would make a straight:
    # a draw fpdb has and the native features do not.
    (("Ah", "2c", "8h"), ("Kd", "Jd", "7d", "Ts")),
)

#: Hands that exercise a *mapping* rather than a difference. fpdb names each
#: suit's flush draw; the engine reports one state for the hand -- the best of
#: them -- plus ``double_flush_draw`` for the multiplicity. Only a board of four
#: cards or more can hold two flush draws, so there is no flop case.
EXTRA_HANDS = (
    # Hearts: the nut draw (the ace is not on the board). Spades: a plain one.
    (("9h", "4h", "Ts", "3s"), ("Ah", "Kh", "Qs", "Js")),
    # Both plain, which is the state the two suits collapse into.
    (("9h", "4h", "Ts", "3s"), ("Kh", "Qh", "Qs", "Js")),
)

#: Four-card holdings drawn per board of the corpus, in a fixed order.
CORPUS_HANDS_PER_BOARD = 12


def _deck_without(board: Sequence[str]) -> list[str]:
    return [rank + suit for rank in RANKS for suit in SUITS if rank + suit not in set(board)]


def _corpus() -> Iterator[tuple[tuple[str, ...], tuple[str, ...]]]:
    """Every (board, hole) pair of the corpus, in an order that never varies."""
    yield from DIFFERENCE_HANDS
    yield from EXTRA_HANDS
    for board in CORPUS_BOARDS:
        pool = _deck_without(board)
        for start in range(CORPUS_HANDS_PER_BOARD):
            yield board, tuple(pool[(start * 7 + offset) % len(pool)] for offset in range(4))


def _features(board: Sequence[str], hole: Sequence[str]) -> native.HandFeatures:
    return native.hand_features(board, hole)


def _project_straight_draws(state_draws: Iterable[str]) -> frozenset[str]:
    """The project's straight draws that the native vocabulary can also state.

    Deliberately filtered: the equivalence tests compare like with like, and the
    names the native side has no state for are the recorded differences.
    """
    known = frozenset().union(*STRAIGHT_DRAWS.values())
    return frozenset(name for name in state_draws if name in known)


def _project_flush_draws(state_draws: Iterable[str]) -> frozenset[str]:
    known = frozenset().union(*FLUSH_DRAWS.values())
    return frozenset(name for name in state_draws if name in known)


def _best_flush_draw(state_draws: Iterable[str]) -> str:
    """The native state that names the best of the project's per-suit flush draws.

    The project names each suit's draw, so a hand can be a flush draw in one suit
    and a nut flush draw in another; the engine reports the best of them and puts
    the multiplicity in ``double_flush_draw``.
    """
    draws = _project_flush_draws(state_draws)
    if draws & FLUSH_DRAWS["nut"]:
        return "nut"
    if draws & FLUSH_DRAWS["regular"]:
        return "regular"
    if draws & FLUSH_DRAWS["backdoor"]:
        return "backdoor"
    return "none"


# --------------------------------------------------------------------------- #
# The engine this checkout actually has.
# --------------------------------------------------------------------------- #


@needs_native
def test_the_installed_engine_answers_the_version_this_module_reads() -> None:
    """Not a skip when an engine is present: a wrong version is a broken checkout.

    ``available()`` is ``False`` for an engine that answers another version, so
    gating the fixtures on it would let them all skip on the one machine that
    had an engine. This asks the version outright, and therefore fails.
    """
    assert native.engine().hand_features_version() == native.HAND_FEATURES_VERSION
    assert native.available() is True


@needs_native
def test_the_adapter_answers_a_typed_record_and_not_a_dict() -> None:
    features = _features(("Ah", "Kd", "7c"), ("As", "Ks", "Qd", "Jc"))

    assert isinstance(features, native.HandFeatures)
    assert isinstance(features.made, native.MadeHand)
    with pytest.raises(FrozenInstanceError):
        features.made_name = "quads"  # type: ignore[misc]


# --------------------------------------------------------------------------- #
# Independent Omaha-rule fixtures.
# --------------------------------------------------------------------------- #


@needs_native
class TestTheReadingOfAHand:
    """What the cards are, read as an Omaha player reads them."""

    def test_a_board_flush_is_not_a_flush_with_one_suited_hole_card(self) -> None:
        """``Ah Kh Qh`` and one heart: a flush takes two hole cards, so this is ace high.

        The five cards played are two of the hole and three of the board, so the
        four hearts here can never be five.
        """
        one_heart = _features(("Ah", "Kh", "Qh"), ("Jh", "2c", "3d", "4s"))

        assert one_heart.made is native.MadeHand.HIGH_CARD
        assert one_heart.made_name == "high_card"
        assert one_heart.nut_flush is False

    def test_a_board_flush_is_a_flush_with_two_suited_hole_cards(self) -> None:
        """The same board, two hearts in the hole: A-K-Q-J-9 of hearts, and the nut flush."""
        two_hearts = _features(("Ah", "Kh", "Qh"), ("Jh", "9h", "2c", "3d"))

        assert two_hearts.made is native.MadeHand.FLUSH
        # The nut card of hearts is the jack, because the ace, king and queen are
        # on the board, and this hand holds it.
        assert two_hearts.nut_flush is True
        assert two_hearts.blockers & native.Blocker.NUT_FLUSH

    def test_a_board_straight_that_needs_one_hole_card_does_not_exist(self) -> None:
        """``9 T J Q`` on the board with an eight in the hole is *not* an 8-9-T-J-Q straight.

        A Hold'em player has it: the eight plays with four board cards. Omaha takes
        exactly three board cards, so the eight has to bring a second hole card
        with it, and with ``8 2 3 4`` nothing does.
        """
        one_hole_card = _features(("9h", "Ts", "Jd", "Qc"), ("8h", "2c", "3d", "4s"))

        assert one_hole_card.made is native.MadeHand.HIGH_CARD

    def test_the_same_straight_exists_once_a_second_hole_card_joins_it(self) -> None:
        """``8 9`` in the hole with ``T J Q`` on the board is 8-9-T-J-Q: two hole, three board."""
        two_hole_cards = _features(("9h", "Ts", "Jd", "Qc"), ("8h", "9c", "3d", "4s"))

        assert two_hole_cards.made is native.MadeHand.STRAIGHT

    def test_a_straight_from_two_hole_and_three_board_cards(self) -> None:
        """``Q K`` in the hole with ``9 T J`` on the board: K-Q-J-T-9, the nut straight."""
        straight = _features(("9h", "Ts", "Jd"), ("Qc", "Kh", "2c", "3d"))

        assert straight.made is native.MadeHand.STRAIGHT
        assert straight.is_nuts is True

    def test_the_pair_detail_is_read_against_the_board(self) -> None:
        """Aces on an ace-high flop are top pair; two aces in the hole are a set."""
        top_pair = _features(("Ah", "9d", "2c"), ("Ad", "Ks", "3h", "4s"))
        set_of_aces = _features(("Ah", "9d", "2c"), ("Ad", "As", "3h", "4s"))

        assert (top_pair.made, top_pair.detail) == (native.MadeHand.PAIR, native.PairDetail.TOP_PAIR)
        assert (set_of_aces.made, set_of_aces.detail) == (native.MadeHand.TRIPS, native.PairDetail.TOP_SET)


@needs_native
class TestTheDraws:
    """Draws are counted under the same rule, with one card still to come."""

    def test_a_wrap_counts_every_rank_that_completes(self) -> None:
        """``J T 7 6`` on ``8 9 2``: five ranks complete it, and that is a wrap.

        Q and 7 finish J-T-9-8; 5 and T finish 6-7-8-9; J and Q finish 9-T... each
        of the five ranks is one board card short. Twenty unseen cards of them,
        because three of that pool are in this hand.
        """
        wrap = _features(("8c", "9d", "2h"), ("Jh", "Ts", "7s", "6d"))

        assert wrap.made is native.MadeHand.HIGH_CARD, "no straight yet: the board is three cards"
        assert wrap.straight_draw is native.StraightDraw.WRAP
        assert wrap.straight_outs == 20
        assert wrap.straight_draw_to_nuts is True

    def test_a_gutshot_is_one_completing_rank(self) -> None:
        """``Q K`` on ``9 T J`` already has the straight, and only an ace improves it."""
        gutshot = _features(("9h", "Ts", "Jd"), ("Qc", "Kh", "2c", "3d"))

        assert gutshot.straight_draw is native.StraightDraw.GUTSHOT
        assert gutshot.straight_outs == 4, "the four aces, none of them visible"

    def test_a_flush_draw_is_two_hole_and_two_board_cards(self) -> None:
        """``Jh 8h`` on ``9h Th 2c`` is a flush draw, and a wrap beside it."""
        draw = _features(("9h", "Th", "2c"), ("Jh", "8h", "Qd", "3s"))

        assert draw.flush_draw is native.FlushDraw.REGULAR
        assert draw.flush_draw_name == "regular"
        # K, Q, J, 8 and 7 each complete a straight once the turn is out, so this
        # is a wrap and not the two-rank draw it looks like on the flop alone.
        assert draw.straight_draw is native.StraightDraw.WRAP
        assert draw.combo_draw is True, "a flush draw with an open-ended straight draw or better"

    def test_a_combo_draw_needs_an_open_ended_straight_draw_not_a_gutshot(self) -> None:
        """``Jh 7h`` on ``9h Th 2c``: a flush draw with only the eight completing a straight.

        Only 7-8-9-T-J is reachable, and the board owes it the eight, so this is a
        gutshot: a flush draw beside it is not a combo draw.
        """
        flush_and_gutshot = _features(("9h", "Th", "2c"), ("Jh", "7h", "3d", "4s"))

        assert flush_and_gutshot.flush_draw is native.FlushDraw.REGULAR
        assert flush_and_gutshot.straight_draw is native.StraightDraw.GUTSHOT
        assert flush_and_gutshot.combo_draw is False

    def test_a_double_flush_draw_is_two_suits_that_both_can_flush(self) -> None:
        """``Ah Kh Qs Js`` on ``9h 4h Ts 3s``: hearts and spades are both two-plus-two."""
        double = _features(("9h", "4h", "Ts", "3s"), ("Ah", "Kh", "Qs", "Js"))

        assert double.double_flush_draw is True
        # The better of the two is the nut one: the ace of hearts is not on the board.
        assert double.flush_draw is native.FlushDraw.NUT
        assert double.flush_draw_name == "nut"

    def test_a_redraw_is_a_made_straight_still_drawing(self) -> None:
        """``Q J`` on ``9 T 8`` is a straight, and two hearts make it a flush draw as well."""
        straight_and_draw = _features(("9h", "Th", "8c", "2d"), ("Jh", "Qh", "3c", "4s"))

        assert straight_and_draw.made is native.MadeHand.STRAIGHT
        assert straight_and_draw.flush_draw is native.FlushDraw.REGULAR
        assert straight_and_draw.redraw is True

    def test_a_made_flush_has_no_draw(self) -> None:
        """Past a straight nothing draws: a flush is not improved by one card."""
        flush = _features(("Ah", "Kh", "Qh"), ("Jh", "9h", "2c", "3d"))

        assert flush.made is native.MadeHand.FLUSH
        assert flush.flush_draw is native.FlushDraw.NONE
        assert flush.straight_draw is native.StraightDraw.NONE
        assert flush.combo_draw is False
        assert flush.redraw is False

    def test_nothing_draws_on_the_river(self) -> None:
        """With the board complete, a draw is a hand that cannot improve."""
        river = _features(("2h", "5h", "8h", "9h", "Ts"), ("Ah", "Kd", "Qc", "Js"))

        assert river.made is native.MadeHand.STRAIGHT, "Q-J with T-9-8, and one heart is not a flush"
        assert (river.flush_draw, river.straight_draw, river.combo_draw, river.redraw) == (
            native.FlushDraw.NONE,
            native.StraightDraw.NONE,
            False,
            False,
        )


@needs_native
class TestNutness:
    """``is_nuts`` is a statement about the deck, not about an opponent's range."""

    def test_the_nuts_is_the_nuts(self) -> None:
        """Three aces on an ace-high flop, with the fourth ace accounted for."""
        aces = _features(("Ah", "Kd", "7c"), ("Ad", "As", "2h", "3s"))

        assert aces.made is native.MadeHand.TRIPS
        assert aces.is_nuts is True

    def test_a_hand_that_blocks_the_nuts_is_not_flagged_as_the_nuts(self) -> None:
        """Threes full of deuces, holding the trey that quads would need.

        On ``3d 2c 3s`` with ``3c 2d`` the only hand that beats threes full is
        quad threes, which needs the third trey -- and this hand holds it. So no
        opponent can hold it, and the project calls this the nuts; the native
        flag counts the player's own cards as available and says it is not.
        """
        boat = _features(("3d", "2c", "3s"), ("Jc", "2d", "3c", "5h"))

        assert boat.made is native.MadeHand.FULL_HOUSE
        assert boat.is_nuts is False


@needs_native
class TestBlockers:
    """Structural flags about the cards held -- never a removal effect on a range."""

    def test_the_nut_flush_blocker_needs_a_live_suit_and_its_nut_card(self) -> None:
        """The king of hearts on ``Ah 9h 2c`` blocks: that suit is live and the king is its nut card."""
        blocking = _features(("Ah", "9h", "2c"), ("Kh", "Qd", "Jc", "3s"))

        assert blocking.blockers & native.Blocker.NUT_FLUSH
        assert "nut_flush" in blocking.blocker_names

    def test_the_nut_straight_blocker_holds_a_rank_the_nut_straight_needs(self) -> None:
        """``9 T J`` needs the queen and the king from the hole for its nut straight."""
        blocking = _features(("9h", "Ts", "Jd"), ("Qc", "Kh", "2c", "3d"))
        board = native.board_features(("9h", "Ts", "Jd"))

        assert blocking.blockers & native.Blocker.NUT_STRAIGHT
        assert board.nut_straight_ranks == (card_rank("Q"), card_rank("K"))
        assert board.nut_straight_top == card_rank("K")

    def test_a_paired_board_blocker_is_a_card_of_the_paired_rank(self) -> None:
        """The third seven blocks the boats and the quads a paired seven board makes."""
        blocking = _features(("7h", "7d", "2c"), ("7c", "Kd", "3s", "4s"))

        assert blocking.blockers & native.Blocker.BOARD_PAIR
        assert blocking.made is native.MadeHand.TRIPS
        assert blocking.detail is native.PairDetail.TRIPS

    def test_the_top_card_blocker_is_not_the_project_s_overcard_blocker(self) -> None:
        """One is a card of the top board rank; the other a card above the whole board."""
        on_the_top_rank = _features(("7h", "7d", "2c"), ("7c", "3s", "5d", "4d"))
        above_the_board = _features(("9h", "5d", "2c"), ("Kd", "3s", "4h", "6c"))

        assert on_the_top_rank.blockers & native.Blocker.TOP_CARD
        # A king over 9-5-2 is above every board card but is not a board rank.
        assert not above_the_board.blockers & native.Blocker.TOP_CARD
        project = classify_omaha_high(("Kd", "3s", "4h", "6c"), ("9h", "5d", "2c"))
        assert "overcard_blocker" in project.blockers


@needs_native
class TestWhatIsRefused:
    """Known cards only, and a duplicate is a bug in the caller."""

    def test_a_card_on_the_board_and_in_the_hole_is_refused(self) -> None:
        with pytest.raises(native.HandStateError, match="Duplicate"):
            _features(("Ah", "Kd", "7c"), ("Ah", "Ks", "Qd", "Jc"))

    def test_a_card_twice_in_the_hole_is_refused(self) -> None:
        with pytest.raises(native.HandStateError, match="Duplicate"):
            _features(("Ah", "Kd", "7c"), ("As", "As", "Qd", "Jc"))

    @pytest.mark.parametrize("board", [("Ah", "Ah", "Kd"), ("Ah", "Kd", "Kd"), ("Ah", "Kd", "7c", "Ah")])
    def test_a_board_holding_a_card_twice_is_refused_by_every_entry_point(self, board: tuple[str, ...]) -> None:
        """A board has no second place for a card, and ``board_features`` has no hand to check against.

        All three entry points must refuse it themselves. ``HandStateError`` is a
        ``ValueError`` subclass, so an assertion on it cannot be satisfied by the
        engine's bare ``ValueError`` escaping the C argument check -- which is
        exactly what the board-only path used to let happen.
        """
        hole = tuple(_deck_without(board)[:4])

        with pytest.raises(native.HandStateError, match="Duplicate cards cannot be classified"):
            native.board_features(board)
        with pytest.raises(native.HandStateError, match="Duplicate cards cannot be classified"):
            _features(board, hole)
        with pytest.raises(native.HandStateError, match="Duplicate cards cannot be classified"):
            native.hand_features_batch(board, [hole])

    def test_the_three_entry_points_refuse_a_duplicate_with_the_same_words(self) -> None:
        """One refusal, one sentence: a caller can match on it whichever path it took."""
        board = ("Ah", "Ah", "Kd")
        hole = tuple(_deck_without(board)[:4])
        calls = (
            lambda: native.board_features(board),
            lambda: _features(board, hole),
            lambda: native.hand_features_batch(board, [hole]),
        )

        sentences = set()
        for call in calls:
            with pytest.raises(native.HandStateError) as refused:
                call()
            sentences.add(str(refused.value).split(":", 1)[0])

        assert sentences == {"Duplicate cards cannot be classified"}

    @pytest.mark.parametrize("dead", ["__", "0x", "", "Zz", "1h"])
    def test_a_card_that_is_not_a_card_is_refused(self, dead: str) -> None:
        with pytest.raises(native.UnknownHoleCards):
            _features(("Ah", "Kd", "7c"), ("As", dead, "Qd", "Jc"))

    @pytest.mark.parametrize("hole", [(), ("Ah",), ("Ah", "Kd"), ("Ah", "Kd", "Qc", "Js", "2c", "3d", "4h")])
    def test_a_hole_card_count_that_is_not_omaha_is_refused(self, hole: tuple[str, ...]) -> None:
        """Two hole cards is a Hold'em hand, and seven is no game at all."""
        with pytest.raises(native.UnknownHoleCards, match="known hole cards"):
            _features(("Ah", "Kd", "7c"), hole)

    @pytest.mark.parametrize("board", [(), ("Ah",), ("Ah", "Kd"), ("Ah", "Kd", "7c", "2s", "9h", "3d")])
    def test_a_board_that_is_not_postflop_is_refused(self, board: tuple[str, ...]) -> None:
        with pytest.raises(native.HandStateError):
            _features(board, ("As", "Ks", "Qd", "Jc"))

    @pytest.mark.parametrize("dead", ["__", "0x", "", "Zz"])
    def test_an_unreadable_board_card_is_refused_by_the_board_path(self, dead: str) -> None:
        """A placeholder on a board-only call is refused here too, never handed to the engine."""
        with pytest.raises(native.UnknownHoleCards):
            native.board_features(("Ah", "Kd", dead))


@needs_native
class TestTheCardCountsTheEngineAnswers:
    """Four cards is claimed; five and six are answered and gated."""

    def test_four_card_omaha_is_claimed(self) -> None:
        assert native.claimed(4) is True
        assert native.CLAIMED_HOLE_COUNTS == frozenset({4})

    @pytest.mark.parametrize("hole_count", [5, 6])
    def test_five_and_six_card_omaha_are_answered_but_not_claimed(self, hole_count: int) -> None:
        """The engine reads them; nothing in this project presents them yet."""
        board = ("Ah", "Kd", "7c")

        features = _features(board, tuple(_deck_without(board)[:hole_count]))

        assert features.hole_count == hole_count
        assert features.evaluated is True
        assert native.claimed(hole_count) is False
        assert hole_count in native.ENGINE_HOLE_COUNTS

    @pytest.mark.parametrize("game", ["5_omahahi", "6_omahahi"])
    def test_the_classifier_still_refuses_five_and_six_card_omaha(self, game: str) -> None:
        """Nothing upstream of a report may claim what the adapter can merely read."""
        from fpdb_3_legacy import hand_state  # noqa: PLC0415 - only this test needs it

        assert hand_state.unsupported_reason(game) is not None
        with pytest.raises(hand_state.UnsupportedGame):
            hand_state.classify(("Ah", "Kd", "7c", "2s", "9h"), ("As", "Ks", "Qd", "Jc", "2h"), game=game)


# --------------------------------------------------------------------------- #
# The version gate: the adapter refuses rather than degrading.
# --------------------------------------------------------------------------- #


class _StubEngine:
    """A backend that answers what a test tells it to, and nothing else."""

    def __init__(self, version: Any = 1, *, with_board: bool = True, with_hand: bool = True) -> None:
        if with_hand:
            self.hand_features = lambda board, hole: {}
        if with_board:
            self.hand_features_board = lambda board: {}
        self.hand_features_version = lambda: version


@pytest.fixture
def stand_in_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Install a stand-in backend for the adapter, and put the real one back after."""

    def install(backend: Any) -> None:
        monkeypatch.setattr(native, "load_poker_eval", lambda: backend)
        native.engine.cache_clear()

    yield install
    monkeypatch.undo()
    native.engine.cache_clear()


class TestTheVersionGate:
    """A wrong engine is named and refused, never quietly worked around."""

    def test_no_backend_is_refused_by_name(self, stand_in_engine: Any) -> None:
        stand_in_engine(None)

        with pytest.raises(native.NativeFeaturesUnavailable, match="could not be loaded"):
            native.engine()
        assert native.available() is False

    @pytest.mark.parametrize("version", [0, 2, 3, None, "1"])
    def test_a_version_other_than_one_is_refused(self, stand_in_engine: Any, version: Any) -> None:
        """The shape changed, so none of it is read -- and the string "1" is not the number 1."""
        stand_in_engine(_StubEngine(version))

        with pytest.raises(native.NativeFeaturesUnavailable, match="hand features version"):
            native.engine()
        assert native.available() is False

    def test_an_engine_without_the_hand_features_api_is_refused(self, stand_in_engine: Any) -> None:
        stand_in_engine(_StubEngine(1, with_hand=False))

        with pytest.raises(native.NativeFeaturesUnavailable, match="hand_features"):
            native.engine()

    def test_an_engine_without_the_board_api_is_refused(self, stand_in_engine: Any) -> None:
        stand_in_engine(_StubEngine(1, with_board=False))

        with pytest.raises(native.NativeFeaturesUnavailable, match="hand_features_board"):
            native.engine()

    def test_the_refusal_reaches_the_caller_and_does_not_fall_back(self, stand_in_engine: Any) -> None:
        """``hand_features`` raises; it never hands back the Python derivation instead."""
        stand_in_engine(_StubEngine(2))

        with pytest.raises(native.NativeFeaturesUnavailable):
            native.hand_features(("Ah", "Kd", "7c"), ("As", "Ks", "Qd", "Jc"))
        with pytest.raises(native.NativeFeaturesUnavailable):
            native.board_features(("Ah", "Kd", "7c"))

    def test_a_good_engine_is_read_once(self, stand_in_engine: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """The backend is checked when it is first needed, and kept."""
        loads: list[int] = []

        def counting_load() -> Any:
            loads.append(1)
            return _StubEngine(1)

        stand_in_engine(None)
        monkeypatch.setattr(native, "load_poker_eval", counting_load)
        native.engine.cache_clear()

        assert native.engine() is native.engine()
        assert len(loads) == 1
        native.engine.cache_clear()


# --------------------------------------------------------------------------- #
# The two index conventions the engine does not translate.
# --------------------------------------------------------------------------- #


@needs_native
class TestTheIndexConventions:
    """A rank is 0-based in the C layer and 2-to-14 here; a suit is ``cdhs`` there."""

    @pytest.mark.parametrize("suit", ["c", "d", "h", "s"])
    def test_the_engine_counts_suits_in_its_own_order(self, suit: str) -> None:
        """A monochrome board fills that suit's slot, in the project's order after the decode."""
        board_features = native.board_features(tuple(f"{rank}{suit}" for rank in ("A", "K", "Q")))

        assert board_features.suit_count[native.SUIT_ORDER.index(suit)] == 3
        assert sum(board_features.suit_count) == 3

    @pytest.mark.parametrize(
        "board",
        [
            ("Ah", "Kh", "Qh"),
            ("Ac", "Kc", "Qc"),
            ("2c", "Kh", "2h", "3d"),
            ("Ah", "Kd", "7c"),
            ("2h", "5h", "8h", "9h", "Ts"),
        ],
    )
    def test_every_nut_flush_card_agrees_with_the_project(self, board: tuple[str, ...]) -> None:
        """The decode is checked against the definition of the nut card, not against itself."""
        board_features = native.board_features(board)

        for suit in native.SUIT_ORDER:
            assert board_features.nut_flush_card(suit) == project_nut_flush_card(suit, board)

    def test_a_rank_arrives_as_a_rank_and_not_as_an_index(self) -> None:
        """``top_rank`` is the ace's fourteen, not the engine's twelve."""
        board = native.board_features(("Ah", "Kd", "7c"))

        assert (board.top_rank, board.second_rank, board.bottom_rank) == (
            card_rank("A"),
            card_rank("K"),
            card_rank("7"),
        )
        assert native.board_features(("2c", "Kh", "2h", "3d")).top_rank == card_rank("K")

    def test_an_unknown_suit_is_refused(self) -> None:
        with pytest.raises(native.HandStateError, match="Unknown suit"):
            native.board_features(("Ah", "Kd", "7c")).nut_flush_card("x")


# --------------------------------------------------------------------------- #
# The same facts between the adapter and the classifier that reads it.
# --------------------------------------------------------------------------- #


@needs_native
class TestTheStateCarriesEveryAdapterField:
    """The adapter's fields, fact by fact against the state the classifier stores.

    The classifier reads these fields, so this is now a wiring check -- that no
    field is skipped, transposed or lost between the adapter and the state --
    rather than two independent derivations agreeing. What the values themselves
    were before the switch is pinned in ``hand_state_omaha_golden``.
    """

    def test_the_made_hand_is_the_same_hand(self) -> None:
        for board, hole in _corpus():
            features = _features(board, hole)
            state = classify_omaha_high(hole, board)
            assert MADE_HANDS[features.made_name] == state.made_hand, (board, hole)
            assert features.made == state.made_hand_rank - 1, (board, hole)
            assert features.hole_count == 4

    def test_the_made_value_is_the_evaluator_s(self) -> None:
        evaluator = native.engine()
        for board, hole in _corpus():
            expected = int(evaluator.best_hand_value("hi", list(hole), list(board)))
            assert _features(board, hole).made_value == expected, (board, hole)

    def test_the_flush_draws_are_the_same_draws(self) -> None:
        for board, hole in _corpus():
            features = _features(board, hole)
            state = classify_omaha_high(hole, board)
            assert features.flush_draw_name == _best_flush_draw(state.draws), (board, hole)
            assert features.double_flush_draw == ("double_flush_draw" in state.draws), (board, hole)

    def test_the_straight_draws_are_the_same_draws(self) -> None:
        for board, hole in _corpus():
            features = _features(board, hole)
            state = classify_omaha_high(hole, board)
            assert STRAIGHT_DRAWS[features.straight_draw_name] == _project_straight_draws(state.draws), (
                board,
                hole,
            )

    def test_the_combo_and_redraw_flags_are_the_same_flags(self) -> None:
        for board, hole in _corpus():
            features = _features(board, hole)
            state = classify_omaha_high(hole, board)
            assert features.combo_draw == ("combo_draw" in state.draws), (board, hole)
            assert features.redraw == ("redraw" in state.draws), (board, hole)

    def test_the_straight_out_counts_describe_one_draw_in_two_units(self) -> None:
        """The engine counts unseen *cards*, the project counts ranks: one rule, two units."""
        for board, hole in _corpus():
            features = _features(board, hole)
            if features.straight_draw is native.StraightDraw.NONE:
                continue
            visible = Counter(card[0] for card in [*board, *hole])
            ranks = straight_outs(hole, board)
            expected = sum(4 - visible[RANKS[rank - 2]] for rank in ranks)
            assert features.straight_outs == expected, (board, hole)

    def test_the_nut_straight_the_board_allows_is_the_same_one(self) -> None:
        for board in CORPUS_BOARDS:
            ranks = tuple(sorted(nut_straight_needs([card_rank(card) for card in board])))
            assert native.board_features(board).nut_straight_ranks == ranks, board

    def test_the_shared_blockers_are_the_same_blockers(self) -> None:
        for board, hole in _corpus():
            features = _features(board, hole)
            state = classify_omaha_high(hole, board)
            for native_name, project_name in BLOCKERS_SAME.items():
                assert (native_name in features.blocker_names) == (project_name in state.blockers), (
                    board,
                    hole,
                    native_name,
                )

    def test_the_batch_path_answers_the_same_as_the_single_path(self) -> None:
        board = ("9h", "Th", "2c")
        hands = [("Jh", "8h", "Qd", "3s"), ("Ah", "Kh", "5d", "6d"), ("2h", "3s", "4d", "5c")]

        assert native.hand_features_batch(board, hands) == tuple(_features(board, hole) for hole in hands)


@needs_native
def test_the_difference_list_is_complete() -> None:
    """Every place the two disagree, named -- and nothing else.

    A difference that appears in the corpus and is not recorded below is either a
    fact this slice has to state or a bug in one of the two derivations. A
    recorded difference that stops appearing means the entry is stale.
    """
    details: set[tuple[str, str | None]] = set()
    draws: set[tuple[str, tuple[str, ...]]] = set()

    for board, hole in _corpus():
        features = _features(board, hole)
        state = classify_omaha_high(hole, board)

        detail = (features.detail_name, state.pair_detail)
        if detail not in SAME_DETAILS:
            details.add(detail)

        project = frozenset(name for name in state.draws if name in PROJECT_STRAIGHT_DRAWS)
        if STRAIGHT_DRAWS[features.straight_draw_name] != project:
            draws.add((features.straight_draw_name, tuple(sorted(project))))

    assert details == set(DETAIL_DIFFERENCES), sorted(set(DETAIL_DIFFERENCES) ^ details)
    assert draws == set(DRAW_DIFFERENCES), sorted(set(DRAW_DIFFERENCES) ^ draws)


@needs_native
def test_the_native_nuts_flag_never_claims_more_than_the_project() -> None:
    """``is_nuts`` can be too strict (the denominator) but never too generous.

    The engine's pool is the deck minus the board, which contains the project's
    pool (the deck minus the board and minus the player's own four cards). A hand
    that is the best of the wider pool is therefore the best of the narrower one,
    so the implication only ever runs one way.
    """
    claimed = 0
    for board, hole in _corpus():
        features = _features(board, hole)
        state = classify_omaha_high(hole, board)
        if features.is_nuts:
            claimed += 1
            assert state.nutness == "nuts", (board, hole)

    assert claimed > 0, "a corpus that never makes the nuts would make this implication vacuous"


@needs_native
def test_a_hand_the_project_calls_the_nuts_is_not_flagged_by_the_engine() -> None:
    """The one recorded difference that matters: the denominator.

    The project asks whether any four-card holding an opponent can hold beats
    this hand; the native flag asks whether the best two cards of the deck are
    better, the player's own cards included. Holding the card the quads need is
    exactly where the two answers part.
    """
    board, hole = ("3d", "2c", "3s"), ("Jc", "2d", "3c", "5h")

    assert classify_omaha_high(hole, board).nutness == "nuts"
    assert _features(board, hole).is_nuts is False


@needs_native
def test_the_engine_has_no_near_nut_band() -> None:
    """``near_nuts`` is fpdb's: the engine answers one flag, not five bands."""
    board, hole = ("4d", "Ts", "6h"), ("3s", "6d", "4c", "6c")

    assert classify_omaha_high(hole, board).nutness == "near_nuts"
    assert _features(board, hole).is_nuts is False
