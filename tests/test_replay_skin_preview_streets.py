"""Synthetic preview hands expose the street where private cards are dealt."""

import pytest

from fpdb_3_legacy.replay_render import build_replay_model
from fpdb_3_legacy.replay_skin_preview import SyntheticHand, _cash_6max, _tournament_9max


@pytest.mark.parametrize("factory", [_cash_6max, _tournament_9max])
def test_preview_builds_with_preflop_hole_streets(factory):
    hand = factory()
    assert hand.holeStreets == ["PREFLOP"]
    assert build_replay_model(hand, info="").steps


def test_explicit_hole_streets_are_preserved():
    assert SyntheticHand(holeStreets=["THIRD"]).holeStreets == ["THIRD"]
