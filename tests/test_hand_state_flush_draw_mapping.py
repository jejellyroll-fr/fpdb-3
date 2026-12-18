"""The aggregate native flush draw mapped onto fpdb's stored bits (#1159).

The expected bits in these fixtures are written from the Omaha rule, not from
the mapper.  In particular, the last two fixtures are the reason the mapping
cannot be total: the engine gives both hands the same ``nut`` state and the same
``double_flush_draw`` flag, while their per-suit draws are different.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import pytest

from fpdb_3_legacy import hand_state as hs
from fpdb_3_legacy import hand_state_native as native
from fpdb_3_legacy import hand_state_omaha as omaha
from fpdb_3_legacy.equity import load_poker_eval

BACKEND_INSTALLED = load_poker_eval() is not None
needs_native = pytest.mark.skipif(not BACKEND_INSTALLED, reason="the native equity backend is not installed")

FLUSH_BITS = frozenset({"flush_draw", "nut_flush_draw", "backdoor_flush_draw", "double_flush_draw"})


@dataclass(frozen=True)
class FlushFixture:
    """One hand read as an Omaha player, with the answer written down independently."""

    name: str
    board: tuple[str, ...]
    hole: tuple[str, ...]
    state: native.FlushDraw
    double: bool
    bits: frozenset[str]


SUPPORTED_FIXTURES = (
    FlushFixture(
        "no flush draw",
        ("Ah", "Kd", "7c", "2s"),
        ("3d", "4c", "5h", "6s"),
        native.FlushDraw.NONE,
        False,
        frozenset(),
    ),
    FlushFixture(
        "one backdoor suit",
        ("2h", "8c", "9d"),
        ("Ah", "3h", "Qc", "Js"),
        native.FlushDraw.BACKDOOR,
        False,
        frozenset({"backdoor_flush_draw"}),
    ),
    FlushFixture(
        "one ordinary draw",
        ("2h", "5h", "8c"),
        ("Kh", "3h", "Qc", "Js"),
        native.FlushDraw.REGULAR,
        False,
        frozenset({"flush_draw"}),
    ),
    FlushFixture(
        "one nut draw",
        ("2h", "5h", "8c"),
        ("Ah", "3h", "Qc", "Js"),
        native.FlushDraw.NUT,
        False,
        frozenset({"nut_flush_draw"}),
    ),
    FlushFixture(
        "two ordinary draws",
        ("9h", "4h", "Ts", "3s"),
        ("Kh", "Qh", "Qs", "Js"),
        native.FlushDraw.REGULAR,
        True,
        frozenset({"flush_draw", "double_flush_draw"}),
    ),
)

#: The board has two hearts and two spades.  In the first hand both suits hold
#: their nut card (Ah and As); in the second only hearts does, while Ts 3s is an
#: ordinary spade draw.  The engine cannot distinguish those two hands.
AMBIGUOUS_FIXTURES = (
    FlushFixture(
        "two nut draws",
        ("Kh", "7s", "2h", "5s"),
        ("Ah", "9h", "As", "Ts"),
        native.FlushDraw.NUT,
        True,
        frozenset({"nut_flush_draw", "double_flush_draw"}),
    ),
    FlushFixture(
        "one nut and one ordinary draw",
        ("Kh", "7s", "2h", "5s"),
        ("Ah", "9h", "Ts", "3s"),
        native.FlushDraw.NUT,
        True,
        frozenset({"flush_draw", "nut_flush_draw", "double_flush_draw"}),
    ),
)


def _stored_flush_bits(state: hs.HandState) -> frozenset[str]:
    """Only the flush-related bits, leaving straight draws out of the comparison."""
    return frozenset(state.draws & FLUSH_BITS)


@needs_native
@pytest.mark.parametrize("fixture", SUPPORTED_FIXTURES, ids=lambda fixture: fixture.name)
def test_supported_states_map_to_the_independent_omaha_answer(fixture: FlushFixture) -> None:
    features = native.hand_features(fixture.board, fixture.hole)

    assert (features.flush_draw, features.double_flush_draw) == (fixture.state, fixture.double)
    assert omaha.native_flush_draws(features) == fixture.bits
    assert _stored_flush_bits(omaha.classify_omaha_high(fixture.hole, fixture.board)) == fixture.bits


@needs_native
def test_nut_and_double_has_two_different_stored_answers_and_no_unique_mapping() -> None:
    features = [native.hand_features(fixture.board, fixture.hole) for fixture in AMBIGUOUS_FIXTURES]

    assert {(feature.flush_draw, feature.double_flush_draw) for feature in features} == {(native.FlushDraw.NUT, True)}
    assert {fixture.bits for fixture in AMBIGUOUS_FIXTURES} == {
        frozenset({"nut_flush_draw", "double_flush_draw"}),
        frozenset({"flush_draw", "nut_flush_draw", "double_flush_draw"}),
    }
    for fixture, feature in zip(AMBIGUOUS_FIXTURES, features, strict=True):
        with pytest.raises(omaha.UnsupportedFlushDraw, match="does not determine"):
            omaha.native_flush_draws(feature)
        # The classifier keeps the independent per-suit answer for this valid
        # hand; it must not turn the ambiguity into a silently dropped bit.
        assert _stored_flush_bits(omaha.classify_omaha_high(fixture.hole, fixture.board)) == fixture.bits


@needs_native
@pytest.mark.parametrize(
    ("state", "name"),
    [(native.FlushDraw.NONE, "none"), (native.FlushDraw.BACKDOOR, "backdoor")],
)
def test_an_unsupported_double_flag_is_refused_instead_of_inventing_bits(state: native.FlushDraw, name: str) -> None:
    features = native.hand_features(("Ah", "Kd", "7c", "2s"), ("3d", "4c", "5h", "6s"))
    shaped = replace(features, flush_draw=state, flush_draw_name=name, double_flush_draw=True)

    with pytest.raises(omaha.UnsupportedFlushDraw, match="does not determine"):
        omaha.native_flush_draws(shaped)


@needs_native
@pytest.mark.parametrize(
    "hole",
    [
        ("3d", "4c", "5h", "6s", "8d"),
        ("3d", "4c", "5h", "6s", "8d", "9h"),
    ],
)
def test_the_mapping_does_not_claim_unverified_hole_counts(hole: tuple[str, ...]) -> None:
    features = native.hand_features(("Ah", "Kd", "7c", "2s"), hole)

    with pytest.raises(omaha.UnsupportedFlushDraw, match="four-card"):
        omaha.native_flush_draws(features)


def test_the_mapping_table_covers_every_engine_state_and_flag() -> None:
    expected = {(state, double) for state in native.FlushDraw for double in (False, True)}

    assert set(omaha.NATIVE_FLUSH_DRAW_BITS) == expected
