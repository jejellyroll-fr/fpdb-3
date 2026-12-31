"""Certify numeric seat identity across native adapters and SQL storage."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hand_admission import _facts, classify_hands


def hand(seats, *, public=False):
    return SimpleNamespace(
        handid=1001,
        siteId=16,
        publicDB=public,
        hero="A",
        players=list(zip(seats, ("A", "B"))),
        startTime="2026-01-01 12:00:00",
        gametype={
            "type": "ring",
            "base": "hold",
            "category": "holdem",
            "limitType": "nl",
            "currency": "USD",
            "sb": "0.05",
            "bb": "0.10",
            "ante": 0,
            "mix": "none",
        },
    )


@pytest.mark.parametrize("public", [False, True])
def test_native_string_seats_match_stored_integer_seats(public):
    original = hand((0, 3), public=public)
    incoming = hand(("0", "3"), public=public)
    row = (1001, 16, 0, *_facts(original))
    duplicates = []
    assert classify_hands([incoming], [row], duplicates) == ([], 1, 0)
    assert duplicates == [incoming]
    assert classify_hands([original, incoming], []) == ([original], 1, 0)


@pytest.mark.parametrize("seats", [("0", 0), ("bad", 1), (True, 1), (None, 1), ("01", 2)])
def test_invalid_or_ambiguous_seats_are_conflicts(seats):
    assert classify_hands([hand(seats)], []) == ([], 0, 1)
