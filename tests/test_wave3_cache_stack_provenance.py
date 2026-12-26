"""Regression tests for normalized source stacks and nullable cache batches."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fpdb_3_legacy import database_caches
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker
from fpdb_3_legacy.raise_eligibility import _starting_stacks
from tests.test_raise_eligibility import _Config


@pytest.mark.parametrize("parser_type", [Merge, PokerTracker])
def test_merge_normalization_survives_source_snapshot_cleanup(parser_type):
    hand = Hand.__new__(Hand)
    hand.gametype = {"type": "tour", "base": "hold", "limitType": "nl", "bb": "10"}
    hand.players = [[2, "B", "10", None, None]]
    hand.stacks = {"B": Decimal(10)}
    hand._source_seats = ((2, "B", "10", False),)
    parser = parser_type(config=_Config())
    parser.sitename = "Merge"
    parser.adjustMergeTourneyStack(hand, "B", "10")
    assert _starting_stacks(hand) == ({"B": Decimal(20)}, Decimal(10))
    hand.players = []
    assert _starting_stacks(hand) == ({"B": Decimal(20)}, Decimal(10))


@pytest.mark.parametrize("kind", ["cards", "positions"])
@pytest.mark.parametrize("values,expected", [([None, 1], 1), ([1, None], 1), ([None, None], None)])
def test_buffered_cache_groups_preserve_unknowns(monkeypatch, kind, values, expected):
    monkeypatch.setattr(database_caches, "SESSION_CACHE_KEYS", ["n", "chance"])
    monkeypatch.setattr(database_caches, "POSITION_CACHE_KEYS", ["n", "chance"], raising=False)
    cache = database_caches.DatabaseCachesMixin()
    cache.dcbulk, cache.pcbulk = {}, {}
    cache.s = {i: {"wid": 1, "mid": 1} for i in (1, 2)}
    cache.wmnew, cache.wmold, cache.ttnew, cache.ttold = set(), set(), set(), set()
    cache.import_options = {"hhBulkPath": ""}
    keys = ("update_cardscache", "insert_cardscache", "select_cardscache_ring", "select_cardscache_tour",
            "update_positionscache", "insert_positionscache", "select_positionscache_ring",
            "select_positionscache_tour")
    cache.sql = SimpleNamespace(query={**{key: key for key in keys}, "placeholder": "?"})
    cursor = Mock()
    cursor.fetchone.return_value = None
    monkeypatch.setattr(cache, "get_cursor", lambda: cursor, raising=False)
    inserts = []
    monkeypatch.setattr(cache, "executemany", lambda c, q, rows: inserts.extend(rows), raising=False)
    monkeypatch.setattr(cache, "commit", lambda: None, raising=False)
    for i, value in enumerate(values, 1):
        pdata = {"A": {"chance": value, "startCards": 12, "position": "B"}}
        args = (i, {"A": 1}, None, 2, 0, pdata)
        if kind == "cards":
            cache.storeCardsCache(*args, [1], "UTC", i == 2)
        else:
            cache.storePositionsCache(*args, {"maxPosition": 3}, [1], "UTC", i == 2)
    assert len(inserts) == 1
    assert inserts[0][-2:] == [2, expected]
