"""Validate historical NLHE check-raise reconstruction against parsed hands."""

from pathlib import Path

import pytest

from fpdb_3_legacy.check_raise_rederivation import UnsupportedCheckRaiseEvidence, rederive_nlhe_check_raise_v2
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_raise_eligibility import _Config


def _parse(text):
    parser = PokerStars(config=_Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    for raw in parser.allHandsAsList():
        yield parser.processHand(raw)


def _assert_matches(hand):
    result = rederive_nlhe_check_raise_v2(hand)
    stats = DerivedStats()
    stats.getStats(hand)
    for player, fields in result.items():
        assert fields == {key: stats.handsplayers[player][key] for key in fields}
    return result


@pytest.mark.parametrize("fixture,expected", [
    ("check_raise_short_all_in_after_check.txt", (False, False)),
    ("check_raise_multiway_all_in_with_responder.txt", (True, False)),
    ("check_raise_normal_bet_after_check.txt", (True, False)),
    ("check_raise_through_after_check.txt", (False, False)),
    ("check_raise_after_check.txt", (True, True)),
])
def test_labelled_check_raise_cases(fixture, expected):
    path = Path(__file__).parent / "fixtures/hands/pokerstars/holdem" / fixture
    hand = next(_parse(path.read_text()))
    result = _assert_matches(hand)["Hero"]
    assert (result["street1CheckRaiseChanceV2"], result["street1CheckRaiseDoneV2"]) == expected


def test_native_fixture_and_unverified_source():
    root = Path(__file__).resolve().parents[1]
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    count = 0
    last_hand = None
    for hand in _parse(fixture.read_text()):
        _assert_matches(hand)
        last_hand = hand
        count += 1
    assert count == 78
    assert last_hand is not None
    last_hand._source_seats = ()
    with pytest.raises(UnsupportedCheckRaiseEvidence, match="unverified_source_seats"):
        rederive_nlhe_check_raise_v2(last_hand)


@pytest.mark.parametrize("fixture", ["check_raise_after_check.txt", "check_raise_normal_bet_after_check.txt"])
def test_observed_raise_cannot_prove_unknown_rights(fixture, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    from fpdb_3_legacy import check_raise_rederivation as reconstruction
    from fpdb_3_legacy.raise_eligibility import hand_decision_timeline

    path = Path(__file__).parent / "fixtures/hands/pokerstars/holdem" / fixture
    hand = next(_parse(path.read_text()))
    timeline = hand_decision_timeline(hand)
    index = reconstruction._first_response(hand.actions["FLOP"], "Hero")
    decisions = dict(timeline.decisions)
    original = decisions["FLOP", index]
    decisions["FLOP", index] = replace(original, actions=replace(original.actions, can_raise=None))
    monkeypatch.setattr(reconstruction, "hand_decision_timeline", lambda _hand: SimpleNamespace(decisions=decisions))
    with pytest.raises(UnsupportedCheckRaiseEvidence, match="unknown_raise_rights"):
        rederive_nlhe_check_raise_v2(hand)


def test_intervening_raise_and_later_backraise_are_not_new_check_responses():
    from fpdb_3_legacy.check_raise_rederivation import _first_response

    actions = [("Hero", "checks"), ("A", "bets"), ("B", "raises"), ("Hero", "calls")]
    assert _first_response(actions, "Hero") is None
    actions = [("Hero", "checks"), ("A", "bets"), ("Hero", "calls"),
               ("B", "raises"), ("Hero", "raises")]
    assert _first_response(actions, "Hero") == 2
