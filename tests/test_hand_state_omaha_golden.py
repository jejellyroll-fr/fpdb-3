"""The Omaha classifier still stores what it stored, hand for hand (#1059).

``hand_state_omaha`` derived its features in Python from ``pe_hand_features.c``'s
definitions. It now reads the engine's typed features instead, which is a change
of provenance: the same values must come out, so no stored row changes and no
extractor version moves. This module is the proof -- :mod:`tests.helpers.
hand_state_omaha_golden` was recorded from the derivation *before* the switch --
and it also fails if the corpus ever stops reaching a category, so equality
cannot become vacuous.
"""

from __future__ import annotations

import pytest

from fpdb_3_legacy import hand_state as hs
from fpdb_3_legacy import hand_state_native as native
from fpdb_3_legacy import hand_state_omaha as omaha
from fpdb_3_legacy.hand_state import (
    BLOCKER_CATEGORIES,
    DRAW_CATEGORIES,
    MADE_HANDS,
    NUTNESS_LEVELS,
    PAIR_DETAILS,
    HandState,
)
from tests.helpers.hand_state_omaha_golden import GOLDEN, WITNESSES, GoldenHand


def _encode(state: HandState) -> GoldenHand:
    """A classified hand in the golden file's spelling."""
    return GoldenHand(
        " ".join(state.board),
        " ".join(state.hole_cards),
        state.made_hand,
        state.made_hand_label,
        state.pair_detail or "",
        " ".join(sorted(state.draws)),
        " ".join(sorted(state.blockers)),
        state.nutness,
        state.beats,
        state.holdings,
    )


def _classify(golden: GoldenHand) -> GoldenHand:
    state = omaha.classify_omaha_high(tuple(golden.hole.split()), tuple(golden.board.split()))
    return _encode(state)


def test_every_corpus_hand_still_answers_what_it_answered() -> None:
    """Field for field: where the answer comes from changed, what it is did not."""
    mismatched = [(golden, _classify(golden)) for golden in GOLDEN if _classify(golden) != golden]
    assert not mismatched, "\n".join(
        f"{old.board} / {old.hole}:\n  recorded: {old}\n  now:      {new}" for old, new in mismatched
    )


def test_the_corpus_still_reaches_every_category() -> None:
    """Each vocabulary the state carries is reached, so the equality is not hollow.

    ``double_gutshot`` and ``straight_blocker`` are Hold'em's and are never set
    on an Omaha hand, so the corpus cannot reach them and must not.
    """
    assert len(GOLDEN) > WITNESSES, "the breadth pass is missing from the corpus"
    assert {golden.made_hand for golden in GOLDEN} == set(MADE_HANDS)
    assert {golden.pair_detail for golden in GOLDEN} == set(PAIR_DETAILS) | {""}
    assert {golden.nutness for golden in GOLDEN} == set(NUTNESS_LEVELS)
    assert {name for golden in GOLDEN for name in golden.draws.split()} == set(DRAW_CATEGORIES) - {"double_gutshot"}
    assert {name for golden in GOLDEN for name in golden.blockers.split()} == set(BLOCKER_CATEGORIES) - {
        "straight_blocker"
    }


def test_the_corpus_covers_every_street() -> None:
    """A flop, a turn and a river each, because the draws differ by street."""
    assert {"3", "4", "5"} <= {str(len(golden.board.split())) for golden in GOLDEN}


class TestTheClassifierReadsTheEngine:
    """The switch is a dependency, not a convenience: the engine answers the hand."""

    def test_the_classifier_asks_the_engine(self, monkeypatch: pytest.MonkeyPatch) -> None:
        asked = []
        real = native.hand_features

        def spy(board, hole):
            asked.append((tuple(board), tuple(hole)))
            return real(board, hole)

        monkeypatch.setattr(omaha.hand_state_native, "hand_features", spy)
        omaha.classify_omaha_high(("Kh", "Qc", "3d", "4s"), ("Kd", "9h", "2c"))
        assert asked == [(("Kd", "9h", "2c"), ("Kh", "Qc", "3d", "4s"))]

    def test_a_missing_engine_is_an_environment_fault_and_not_a_hand_without_state(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The store re-raises this one and swallows the rest, and that is the point."""

        def unavailable(board, hole):
            raise native.NativeFeaturesUnavailable("the engine has no typed hand features")

        monkeypatch.setattr(omaha.hand_state_native, "hand_features", unavailable)
        with pytest.raises(hs.EvaluatorUnavailable, match="typed hand features"):
            omaha.classify_omaha_high(("Kh", "Qc", "3d", "4s"), ("Kd", "9h", "2c"))

    def test_the_adapter_s_refusal_is_an_environment_fault(self) -> None:
        assert issubclass(native.NativeFeaturesUnavailable, hs.EvaluatorUnavailable)
