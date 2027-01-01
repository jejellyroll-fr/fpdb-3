"""Exercise Winamax audit imports across reconnect and duplicate boundaries."""

import os
import tempfile
from pathlib import Path

import pytest

from tools.audit_winamax_blinds_1662 import (
    FIXTURES,
    ROOT,
    compare,
    expected_posts,
    reconcile_cache,
    replay_matches,
    run_worker,
)

ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_1662_TEST_ENGINES", "").split(","))]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("save_actions", [True, False])
def test_duplicate_and_reconnect_preserve_stored_seats(engine, save_actions):
    from tools.wave9_database_parity import _server

    raw = (ROOT / "regression-test-files/cash/Winamax/Flop" / FIXTURES[0]).read_text(encoding="utf8")
    raw = raw.split("\n\n")[0] + "\n"
    with tempfile.TemporaryDirectory(prefix="fpdb-1662-", dir="/tmp" if os.name == "posix" else None) as temp:
        directory = Path(temp)
        with _server(engine, directory) as params:
            options = {"save_actions": save_actions, "repeat": True, "rebuild": True}
            if engine != "sqlite":
                options["database"] = params
            result = run_worker(ROOT, directory / "worker", raw, options=options)
    assert result.get("first_counts") == [1, 0, 0, 0, 0], result
    assert result["repeat_counts"] == [0, 1, 0, 0, 0]
    first, reopened = result["first"], result["reconnected"]
    assert compare(first, reopened)["outcome"] == "unchanged"
    assert bool(first["actions"]) is save_actions
    assert replay_matches(expected_posts(raw), first) is (True if save_actions else None)
    assert first["hud_cache"] == reopened["hud_cache"] == result["rebuilt"]["hud_cache"]
    assert {row["seat"] for row in first["hud_cache"]} == set(first["players"])
    assert len(first["hud_cache"]) == len(first["players"])
    assert all(finding["outcome"] == "unchanged" for finding in reconcile_cache(first).values())
    for row in first["hud_cache"]:
        assert row["n"] == 1
        metrics = first["players"][row["seat"]]["metrics"]
        assert all(value == metrics[key] for key, value in row["metrics"].items())
