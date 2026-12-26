"""Regression checks for explicit sitting out and persisted session merging."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

from fpdb_3_legacy import database_caches
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _Config


def test_fully_returned_ante_does_not_create_a_responder(monkeypatch):
    history = """Full Tilt Poker Game #99000000001: $1 + $0.10 Sit & Go (99000000002), Table 1 - 5/10 Ante 7 - No Limit Hold'em - 12:00:00 ET - 2025/01/01
The button is in seat #1
Seat 1: Alpha (100)
Seat 2: Beta (6)
Seat 3: Gamma (100)
Seat 4: Delta (100)
Alpha antes 7
Beta antes 6, and is all in
Gamma antes 7
Delta antes 7
Ante of 7 returned to Delta
Alpha posts the small blind of 5
Gamma posts the big blind of 10
*** HOLE CARDS ***
Dealt to Alpha [As Kd]
Alpha raises to 25
Gamma folds
Uncalled bet of 15 returned to Alpha
Alpha collected (39) from pot
*** SUMMARY ***
Total pot 39 | Rake 0
Seat 1: Alpha collected (39)
Seat 2: Beta showed [2c 3c] and lost
Seat 3: Gamma folded before the Flop
Seat 4: Delta
"""
    parser = Fulltilt(config=_Config())
    parser.obs, parser.index = history, 0
    monkeypatch.setattr(parser, "readFile", lambda: True)
    hand = parser.processHand(parser.allHandsAsList()[0])
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    assert "Delta" not in timeline.decisions["PREFLOP", 0].responders
    assert "Gamma" in timeline.decisions["PREFLOP", 0].responders


def test_persisted_session_merge_keeps_all_unknown_null(monkeypatch):
    monkeypatch.setattr(database_caches, "SESSION_CACHE_KEYS", ["n", "chance"])
    now = datetime(2026, 1, 1)
    cache = database_caches.DatabaseCachesMixin()
    monkeypatch.setattr(cache, "sessionTimeout", 30, raising=False)
    cache.sc = {(2, 1): [{"hid": 3, "startTime": now, "endTime": now, "line": [1, None]}]}
    cache.s = {3: {"id": 8}}
    cache.sql = SimpleNamespace(query={
        "select_SC": "select", "update_SC": "update", "insert_SC": "insert",
        "delete_SC": "delete", "placeholder": "?",
    })
    cursor = Mock()
    cache.get_cursor = lambda: cursor
    monkeypatch.setattr(cache, "fetchallDict", lambda *args: [
        dict(id=i, sessionId=8, startTime=now, endTime=now, n=1, chance=None) for i in (1, 2)
    ], raising=False)
    cache.get_last_insert_id = lambda cursor: 9
    cache.commit = lambda: None
    cache.storeSessionsCache(3, {}, now, 2, {"type": "ring"}, {}, [1], doinsert=True)
    inserted = next(call.args[1] for call in cursor.execute.call_args_list if call.args[0] == "insert")
    assert inserted[-2:] == [3, None]
