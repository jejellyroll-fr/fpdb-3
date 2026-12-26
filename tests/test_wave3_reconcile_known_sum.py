"""Legacy cache observations follow SQL SUM, including all-NULL groups."""
import sqlite3

import pytest

from tools.corpus.wave2_reconciliation import (
    CacheCounts,
    HandFlags,
    project_cache_counts,
    read_cache_counts,
)


@pytest.mark.parametrize("values,expected", [
    ([None, 1, None, 1], 2),
    ([1, None, 1], 2),
    ([None, None], None),
    ([0, None], 0),
])
def test_legacy_projection_and_read_ignore_only_unknown_inputs(values, expected):
    flags, identities = {}, {}
    for i, value in enumerate(values):
        key = ("room", str(i), "NLHE", 1)
        flags[(*key, "rfi", "1")] = HandFlags(None if value is None else bool(value), None if value is None else False)
        identities[key] = (7, 9, str(i))
    projected = project_cache_counts(flags, identities, by_position=False)
    assert projected[(7, 9, None, "rfi", "1")] == CacheCounts(expected, None if expected is None else 0)

    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE HudCache (playerId INTEGER, gametypeId INTEGER, position TEXT, "
                   "raiseFirstInChance INTEGER, raisedFirstIn INTEGER)")
        db.executemany("INSERT INTO HudCache VALUES (7, 9, ?, ?, ?)",
                       [(str(i), v, None if v is None else 0) for i, v in enumerate(values)])
        observed = read_cache_counts(db.cursor(), table="HudCache", player_ids=[7], game_ids=[9],
                                     statistics=["rfi"], rule_version="1", by_position=False)
    assert observed == projected
