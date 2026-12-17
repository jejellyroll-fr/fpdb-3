"""The Omaha classifier still stores what it stored, hand for hand (#1059).

The corpus in :mod:`tests.helpers.hand_state_omaha_golden` was recorded from the
derivation *before* the classifier moved onto the engine's typed features, and
re-recorded for version 4, the one field the vocabulary change renames. Every
other field is the value a derivation produced and the engine agrees with, so
this module is what makes both halves a provenance change rather than a drift:
it fails if any value moves, if the corpus stops reaching a category, or if a
version-3 name migrates to a name the documented rule does not allow.
"""

from __future__ import annotations

from typing import Final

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
from tests.helpers.hand_state_omaha_golden import GOLDEN, PAIR_DETAIL_V3, WITNESSES, GoldenHand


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


#: How a version-3 name becomes a version-4 one: what the vocabulary change did,
#: one shape at a time. ``None`` may become a fact the board states, not a gap.
MIGRATION: Final[dict[str | None, frozenset[str | None]]] = {
    "overpair": frozenset({"overpair"}),
    "top_pair": frozenset({"top_pair"}),
    # Version 3 called every rank between the board's top and its bottom middle;
    # version 4 separates the second highest rank from everything below it.
    "middle_pair": frozenset({"second_pair", "low_pair"}),
    "bottom_pair": frozenset({"low_pair"}),
    "pocket_pair_below_board": frozenset({"underpair"}),
    "set": frozenset({"top_set", "middle_set", "bottom_set"}),
    "trips": frozenset({"trips", "board_trips"}),
    "top_two": frozenset({"top_two"}),
    "middle_two": frozenset({"middle_two"}),
    "bottom_two": frozenset({"bottom_two"}),
    None: frozenset({"board_pair", "board_trips", None}),
}


def test_the_version_3_names_migrate_as_documented() -> None:
    """Every recorded version-3 name lands on a version-4 name the rule allows.

    The two columns are read from the same hands, so this is the migration itself
    and not a restatement of it: a name that appears in one and not the other
    fails here.
    """
    assert len(PAIR_DETAIL_V3) == len(GOLDEN), "one version-3 record per hand"
    for golden, before in zip(GOLDEN, PAIR_DETAIL_V3, strict=True):
        assert before in MIGRATION, before
        assert (golden.pair_detail or None) in MIGRATION[before], (
            golden.board,
            golden.hole,
            before,
            golden.pair_detail,
        )


def test_the_migration_reaches_the_names_it_splits() -> None:
    """The corpus exercises both halves of the one name that splits, and both new names."""
    migrated = {
        golden.pair_detail for golden, before in zip(GOLDEN, PAIR_DETAIL_V3, strict=True) if before == "middle_pair"
    }
    assert migrated == {"second_pair", "low_pair"}
    assert {golden.pair_detail for golden, before in zip(GOLDEN, PAIR_DETAIL_V3, strict=True) if before is None} == {
        "board_pair",
        "board_trips",
        "",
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
