"""HUD batch boundaries must preserve unknown statistical decisions."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fpdb_3_legacy import database_caches as caches
from fpdb_3_legacy.sql_queries_hud_cache_write import hud_cache_write_queries


@pytest.mark.parametrize(
    "values,legacy,versioned",
    [
        ((None, 1), 1, None),
        ((1, None), 1, None),
        ((None, None), None, None),
        ((1, 0), 1, 1),
    ],
)
def test_hud_buffer_preserves_versioned_unknown(monkeypatch, values, legacy, versioned):
    keys = ["n", "street0_4BChance", "street1CheckRaiseChanceV2"]
    monkeypatch.setattr(caches, "CACHE_KEYS", keys)
    monkeypatch.setattr(caches, "_CHECK_RAISE_V2_INDEXES", (2,), raising=False)
    monkeypatch.setattr(caches, "HUDCACHE_EXTRA_KEYS", [])
    monkeypatch.setattr(caches.hud_day, "style_key", lambda *args: "A000000")
    cache = caches.DatabaseCachesMixin()
    cache.hcbulk = {}
    cache.day_start = 0
    cache.build_full_hudcache = False
    cache.ttnew, cache.ttold = set(), set()
    cache.import_options = {"hhBulkPath": ""}
    for value in values:
        cache.storeHudCache(
            1,
            None,
            {"A": 1},
            None,
            {
                "A": {
                    "position": 0,
                    "tourneyTypeId": None,
                    "street0_4BChance": value,
                    "street1CheckRaiseChanceV2": value,
                }
            },
        )
    assert next(iter(cache.hcbulk.values())) == [2, legacy, legacy]
    unknown = next(iter(cache._hcbulk_v2_unknown.values()))
    assert (2 in unknown) == (versioned is None)


def test_hud_update_uses_nullable_writer(monkeypatch):
    cache = caches.DatabaseCachesMixin()
    cache.hcbulk = {(1, 2, 1, "D", None, "A000000"): [1]}
    cache.day_start = 0
    cache.build_full_hudcache = False
    cache.ttnew, cache.ttold = set(), set()
    cache.import_options = {"hhBulkPath": ""}
    monkeypatch.setattr(caches.hud_day, "style_key", lambda *args: "A000000")
    cache.sql = SimpleNamespace(query={**hud_cache_write_queries(), "placeholder": "?"})
    cursor = Mock()
    cursor.fetchall.side_effect = [[(7, 1, 2, 1, "D", "A000000")], []]
    monkeypatch.setattr(cache, "get_cursor", lambda: cursor, raising=False)
    monkeypatch.setattr(cache, "commit", lambda: None, raising=False)
    writer = Mock()
    monkeypatch.setattr(caches, "_execute_cache_update", writer)
    # Exercise the actual flush with the production query and a pre-buffered row.
    cache.storeHudCache(1, None, {}, None, {}, doinsert=True)
    assert writer.call_count == 1
    assert writer.call_args.args[1].replace("?", "%s") == cache.sql.query["update_hudcache"]
    sql, _ = caches._nullable_cache_query(cache.sql.query["update_hudcache"])
    assert "street0_4BChance=COALESCE(street0_4BChance+%s, street0_4BChance, %s)" in sql
    assert "street1CheckRaiseChanceV2=street1CheckRaiseChanceV2+%s" in sql
