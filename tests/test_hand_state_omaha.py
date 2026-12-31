"""Four-card Omaha high postflop hand state (#1059).

Three layers, each against facts that can be checked by hand:

* the rules -- exactly two hole and three board cards, nut and non-nut hands,
  draws and blockers -- on hand-written fixtures, with the nutness counts checked
  against a brute-force enumeration of every four-card holding;
* the refusals -- five- and six-card Omaha, Hi/Lo, other games, partial and
  unknown cards -- each with its reason;
* the pipeline -- a synthetic PLO showdown and the PLO study
  corpus with its five-card twin, so stored rows, unshown cards, PLO4/PLO5
  separation, the rebuild and the composition guard are read off a database.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy import hand_state as hs
from fpdb_3_legacy import hand_state_omaha as omaha
from fpdb_3_legacy.analytics_query import Query
from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder, StoredSituation
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.equity import load_poker_eval
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.hand_state_composition import MixedVariants, classified_games, compose, compose_hands
from fpdb_3_legacy.hand_state_store import enumerate_hand_states
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as holdem_golden
from tests.helpers import plo_golden as plo

SHOWDOWN_HAND = 1337

# Hand-written input with a full four-card reveal and a two-card muck.
# Its source is known because the test constructs it here.
SHOWDOWN_TEXT = """PokerStars Hand #1337: Omaha Pot Limit ($0.50/$1.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic showdown' 3-max Seat #1 is the button
Seat 1: plr1 ($100.00 in chips)
Seat 2: plr3 ($100.00 in chips)
Seat 3: plr5 ($3.00 in chips)
plr3: posts small blind $0.50
plr5: posts big blind $1.00
*** HOLE CARDS ***
plr1: folds
plr3: calls $0.50
*** FLOP *** [Kc 2s Jc]
plr3: bets $1.00
plr5: raises $1.00 to $2.00 and is all-in
plr3: calls $1.00
*** TURN *** [Kc 2s Jc] [Qd]
*** RIVER *** [Kc 2s Jc Qd] [6h]
*** SHOW DOWN ***
plr3: shows [Kd Qc Jh 9h] (two pair, Kings and Queens)
plr5: shows [Ah As]
plr3 collected $6.00 from pot
*** SUMMARY ***
Total pot $6.00 | Rake $0.00
Board [Kc 2s Jc Qd 6h]
Seat 1: plr1 (button) folded before Flop
Seat 2: plr3 (small blind) showed [Kd Qc Jh 9h] and won ($6.00) with two pair, Kings and Queens
Seat 3: plr5 (big blind) mucked [Ah As]
"""

# Opponent four-card holdings once the board and the player's own four are out.
FLOP_HOLDINGS = 148_995  # C(45, 4)
TURN_HOLDINGS = 135_751  # C(44, 4)
RIVER_HOLDINGS = 123_410  # C(43, 4)

FOUR_FLUSH_RIVER = ("2h", "5h", "8h", "9h", "Ts")

_IMPORTERS: list[Importer] = []


def _classify(hole: tuple[str, ...], board: tuple[str, ...]) -> hs.HandState:
    return hs.classify(hole, board, game="omahahi")


def _brute_force(hole: tuple[str, ...], board: tuple[str, ...]) -> tuple[str, int, int]:
    """(band, beats, holdings) by evaluating every four-card holding outright."""
    evaluator = load_poker_eval()
    deck = [evaluator.card2string(card) for card in evaluator.deck()]
    value = evaluator.best_hand_value("hi", list(hole), list(board))
    available = [card for card in deck if card not in hole and card not in board]
    values = Counter(evaluator.best_hand_value("hi", list(four), list(board)) for four in combinations(available, 4))
    total = sum(values.values())
    beats = sum(count for other, count in values.items() if other < value)
    better = {other for other in values if other > value}
    if not better:
        return "nuts", beats, total
    if better == {max(values)}:
        return "near_nuts", beats, total
    if beats / total >= hs.STRONG_PERCENTILE:
        return "strong", beats, total
    if beats / total >= hs.MEDIUM_PERCENTILE:
        return "medium", beats, total
    return "weak", beats, total


# --------------------------------------------------------------------------- #
# What the evaluator does, so the classifier's reliance on it is checked.
# --------------------------------------------------------------------------- #


class TestEvaluatorContract:
    """The facts about pypoker-eval this module is built on (see docs/hand-state.md)."""

    def test_hole_and_board_passed_apart_play_two_plus_three(self) -> None:
        evaluator = load_poker_eval()
        hole = ["Ah", "Kd", "Qc", "Js"]
        apart = evaluator.best_hand("hi", hole, list(FOUR_FLUSH_RIVER))
        together = evaluator.best_hand("hi", [*hole, *FOUR_FLUSH_RIVER])
        assert apart[0] == "Straight"
        assert together[0] == "Flush"  # Hold'em semantics: any five of nine

    @pytest.mark.parametrize(
        ("hole", "board"),
        [
            (["Ah", "Kd"], list(FOUR_FLUSH_RIVER)),  # two hole cards
            (["Ah", "Kd", "Qc", "Js", "3c", "4c", "6c"], list(FOUR_FLUSH_RIVER)),  # seven
            (["Ah", "Kd", "Qc", "2h"], list(FOUR_FLUSH_RIVER)),  # a hole card on the board
            (["Ah", "Kd", "Qc", "Js"], ["2h", "5h"]),  # two board cards
        ],
    )
    def test_the_binding_refuses_bad_input_so_the_classifier_never_sends_it(self, hole, board) -> None:
        """``eval_hand`` reports its own errors since poker-eval 1.3.6 (#618, #619).

        Up to 1.3.3 it returned an empty hand whatever it was given, so this test
        asserted the silence. The binding now raises, which is the answer the
        classifier already gave first -- the refusal tests below check that it
        still does, since it is the caller that must not reach this.
        """
        evaluator = load_poker_eval()
        with pytest.raises(ValueError, match="eval_hand"):
            evaluator.best_hand_value("hi", hole, board)


# --------------------------------------------------------------------------- #
# The made hand and its detail.
# --------------------------------------------------------------------------- #


class TestMadeHand:
    def test_one_suited_hole_card_on_a_four_flush_board_is_not_a_flush(self) -> None:
        state = _classify(("Ah", "Kd", "Qc", "Js"), FOUR_FLUSH_RIVER)
        assert state.made_hand == "straight"
        assert state.made_hand_label == "a straight, Queen high"
        assert state.game == "omahahi"

    def test_two_suited_hole_cards_make_the_flush(self) -> None:
        state = _classify(("Ah", "3h", "Qc", "Js"), FOUR_FLUSH_RIVER)
        assert state.made_hand == "flush"
        assert state.made_hand_label == "a flush, Ace high"

    def test_a_board_straight_needs_two_hole_cards(self) -> None:
        state = _classify(("Ac", "Kd", "2c", "2s"), ("5h", "6d", "7c", "8s", "9h"))
        assert state.made_hand == "one_pair"
        assert state.pair_detail == "underpair"

    def test_the_best_hand_plays_exactly_two_hole_cards(self) -> None:
        state = _classify(("Kd", "Qc", "Jh", "9h"), ("Kc", "2s", "Jc"))
        assert len(set(state.made_cards) & set(state.hole_cards)) == 2
        assert len(set(state.made_cards) & set(state.board)) == 3

    @pytest.mark.parametrize(
        ("hole", "board", "made", "detail"),
        [
            (("Kc", "Kd", "7s", "2h"), ("Ks", "9d", "4c"), "three_of_a_kind", "top_set"),
            (("Kc", "Qd", "7s", "2h"), ("Ks", "Kd", "4c"), "three_of_a_kind", "trips"),
            (("Ac", "Qd", "7s", "2h"), ("Ks", "Kd", "Kc"), "three_of_a_kind", "board_trips"),  # the board's trips
            (("Ac", "Ad", "7s", "2h"), ("Ks", "9d", "4c"), "one_pair", "overpair"),
            (("Kc", "Qd", "7s", "2h"), ("Ks", "9d", "4c"), "one_pair", "top_pair"),
            (("Ac", "Kc", "8d", "7d"), ("Ah", "Kh", "2s"), "two_pair", "top_two"),
            (("Kd", "Qc", "Jh", "9h"), ("Kc", "2s", "Jc"), "two_pair", "top_two"),
        ],
    )
    def test_pair_detail_reads_the_two_hole_cards_that_play(self, hole, board, made, detail) -> None:
        state = _classify(hole, board)
        assert state.made_hand == made
        assert state.pair_detail == detail


# --------------------------------------------------------------------------- #
# Nutness, against a brute-force count of every four-card holding.
# --------------------------------------------------------------------------- #


class TestNutness:
    @pytest.mark.parametrize(
        ("hole", "board", "band"),
        [
            (("Kc", "Kd", "7s", "2h"), ("Ks", "9d", "4c"), "nuts"),  # top set, no straight or flush possible
            (("Ah", "3h", "Qc", "Js"), FOUR_FLUSH_RIVER, "near_nuts"),  # only 6h7h's straight flush beats it
            (("Kh", "3h", "Qc", "Js"), FOUR_FLUSH_RIVER, "strong"),  # second-nut flush: the ace flushes beat it too
            (("Ah", "Kd", "Qc", "Js"), FOUR_FLUSH_RIVER, "medium"),  # the nut straight under any flush
            (("9s", "8s", "6d", "5d"), ("7c", "Th", "2h"), "weak"),  # nine high with a wrap
        ],
    )
    def test_bands_and_counts_match_every_holding_evaluated(self, hole, board, band) -> None:
        state = _classify(hole, board)
        assert state.nutness == band
        assert (state.nutness, state.beats, state.holdings) == _brute_force(hole, board)

    @pytest.mark.parametrize(
        ("board", "holdings"),
        [
            (("Ks", "9d", "4c"), FLOP_HOLDINGS),
            (("Ks", "9d", "4c", "2d"), TURN_HOLDINGS),
            (("Ks", "9d", "4c", "2d", "3s"), RIVER_HOLDINGS),
        ],
    )
    def test_the_denominator_is_every_four_card_holding_left(self, board, holdings) -> None:
        assert _classify(("Ac", "Ad", "7s", "6h"), board).holdings == holdings

    def test_the_players_own_cards_are_not_an_opponents_holding(self) -> None:
        # Quad kings: the only card that could share them is the player's own.
        state = _classify(("Kc", "Kd", "7s", "2h"), ("Ks", "Kh", "4c"))
        assert state.made_hand == "four_of_a_kind"
        assert state.nutness == "nuts"
        assert state.beats == state.holdings


# --------------------------------------------------------------------------- #
# Draws: counted under the same two-plus-three rule.
# --------------------------------------------------------------------------- #


class TestDraws:
    @pytest.mark.parametrize("board", [("2h", "5h", "8c"), ("2h", "5h", "8h")])
    def test_one_suited_hole_card_is_no_flush_draw(self, board) -> None:
        state = _classify(("Ah", "Kd", "Qc", "Js"), board)
        assert not state.draws & {"flush_draw", "nut_flush_draw", "backdoor_flush_draw"}

    def test_holdem_reads_the_same_cards_as_a_nut_flush_draw(self) -> None:
        # Four visible hearts with the ace: a Hold'em draw, and nothing in Omaha.
        assert "nut_flush_draw" in hs.classify(("Ah", "Kd"), ("2h", "5h", "8h")).draws

    def test_two_hole_and_two_board_cards_of_a_suit_are_a_flush_draw(self) -> None:
        assert "nut_flush_draw" in _classify(("Ah", "3h", "Qc", "Js"), ("2h", "5h", "8c")).draws
        draws = _classify(("Kh", "3h", "Qc", "Js"), ("2h", "5h", "8c")).draws
        assert "flush_draw" in draws
        assert "nut_flush_draw" not in draws

    def test_two_suits_at_once_are_a_double_flush_draw(self) -> None:
        draws = _classify(("Ah", "3h", "Kc", "4c"), ("2h", "5h", "8c", "9c")).draws
        assert {"nut_flush_draw", "flush_draw", "double_flush_draw"} <= draws

    def test_a_backdoor_flush_needs_two_suited_hole_cards_and_one_on_the_flop(self) -> None:
        assert "backdoor_flush_draw" in _classify(("Ah", "3h", "Qc", "Js"), ("2h", "8c", "9d")).draws
        assert "backdoor_flush_draw" not in _classify(("Ah", "3d", "Qc", "Js"), ("2h", "8h", "9d")).draws

    @pytest.mark.parametrize(
        ("hole", "board", "outs", "draw"),
        [
            (("9s", "8s", "6d", "5d"), ("7c", "Th", "2h"), (6, 8, 9, 11), "wrap"),
            (("9c", "8d", "2s", "2h"), ("7h", "6c", "Kd"), (5, 10), "open_ended_straight_draw"),
            (("Kd", "Qc", "Jh", "9h"), ("Kc", "2s", "Jc"), (10,), "gutshot"),
        ],
    )
    def test_straight_draws_count_the_ranks_that_complete_with_two_hole_cards(self, hole, board, outs, draw) -> None:
        assert omaha.straight_outs(hole, board) == outs
        state = _classify(hole, board)
        assert draw in state.draws
        assert not state.draws & ({"wrap", "open_ended_straight_draw", "gutshot"} - {draw})

    def test_a_rank_whose_four_cards_are_visible_is_not_an_out(self) -> None:
        # Every six is in the hand or on the board: the 6-T straight is dead.
        outs = omaha.straight_outs(("9s", "8s", "6d", "6c"), ("7c", "Th", "6h", "6s"))
        assert 6 not in outs

    def test_a_made_straight_drawing_higher_or_to_a_flush_is_a_redraw(self) -> None:
        # T-high straight; a jack makes the J-high one, hearts the flush.
        state = _classify(("9h", "8h", "Kc", "2d"), ("7h", "6h", "Tc"))
        assert state.made_hand == "straight"
        assert omaha.straight_outs(state.hole_cards, state.board) == (11,)
        # The draw to the higher straight keeps its name, as the native feature does.
        assert {"redraw", "flush_draw", "gutshot"} <= state.draws
        assert "combo_draw" not in state.draws  # a gutshot is not enough for a combo

    def test_nothing_draws_once_the_hand_is_past_a_straight(self) -> None:
        # A made flush with another suit's draw on the turn is still not drawing.
        state = _classify(("Ah", "3h", "Kc", "4c"), ("2h", "5h", "8h", "9c"))
        assert state.made_hand == "flush"
        assert state.draws == frozenset()

    def test_a_flush_draw_and_an_open_ended_or_better_draw_are_a_combo(self) -> None:
        assert {"nut_flush_draw", "wrap", "combo_draw"} <= _classify(("Ah", "Kh", "Td", "9c"), ("Qh", "Jh", "2c")).draws
        gutshot = _classify(("Ah", "Kh", "5d", "3c"), ("Qh", "Jh", "2c")).draws
        assert {"nut_flush_draw", "gutshot"} <= gutshot
        assert "combo_draw" not in gutshot

    def test_with_the_ace_on_the_board_the_king_is_the_nut_flush_draw(self) -> None:
        state = _classify(("Kh", "5h", "Qc", "Js"), ("Ah", "7h", "2c"))
        assert "nut_flush_draw" in state.draws
        assert "nut_flush_blocker" in state.blockers
        assert omaha.nut_flush_card("h", ("Ah", "7h", "2c")) == "Kh"

    def test_nothing_draws_on_the_river(self) -> None:
        assert _classify(("9s", "8s", "6d", "5d"), ("7c", "Th", "2h", "Kd", "3c")).draws == frozenset()


# --------------------------------------------------------------------------- #
# Blockers: structural flags about the cards held.
# --------------------------------------------------------------------------- #


class TestBlockers:
    def test_the_ace_of_a_suit_with_two_on_the_flop_blocks_the_nut_flush(self) -> None:
        assert "nut_flush_blocker" in _classify(("Ah", "Kd", "Qc", "Js"), ("2h", "5h", "8c")).blockers

    def test_one_card_of_the_suit_on_the_flop_is_still_live_runner_runner(self) -> None:
        assert "nut_flush_blocker" in _classify(("Ah", "Kd", "Qc", "Js"), ("2h", "8c", "9d")).blockers
        turn = _classify(("Ah", "Kd", "Qc", "Js"), ("2h", "8c", "9d", "3s"))
        assert "nut_flush_blocker" not in turn.blockers

    def test_on_the_river_the_board_needs_three_of_the_suit(self) -> None:
        state = _classify(("Ah", "Kd", "Qc", "Js"), ("2h", "5h", "8c", "9d", "Ts"))
        assert "nut_flush_blocker" not in state.blockers

    def test_a_rank_the_nut_straight_needs_from_the_hole_is_blocked(self) -> None:
        board = ("Jh", "Tc", "8d")
        assert omaha.nut_straight_needs([11, 10, 8]) == frozenset({9, 12})
        assert "nut_straight_blocker" in _classify(("Qc", "2h", "3d", "4s"), board).blockers
        assert "nut_straight_blocker" not in _classify(("Kc", "2h", "3d", "4s"), board).blockers

    def test_a_board_with_no_three_ranks_in_a_window_has_no_straight_to_block(self) -> None:
        assert omaha.nut_straight_needs([13, 2, 11]) == frozenset()

    def test_a_card_of_the_paired_rank_blocks_boats_and_quads(self) -> None:
        assert "paired_board_blocker" in _classify(("Kc", "Qd", "7s", "2h"), ("Ks", "Kd", "4c")).blockers

    def test_the_appended_names_are_new_bits_and_the_old_ones_keep_theirs(self) -> None:
        assert hs.DRAW_BITS["combo_draw"] == 1 << 7
        assert hs.DRAW_BITS["wrap"] == 1 << 8
        assert hs.BLOCKER_BITS["overcard_blocker"] == 1 << 3
        assert hs.BLOCKER_BITS["nut_straight_blocker"] == 1 << 4


# --------------------------------------------------------------------------- #
# Refusals: never approximated.
# --------------------------------------------------------------------------- #


class TestRefusals:
    @pytest.mark.parametrize(
        ("game", "reason"),
        [
            ("5_omahahi", "five-card Omaha"),
            ("6_omahahi", "six-card Omaha"),
            ("omahahilo", "low"),
            ("5_omaha8", "Hi/Lo"),
            ("fusion", "Fusion"),
            ("cour_hi", "Courchevel"),
            ("razz", "not a classified game"),
        ],
    )
    def test_an_unclassified_game_is_refused_with_its_reason(self, game: str, reason: str) -> None:
        with pytest.raises(hs.UnsupportedGame, match=reason):
            hs.classify(("Ah", "Kd", "Qc", "Js", "2c"), ("2h", "5h", "8h"), game=game)
        assert reason in (hs.unsupported_reason(game) or "")
        # A refused game is an error even through the lenient entry point.
        with pytest.raises(hs.UnsupportedGame):
            hs.classify_known_cards(("Ah", "Kd", "Qc", "Js", "2c"), ("2h", "5h", "8h"), game=game)

    @pytest.mark.parametrize("hole", [("Ah", "Kd"), ("Ah", "Kd", "Qc"), ("Ah", "Kd", "Qc", "Js", "2c")])
    def test_a_hand_that_is_not_four_cards_is_unknown(self, hole) -> None:
        with pytest.raises(hs.UnknownHoleCards, match="exactly 4"):
            _classify(hole, FOUR_FLUSH_RIVER)
        assert hs.classify_known_cards(hole, FOUR_FLUSH_RIVER, game="omahahi") is None

    @pytest.mark.parametrize("hole", [("Ah", "0x", "Qc", "Js"), ("Ah", "__", "Qc", "Js"), ("Ah", None, "Qc", "Js")])
    def test_an_unknown_card_among_the_four_is_an_unknown_hand(self, hole) -> None:
        assert hs.classify_known_cards(hole, FOUR_FLUSH_RIVER, game="omahahi") is None

    @pytest.mark.parametrize(
        ("hole", "board"),
        [
            (("Ah", "Kd", "Qc", "2h"), FOUR_FLUSH_RIVER),  # a hole card on the board
            (("Ah", "Ah", "Qc", "Js"), FOUR_FLUSH_RIVER),  # one card twice
        ],
    )
    def test_duplicate_cards_are_refused_before_the_evaluator(self, hole, board) -> None:
        with pytest.raises(hs.HandStateError, match="Duplicate"):
            _classify(hole, board)

    def test_a_board_of_the_wrong_size_is_not_postflop(self) -> None:
        with pytest.raises(hs.NotPostflop):
            _classify(("Ah", "Kd", "Qc", "Js"), ("2h", "5h"))

    def test_an_empty_answer_from_the_evaluator_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Empty:
            def best_hand_value(self, *_args):
                return 0

            def best_hand(self, *_args):
                return ["Nothing"]

        monkeypatch.setattr(omaha, "_evaluator", Empty)
        with pytest.raises(hs.HandStateError, match="no Omaha high hand"):
            _classify(("Ah", "Kd", "Qc", "Js"), FOUR_FLUSH_RIVER)

    def test_a_missing_evaluator_refuses(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(hs, "load_poker_eval", lambda: None)
        with pytest.raises(hs.EvaluatorUnavailable):
            _classify(("Ah", "Kd", "Qc", "Js"), FOUR_FLUSH_RIVER)


# --------------------------------------------------------------------------- #
# The store: all four cards, or no row.
# --------------------------------------------------------------------------- #


def _situation(game: str) -> StoredSituation:
    return StoredSituation(
        hand_id=1, action_no=3, street=1, street_name="FLOP", player="p", board=("Kc", "2s", "Jc"), game=game
    )


def _encoded(*cards: str) -> dict[str, int]:
    return {f"card{index}": Card.encodeCard(card) for index, card in enumerate(cards, start=1)}


class TestStore:
    def test_four_known_cards_are_classified_as_omaha(self) -> None:
        (decision,) = enumerate_hand_states([_situation("omahahi")], {"p": _encoded("Kd", "Qc", "Jh", "9h")})
        assert decision.state.game == "omahahi"
        assert decision.state.hole_cards == ("Kd", "Qc", "Jh", "9h")
        assert decision.state.holdings == FLOP_HOLDINGS

    def test_two_shown_cards_of_four_are_not_a_hand(self) -> None:
        assert not enumerate_hand_states([_situation("omahahi")], {"p": _encoded("Kd", "Qc")})
        assert not enumerate_hand_states([_situation("omahahi")], {"p": _encoded("Kd", "Qc", "0x", "9h")})

    def test_a_fifth_known_card_is_not_a_four_card_hand(self) -> None:
        cards = _encoded("Kd", "Qc", "Jh", "9h", "3d")
        assert not enumerate_hand_states([_situation("omahahi")], {"p": cards})

    def test_five_card_omaha_gets_no_row(self) -> None:
        cards = _encoded("Kd", "Qc", "Jh", "9h", "3d")
        assert not enumerate_hand_states([_situation("5_omahahi")], {"p": cards})

    def test_holdem_rows_are_read_from_two_cards_as_before(self) -> None:
        (decision,) = enumerate_hand_states([_situation("holdem")], {"p": _encoded("Kd", "Qc")})
        assert decision.state.game == "holdem"
        assert decision.state.holdings == 1081


# --------------------------------------------------------------------------- #
# The pipeline: imported hands, rebuild, composition.
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def omaha_db(tmp_path_factory) -> Database:
    """Import the hand-written PLO4/PLO5, Hold'em and showdown inputs once."""
    directory = tmp_path_factory.mktemp("omaha-hand-state")
    config = plo.build_config(directory)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    showdown = directory / "showdown.txt"
    showdown.write_text(SHOWDOWN_TEXT, encoding="utf-8")
    files = [
        *plo.plo_files(),
        *plo.five_card_files(directory / "five-card"),
        holdem_golden.GOLDEN_DIR / "08_delayed_cbet.txt",
        showdown,
    ]
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    for path in files:
        importer.addImportFile(str(path), "PokerStars", source_declaration=declaration)
    importer.runImport()
    _IMPORTERS.append(importer)
    return db


_STATE_ROWS = (
    "SELECT G.category, H.siteHandNo, P.name, HS.actionNo, HS.streetName, HS.madeHand, HS.pairDetail,"
    " HS.drawsMask, HS.nutness, HS.nutnessBeats, HS.nutnessHoldings, HS.blockersMask, HS.stateVersion"
    " FROM HandStates HS"
    " JOIN Hands H ON H.id = HS.handId"
    " JOIN Gametypes G ON G.id = H.gametypeId"
    " JOIN Players P ON P.id = HS.playerId"
    " ORDER BY H.siteHandNo, HS.actionNo"
)


def _rows(db: Database) -> list[tuple]:
    cursor = db.get_cursor()
    cursor.execute(_STATE_ROWS)
    return [tuple(row) for row in cursor.fetchall()]


class TestImportedHands:
    def test_only_the_player_who_showed_all_four_cards_is_classified(self, omaha_db: Database) -> None:
        """plr3 shows Kd Qc Jh 9h; plr5 shows two cards of four (Ah As) and gets no row.

        Two shown cards of an Omaha hand are not a hand: reading them as one --
        an overpair of aces -- is exactly the misclassification #1059 forbids.
        """
        rows = [row for row in _rows(omaha_db) if int(row[1]) == SHOWDOWN_HAND]
        assert [(row[2], row[4]) for row in rows] == [("plr3", "flop"), ("plr3", "flop")]
        plr3 = rows[0]
        assert plr3[0] == "omahahi"
        assert plr3[5:7] == ("two_pair", "top_two")
        assert hs.mask_names(plr3[7], hs.DRAW_BITS) == ("gutshot",)
        assert plr3[10] == FLOP_HOLDINGS

    def test_a_stored_row_is_the_classifier_on_the_stored_cards(self, omaha_db: Database) -> None:
        state = _classify(("Kd", "Qc", "Jh", "9h"), ("Kc", "2s", "Jc"))
        plr3 = next(row for row in _rows(omaha_db) if int(row[1]) == SHOWDOWN_HAND and row[2] == "plr3")
        assert plr3[5:12] == (
            state.made_hand,
            state.pair_detail,
            hs.draws_mask(state.draws),
            state.nutness,
            state.beats,
            state.holdings,
            hs.blockers_mask(state.blockers),
        )

    def test_four_card_rows_exist_and_five_card_rows_do_not(self, omaha_db: Database) -> None:
        games = Counter(row[0] for row in _rows(omaha_db))
        assert games["omahahi"] > 0
        assert games["5_omahahi"] == 0
        assert set(games) <= hs.CLASSIFIED_GAMES

    def test_every_row_carries_the_current_extractor_version(self, omaha_db: Database) -> None:
        from fpdb_3_legacy.analytics_lifecycle import EXTRACTOR_VERSIONS

        assert {row[12] for row in _rows(omaha_db)} == {EXTRACTOR_VERSIONS["hand_strength"]}

    def test_no_omaha_row_belongs_to_a_player_whose_cards_were_not_all_shown(self, omaha_db: Database) -> None:
        cursor = omaha_db.get_cursor()
        cursor.execute(
            "SELECT HP.card1, HP.card2, HP.card3, HP.card4, HP.card5 FROM HandStates HS"
            " JOIN Hands H ON H.id = HS.handId JOIN Gametypes G ON G.id = H.gametypeId"
            " JOIN HandsPlayers HP ON HP.handId = HS.handId AND HP.playerId = HS.playerId"
            " WHERE G.category = 'omahahi'",
        )
        for row in cursor.fetchall():
            assert all(card for card in row[:4])
            assert not row[4]

    def test_the_rebuild_derives_the_same_rows(self, omaha_db: Database) -> None:
        before = _rows(omaha_db)
        AnalyticsRebuilder(omaha_db, None).run(["hand_strength"])
        assert _rows(omaha_db) == before
        AnalyticsRebuilder(omaha_db, None).run(["hand_strength"])
        assert _rows(omaha_db) == before


class TestComposition:
    def test_a_population_of_two_games_is_refused_rather_than_added_up(self, omaha_db: Database) -> None:
        assert classified_games(omaha_db) == ("holdem", "omahahi")
        with pytest.raises(MixedVariants, match="holdem, omahahi"):
            compose(omaha_db, Query(metric="opportunities"), "made_hand")
        with pytest.raises(MixedVariants):
            compose_hands(omaha_db, "made_hand", "two_pair")

    def test_one_game_composes_over_its_own_hands(self, omaha_db: Database) -> None:
        query = Query(metric="opportunities", filters={"game": ["omahahi"]})
        report = compose(omaha_db, query, "made_hand")
        stored = sum(1 for row in _rows(omaha_db) if row[0] == "omahahi")
        assert report.classified == stored
        assert sum(row.decisions for row in report.rows) == stored
        assert report.unclassified == report.total - stored
        nutness = compose(omaha_db, query, "nutness")
        assert sum(row.decisions for row in nutness.rows) == stored

    def test_five_card_omaha_composes_to_nothing_classified(self, omaha_db: Database) -> None:
        report = compose(omaha_db, Query(metric="opportunities", filters={"game": ["5_omahahi"]}), "made_hand")
        assert report.total > 0
        assert report.classified == 0

    def test_the_research_view_and_the_study_panel_show_the_refusal_as_unavailable(self, omaha_db: Database) -> None:
        from dataclasses import replace

        from fpdb_3_legacy import research_views as rv
        from fpdb_3_legacy.research_studies import StudyUnavailable, builtin_studies, execute_panel

        spec = rv.view("hand_strength")
        with pytest.raises(rv.Unavailable, match="filter on one game"):
            rv.hand_composition(omaha_db, spec, extra_filters={}, replace_filters=True)
        report = rv.hand_composition(omaha_db, spec, extra_filters={"game": ["omahahi"]}, replace_filters=True)
        assert report.classified == sum(1 for row in _rows(omaha_db) if row[0] == "omahahi")

        panel = next(
            compiled
            for study in builtin_studies().studies
            if study.game == "holdem"
            for compiled in study.panels_compiled()
            if compiled.adapter == "composition"
        )
        with pytest.raises(StudyUnavailable, match="filter on one game"):
            execute_panel(omaha_db, replace(panel, query=Query(metric="opportunities")), min_sample=0)
        pinned = replace(panel, query=Query(metric="opportunities", filters={"game": ["omahahi"]}))
        assert execute_panel(omaha_db, pinned, min_sample=0).classified > 0
