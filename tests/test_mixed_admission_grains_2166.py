from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hand_admission import classify_hands


def make_hand(public, hero="A", big_blind="0.10"):
    return SimpleNamespace(
        handid=1001,
        siteId=1,
        publicDB=public,
        hero=hero,
        players=[(1, "A"), (2, "B")],
        startTime="2026-01-01 12:00:00",
        gametype={
            "type": "ring", "base": "hold", "category": "holdem",
            "limitType": "nl", "currency": "USD", "sb": "0.05",
            "bb": big_blind, "ante": 0, "mix": "none",
        },
    )


@pytest.mark.parametrize("public_first", [False, True])
def test_mixed_import_replays_share_both_identity_grains(public_first):
    first = make_hand(public_first)
    replay = make_hand(not public_first)
    accepted, duplicates, conflicts = classify_hands([first, replay], [])
    assert accepted == [first]
    assert (duplicates, conflicts) == (1, 0)


def test_public_seats_remain_distinct_and_ordinary_conflicts_are_refused():
    first = make_hand(True)
    other_seat = make_hand(True, hero="B")
    conflicting = make_hand(False, big_blind="0.20")
    accepted, duplicates, conflicts = classify_hands([first, other_seat, conflicting], [])
    assert accepted == [first, other_seat]
    assert (duplicates, conflicts) == (0, 1)
