"""Measure the persisted Research pipeline on disposable SQL engines (#1611)."""

import json
import os
from pathlib import Path

import pytest

from tests.helpers.disposable_repair_sql import open_disposable_server
from tools.benchmark_research_index_pipeline import profile
from tools.benchmark_wave9_draw_research import _database, _populate

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_research_pipeline_matches_sqlite(tmp_path, backend):
    count = int(os.environ.get("FPDB_1611_PROFILE_HANDS", "40"))
    runs = int(os.environ.get("FPDB_1611_PROFILE_RUNS", "1"))
    memory = os.environ.get("FPDB_1611_PROFILE_MEMORY") == "1"
    if count < 1 or runs < 1:
        raise ValueError("hand count and runs must be positive")
    config, db = open_disposable_server(tmp_path / "server", backend, ROOT)
    local = None
    try:
        db.recreate_tables()
        _populate(ROOT, tmp_path / "server" / "fixtures", count, config, db)
        local = _database(ROOT, tmp_path / "sqlite", count)
        expected = profile(local, runs=runs, memory=memory)
        actual = profile(db, runs=runs, memory=memory)
        assert actual["report_sha256"] == expected["report_sha256"]
        assert actual["coverage"] == expected["coverage"]
        for result in (expected, actual):
            assert result["counts"]["indexes"] == count
            assert result["counts"]["sql_SELECT"] > 0
            assert result["coverage"]["decision_contexts"] == 7 * count
        print(json.dumps({"backend": backend, "hands": count, "sqlite": {
            k: v for k, v in expected.items() if k != "index_action_counts"
        }, "server": {k: v for k, v in actual.items() if k != "index_action_counts"}}, default=str))
    finally:
        if local is not None:
            local.disconnect()
        try:
            db.rollback()
            db.drop_tables()
            db.commit()
        finally:
            db.disconnect()
