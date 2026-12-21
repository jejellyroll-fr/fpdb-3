"""PLO5-high Research validation only (#1281, slice 1).

The expected values below are read from Omaha's exactly-two-hole/three-board
rule, not from the production classifier. Nutness expectations are pinned to a
second, direct enumeration of every five-card opponent holding. Nothing here
enables PLO5 in the classifier, store, Study Explorer or export path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from fpdb_3_legacy import analytics_lifecycle as lifecycle
from fpdb_3_legacy import hand_state as hs
from fpdb_3_legacy import hand_state_native as native
from fpdb_3_legacy import hand_state_omaha as omaha
from fpdb_3_legacy.equity import load_poker_eval
from tools import hand_state_plo5_validation as validation

BACKEND_INSTALLED = load_poker_eval() is not None
needs_native = pytest.mark.skipif(not BACKEND_INSTALLED, reason="the native equity backend is not installed")


@dataclass(frozen=True)
class Case:
    """One hand-written fixture and the fields it independently pins."""

    name: str
    board: tuple[str, ...]
    hole: tuple[str, ...]
    native_fields: tuple[tuple[str, Any], ...]
    projected_fields: tuple[tuple[str, Any], ...] = ()
    flush_draws: frozenset[str] = frozenset()


CASES = (
    Case(
        "one heart on a three-heart board is not a flush",
        ("Ah", "Kh", "Qh"),
        ("Jh", "2c", "3d", "4s", "5c"),
        (("made", native.MadeHand.HIGH_CARD), ("flush_draw", native.FlushDraw.NONE)),
        (("made_hand", "high_card"),),
    ),
    Case(
        "two hearts complete the nut flush",
        ("Ah", "Kh", "Qh"),
        ("Jh", "9h", "2c", "3d", "4s"),
        (("made", native.MadeHand.FLUSH), ("nut_flush", True)),
        (("made_hand", "flush"), ("draws", frozenset())),
    ),
    Case(
        "one hole card cannot complete a board straight",
        ("9h", "Ts", "Jd", "Qc"),
        ("8h", "2c", "3d", "4s", "5h"),
        (("made", native.MadeHand.HIGH_CARD),),
        (("made_hand", "high_card"),),
    ),
    Case(
        "two hole cards complete the same straight",
        ("9h", "Ts", "Jd", "Qc"),
        ("8h", "9c", "3d", "4s", "5h"),
        (("made", native.MadeHand.STRAIGHT),),
        (("made_hand", "straight"),),
    ),
    Case(
        "top pair",
        ("Ah", "9d", "2c"),
        ("Ad", "Ks", "3h", "4s", "5c"),
        (("made", native.MadeHand.PAIR), ("detail", native.PairDetail.TOP_PAIR)),
        (("made_hand", "one_pair"), ("pair_detail", "top_pair")),
    ),
    Case(
        "top set",
        ("Ah", "9d", "2c"),
        ("Ad", "As", "3h", "4s", "5c"),
        (("made", native.MadeHand.TRIPS), ("detail", native.PairDetail.TOP_SET)),
        (("made_hand", "three_of_a_kind"), ("pair_detail", "top_set")),
    ),
    Case(
        "top two pair",
        ("Ah", "Kd", "7c"),
        ("Ad", "Ks", "3h", "4s", "5c"),
        (("made", native.MadeHand.TWO_PAIR), ("detail", native.PairDetail.TOP_TWO_PAIR)),
        (("made_hand", "two_pair"), ("pair_detail", "top_two")),
    ),
    Case(
        "the board's own pair",
        ("Ah", "Ad", "2c"),
        ("Ks", "Qd", "3h", "4s", "5c"),
        (("made", native.MadeHand.PAIR), ("detail", native.PairDetail.BOARD_PAIR)),
        (("made_hand", "one_pair"), ("pair_detail", "board_pair")),
    ),
    Case(
        "the board's own trips",
        ("Ah", "Ad", "Ac"),
        ("Ks", "Qd", "3h", "4s", "5c"),
        (("made", native.MadeHand.TRIPS), ("detail", native.PairDetail.BOARD_TRIPS)),
        (("made_hand", "three_of_a_kind"), ("pair_detail", "board_trips")),
    ),
    Case(
        "full house",
        ("3d", "2c", "3s"),
        ("Jc", "2d", "3c", "5h", "6s"),
        (("made", native.MadeHand.FULL_HOUSE), ("is_nuts", False)),
        (("made_hand", "full_house"), ("draws", frozenset())),
        flush_draws=frozenset({"backdoor_flush_draw"}),
    ),
    Case(
        "quads",
        ("Ah", "Ad", "7c"),
        ("As", "Ac", "2h", "3s", "4h"),
        (("made", native.MadeHand.QUADS), ("is_nuts", True)),
        (("made_hand", "four_of_a_kind"), ("draws", frozenset())),
        flush_draws=frozenset({"backdoor_flush_draw"}),
    ),
    Case(
        "straight flush",
        ("9h", "Th", "Jh"),
        ("Qh", "Kh", "2c", "3d", "4s"),
        (("made", native.MadeHand.STRAIGHT_FLUSH), ("is_nuts", True)),
        (("made_hand", "straight_flush"), ("draws", frozenset())),
    ),
    Case(
        "wrap with twenty unseen outs",
        ("8c", "9d", "2h"),
        ("Jh", "Ts", "7s", "6d", "4d"),
        (
            ("made", native.MadeHand.HIGH_CARD),
            ("straight_draw", native.StraightDraw.WRAP),
            ("straight_outs", 20),
        ),
        (
            ("made_hand", "high_card"),
            ("draws", frozenset({"backdoor_flush_draw", "wrap"})),
        ),
        flush_draws=frozenset({"backdoor_flush_draw"}),
    ),
    Case(
        "gutshot and redraw",
        ("9h", "Ts", "Jd"),
        ("Qc", "Kh", "2c", "3d", "4s"),
        (
            ("made", native.MadeHand.STRAIGHT),
            ("straight_draw", native.StraightDraw.GUTSHOT),
            ("straight_outs", 4),
        ),
        (("made_hand", "straight"), ("draws", frozenset({"gutshot", "redraw"}))),
    ),
    Case(
        "flush and wrap make a combo draw",
        ("9h", "Th", "2c"),
        ("Jh", "8h", "Qd", "3s", "4c"),
        (
            ("flush_draw", native.FlushDraw.REGULAR),
            ("straight_draw", native.StraightDraw.WRAP),
            ("combo_draw", True),
        ),
        (
            ("made_hand", "high_card"),
            ("draws", frozenset({"flush_draw", "wrap", "combo_draw"})),
        ),
        flush_draws=frozenset({"flush_draw"}),
    ),
    Case(
        "flush and gutshot are not a combo draw",
        ("9h", "Th", "2c"),
        ("Jh", "7h", "3d", "4s", "5c"),
        (
            ("flush_draw", native.FlushDraw.REGULAR),
            ("straight_draw", native.StraightDraw.GUTSHOT),
            ("combo_draw", False),
        ),
        (("made_hand", "high_card"), ("draws", frozenset({"flush_draw", "gutshot"}))),
        flush_draws=frozenset({"flush_draw"}),
    ),
    Case(
        "two per-suit flush draws behind one aggregate state",
        ("9h", "4h", "Ts", "3s"),
        ("Ah", "Kh", "Qs", "Js", "2d"),
        (
            ("flush_draw", native.FlushDraw.NUT),
            ("double_flush_draw", True),
            ("straight_draw", native.StraightDraw.WRAP),
        ),
        (
            ("made_hand", "high_card"),
            (
                "draws",
                frozenset({"nut_flush_draw", "flush_draw", "double_flush_draw", "wrap", "combo_draw"}),
            ),
        ),
        flush_draws=frozenset({"nut_flush_draw", "flush_draw", "double_flush_draw"}),
    ),
    Case(
        "made straight with a flush redraw",
        ("9h", "Th", "8c", "2d"),
        ("Jh", "Qh", "3c", "4s", "5d"),
        (
            ("made", native.MadeHand.STRAIGHT),
            ("flush_draw", native.FlushDraw.REGULAR),
            ("redraw", True),
        ),
        (
            ("made_hand", "straight"),
            ("draws", frozenset({"flush_draw", "gutshot", "redraw"})),
        ),
        flush_draws=frozenset({"flush_draw"}),
    ),
    Case(
        "nothing draws on the river",
        ("2h", "5h", "8h", "9h", "Ts"),
        ("Ah", "Kd", "Qc", "Js", "2c"),
        (
            ("made", native.MadeHand.STRAIGHT),
            ("flush_draw", native.FlushDraw.NONE),
            ("straight_draw", native.StraightDraw.NONE),
        ),
        (("made_hand", "straight"), ("draws", frozenset())),
    ),
    Case(
        "nut flush blocker",
        ("Ah", "9h", "2c"),
        ("Kh", "Qd", "Jc", "3s", "4d"),
        (("blockers", native.Blocker.NUT_FLUSH),),
        (("blockers", frozenset({"nut_flush_blocker"})),),
    ),
    Case(
        "nut straight blocker and fpdb overcard blocker",
        ("9h", "Ts", "Jd"),
        ("Qc", "Kh", "2c", "3d", "4s"),
        (("blockers", native.Blocker.NUT_STRAIGHT),),
        (("blockers", frozenset({"nut_straight_blocker", "overcard_blocker"})),),
    ),
    Case(
        "paired board blocker",
        ("7h", "7d", "2c"),
        ("7c", "Kd", "3s", "4s", "5h"),
        (
            ("made", native.MadeHand.TRIPS),
            ("detail", native.PairDetail.TRIPS),
            ("blockers", native.Blocker.BOARD_PAIR),
        ),
        (
            ("made_hand", "three_of_a_kind"),
            ("pair_detail", "trips"),
            ("blockers", frozenset({"paired_board_blocker", "overcard_blocker"})),
        ),
    ),
    Case(
        "native top card is not fpdb overcard",
        ("7h", "7d", "2c"),
        ("7c", "3s", "5d", "4d", "2h"),
        (
            ("made", native.MadeHand.FULL_HOUSE),
            ("blockers", native.Blocker.TOP_CARD),
        ),
        (("made_hand", "full_house"), ("blockers", frozenset({"paired_board_blocker"}))),
        flush_draws=frozenset({"backdoor_flush_draw"}),
    ),
)

NUTNESS_CASES = (
    Case(
        "trip aces are the nuts",
        ("Ah", "Kd", "7c"),
        ("Ad", "As", "2h", "3s", "4h"),
        (("is_nuts", True),),
        (("band", "nuts"), ("beats", 1_086_008), ("holdings", 1_086_008)),
    ),
    Case(
        "blocking quads is fpdb nuts but not native is_nuts",
        ("3d", "2c", "3s"),
        ("Jc", "2d", "3c", "5h", "6s"),
        (("is_nuts", False),),
        (("band", "nuts"), ("beats", 1_063_868), ("holdings", 1_086_008)),
    ),
    Case(
        "only one straight flush beats the ace flush",
        ("2h", "5h", "8h", "9h", "Ts"),
        ("Ah", "3h", "Qc", "Js", "4d"),
        (("is_nuts", False),),
        (("band", "near_nuts"), ("beats", 840_788), ("holdings", 850_668)),
    ),
    Case(
        "second nut flush is strong",
        ("2h", "5h", "8h", "9h", "Ts"),
        ("Kh", "3h", "Qc", "Js", "4d"),
        (("is_nuts", False),),
        (("band", "strong"), ("beats", 792_619), ("holdings", 850_668)),
    ),
    Case(
        "nut straight under the flushes is medium",
        ("2h", "5h", "8h", "9h", "Ts"),
        ("Ah", "Kd", "Qc", "Js", "3d"),
        (("is_nuts", False),),
        (("band", "medium"), ("beats", 599_256), ("holdings", 850_668)),
    ),
    Case(
        "nine high with a wrap is weak",
        ("7c", "Th", "2h"),
        ("9s", "8s", "6d", "5d", "4c"),
        (("is_nuts", False),),
        (("band", "weak"), ("beats", 648), ("holdings", 1_086_008)),
    ),
)


def test_the_fixtures_are_independent_known_five_card_hands() -> None:
    for case in (*CASES, *NUTNESS_CASES):
        assert len(case.hole) == 5, case.name
        assert len(set(case.hole)) == 5, case.name
        assert not set(case.hole) & set(case.board), case.name
        assert len(set(case.board)) == len(case.board), case.name


def test_the_fixture_set_reaches_every_made_hand_and_the_special_coverage() -> None:
    assert {dict(case.native_fields)["made"] for case in CASES if "made" in dict(case.native_fields)} == set(
        native.MadeHand,
    )
    details = {dict(case.native_fields).get("detail") for case in CASES}
    assert {native.PairDetail.BOARD_PAIR, native.PairDetail.BOARD_TRIPS} <= details
    assert any(dict(case.native_fields).get("straight_draw") is native.StraightDraw.WRAP for case in CASES)
    blockers = set().union(
        *(set(dict(case.native_fields).get("blockers", native.Blocker(0))) for case in CASES),
    )
    assert {
        native.Blocker.NUT_FLUSH,
        native.Blocker.NUT_STRAIGHT,
        native.Blocker.BOARD_PAIR,
        native.Blocker.TOP_CARD,
    } <= blockers


def test_the_evidence_versions_are_explicit() -> None:
    assert validation.declared_engine_tag() == (1, 3, 6)
    assert native.HAND_FEATURES_VERSION == 1
    assert lifecycle.EXTRACTOR_VERSIONS["hand_strength"] == 4
    assert omaha.STORED_PAIR_DETAILS == hs.PAIR_DETAILS
    assert set(omaha.NATIVE_DETAIL_TO_STORED) == set(native.PairDetail)
    assert set(hs.DRAW_BITS) == set(hs.DRAW_CATEGORIES)
    assert set(hs.BLOCKER_BITS) == set(hs.BLOCKER_CATEGORIES)


@needs_native
def test_the_installed_engine_answers_the_pinned_feature_version() -> None:
    assert native.engine().hand_features_version() == native.HAND_FEATURES_VERSION
    assert native.available() is True


def test_plo5_and_plo6_remain_unclaimed() -> None:
    assert native.CLAIMED_HOLE_COUNTS == frozenset({4})
    assert native.ENGINE_HOLE_COUNTS == frozenset({4, 5, 6})
    assert hs.CLASSIFIED_GAMES == frozenset({"holdem", "omahahi"})
    assert "5_omahahi" not in hs.HOLE_CARDS_BY_GAME
    assert "6_omahahi" not in hs.HOLE_CARDS_BY_GAME
    for game in ("5_omahahi", "6_omahahi"):
        assert hs.unsupported_reason(game) is not None
        with pytest.raises(hs.UnsupportedGame):
            hs.classify(("Ah", "Kd", "Qc", "Js", "2c"), ("2h", "5h", "8h"), game=game)


@needs_native
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_native_features_match_the_independent_reading(case: Case) -> None:
    features = native.hand_features(case.board, case.hole)

    assert features.hole_count == 5
    assert native.hand_features_batch(case.board, [case.hole]) == (features,)
    for field, value in case.native_fields:
        actual = getattr(features, field)
        if field == "blockers":
            assert actual & value == value, f"{case.name}: {field}"
        else:
            assert actual == value, f"{case.name}: {field}"


@needs_native
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_the_projected_vocabulary_matches_the_independent_reading(case: Case) -> None:
    projected = validation.projected_features(case.hole, case.board)

    for field, value in case.projected_fields:
        assert getattr(projected, field) == value, f"{case.name}: {field}"

    # Keep the existing per-suit production helper checked against a second
    # implementation, and pin each result from the Omaha draw rules.
    street = hs.street_of(case.board)
    actual_flush_draws = omaha._suit_draws(case.hole, case.board, street)
    expected_flush_draws = validation._reference_flush_draws(case.hole, case.board, street)
    assert expected_flush_draws == case.flush_draws, f"{case.name}: expected flush draws"
    assert actual_flush_draws == case.flush_draws, f"{case.name}: per-suit flush draws"


@needs_native
def test_the_production_flush_mapping_still_refuses_plo5() -> None:
    features = native.hand_features(("Ah", "9d", "2c"), ("Ad", "Ks", "3h", "4s", "5c"))

    with pytest.raises(omaha.UnsupportedFlushDraw, match="four-card Omaha only, not 5"):
        omaha.native_flush_draws(features)


@needs_native
@pytest.mark.parametrize("case", NUTNESS_CASES, ids=lambda case: case.name)
def test_nutness_matches_direct_enumeration_of_every_opponent_holding(case: Case) -> None:
    features = native.hand_features(case.board, case.hole)
    expected_fields = dict(case.projected_fields)

    brute = validation.brute_force_nutness(case.hole, case.board)
    projected = validation.projected_nutness(features.made_value, case.hole, case.board)

    assert brute == projected
    assert brute == (
        expected_fields["band"],
        expected_fields["beats"],
        expected_fields["holdings"],
    )
    assert features.is_nuts is dict(case.native_fields)["is_nuts"]


def test_the_eligible_denominators_are_exact_by_street() -> None:
    assert validation.eligible_holdings(3) == 1_086_008  # C(44, 5)
    assert validation.eligible_holdings(4) == 962_598  # C(43, 5)
    assert validation.eligible_holdings(5) == 850_668  # C(42, 5)


@needs_native
@pytest.mark.parametrize(
    ("board", "hole", "error"),
    [
        (("Ah", "Kd", "7c"), ("As", "As", "Qd", "Jc", "2h"), native.HandStateError),
        (("Ah", "Kd", "7c"), ("Ah", "Ks", "Qd", "Jc", "2h"), native.HandStateError),
        (("Ah", "Kd", "7c"), ("As", "__", "Qd", "Jc", "2h"), native.UnknownHoleCards),
        (("Ah", "Ah", "7c"), ("As", "Ks", "Qd", "Jc", "2h"), native.HandStateError),
    ],
)
def test_duplicate_and_unknown_cards_are_refused(
    board: tuple[str, ...],
    hole: tuple[str, ...],
    error: type[Exception],
) -> None:
    with pytest.raises(error):
        native.hand_features(board, hole)
    with pytest.raises(error):
        validation.projected_features(hole, board)


def test_the_projection_refuses_a_partial_five_card_hand() -> None:
    with pytest.raises(native.UnknownHoleCards, match="exactly five"):
        validation.projected_features(("As", "Ks", "Qd", "Jc"), ("Ah", "Kd", "7c"))


@needs_native
def test_the_small_benchmark_reports_projection_memory_and_zero_writes(capsys: pytest.CaptureFixture[str]) -> None:
    corpus = validation.benchmark_corpus(boards=2, hands_per_board=2)

    report = validation.benchmark(corpus, repeats=2)

    assert report["variant"] == "5_omahahi"
    assert report["projection"] is True
    assert report["database_writes"] == 0
    assert report["claimed_hole_counts"] == [4]
    assert report["attempted"] == 4
    assert report["completed"] + report["unsupported"] == report["attempted"]
    assert len(report["repeats"]) == 2
    assert report["repeats"][0]["cache"] == "cold"
    assert report["repeats"][1]["cache"] == "warm"
    for repeat in report["repeats"]:
        assert repeat["seconds"] > 0
        assert repeat["tracemalloc_peak_bytes"] > 0
    assert validation.main(["--boards", "1", "--hands-per-board", "1", "--repeats", "1"]) == 0
    assert '"database_writes": 0' in capsys.readouterr().out
