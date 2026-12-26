"""Wave 3 regressions for source attribution and unknown cache counters."""
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from fpdb_3_legacy import database_caches
from fpdb_3_legacy.raise_eligibility import _decision_source_context, _source_id, hand_decision_timeline
from tests.test_wave3_preaction_identity import _hand


def test_synthesized_seat_cannot_be_a_source_identity():
    from tests.test_raise_eligibility import _no_responder_hand_text, _parsed_stats

    hand, _ = _parsed_stats(_no_responder_hand_text())
    hand.addPlayer(99, "inferred", "100", source_seat=None)
    hand.addPlayer(98, "verified", "100", source_seat=97)
    context = _decision_source_context(hand)
    assert context is not None
    assert _source_id(context, "PREFLOP", "inferred", 3) is None
    assert _source_id(context, "PREFLOP", "verified", 3).seat == 97
    assert hand_decision_timeline(hand).participation_provenance == "partial_source_seats"
    assert any(p[1] == "inferred" for p in hand.players)


def test_short_big_blind_retains_nominal_facing_source():
    hand = _hand()
    hand.actions["BLINDSANTES"][1] = ("B", "big blind", D("0.75"), True)
    hand.players[1] = (2, "B", "0.75")
    hand._source_seats = tuple((s, n, "0.75" if n == "B" else c, o) for s, n, c, o in hand._source_seats)
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    first = timeline.decisions["PREFLOP", 0]
    assert first.to_call == D(1)
    assert (first.facing_seat, first.facing_source_action) == (2, 2)


@pytest.mark.parametrize("kind", ["session", "tourney"])
@pytest.mark.parametrize("values,expected", [([None, 2, None, 3], 5), ([2, None, 3], 5), ([None, None], None)])
def test_unknown_counter_cache_sum(monkeypatch, kind, values, expected):
    monkeypatch.setattr(database_caches, "SESSION_CACHE_KEYS", ["n", "chance"])
    cache = database_caches.DatabaseCachesMixin()
    cache.sc, cache.tc, cache.sessionTimeout = {}, {}, 30
    start = datetime(2026, 1, 1)
    for i, value in enumerate(values):
        pdata = {"A": {"chance": value}}
        if kind == "session":
            cache.storeSessionsCache(i + 1, {"A": 1}, start + timedelta(seconds=i), 2,
                                     {"type": "ring"}, pdata, [1])
        else:
            cache.storeTourneysCache(i + 1, {"A": 1}, start + timedelta(seconds=i), 2,
                                     {"type": "tour"}, pdata, [1])
    entry = cache.sc[2, 1][0] if kind == "session" else cache.tc[2, 1]
    assert entry["line"] == [len(values), expected]


def test_unknown_counter_when_a_hand_bridges_two_sessions(monkeypatch):
    monkeypatch.setattr(database_caches, "SESSION_CACHE_KEYS", ["n", "chance"])
    cache = database_caches.DatabaseCachesMixin()
    cache.sc, cache.sessionTimeout = {}, 30
    start = datetime(2026, 1, 1)
    for i, (minute, value) in enumerate([(0, None), (50, 2), (25, None)]):
        cache.storeSessionsCache(i + 1, {"A": 1}, start + timedelta(minutes=minute), 2,
                                 {"type": "ring"}, {"A": {"chance": value}}, [1])
    assert len(cache.sc[2, 1]) == 1
    assert cache.sc[2, 1][0]["line"] == [3, 2]

@pytest.mark.parametrize("post", [("ghost", "big blind", D("0.75")), ("B", "big blind", D("-0.75")), ("B", "big blind")])
def test_invalid_big_blind_cannot_supply_facing_identity(post):
    from fpdb_3_legacy.raise_eligibility import _initial_facing_source

    assert _initial_facing_source([post], {"A", "B"}, D(1)) == (None, None)
