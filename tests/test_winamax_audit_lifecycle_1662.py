"""Exercise Winamax audit imports across reconnect and duplicate boundaries."""

import json
import os
import tempfile
from pathlib import Path

import pytest

from tools.audit_winamax_blinds_1662 import (
    FIXTURES,
    NEGATIVE_CONTROL,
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
                if engine == "postgresql":
                    import psycopg
                    from psycopg import sql

                    with psycopg.connect(host=params["db-host"], port=params["db-port"], user=params["db-user"],
                                         password=params["db-password"], dbname="postgres", autocommit=True) as conn:
                        # Identifier quotes the generated database name for PostgreSQL.
                        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(params["db-user"])))  # nosemgrep
                    params["db-databaseName"] = params["db-user"]
                options["database"] = {key: params[key] for key in
                                       ("db-server", "db-backend", "db-host", "db-port", "db-user",
                                        "db-password", "db-databaseName")}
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


@pytest.mark.parametrize("fixture", [
    "NLHE-2max-EUR-2-4-201704.go.fast.txt",
    "NLHE-5max-EUR-1-2-201201.Hero.Sitting.Out.txt",
])
def test_native_holdem_controls(fixture, tmp_path):
    raw = (ROOT / "regression-test-files/cash/Winamax/Flop" / fixture).read_text(encoding="utf8")
    raw = raw.split("\n\n")[0] + "\n"
    result = run_worker(ROOT, tmp_path / "worker", raw)
    assert result["outcome"] == "imported"
    assert result["category"] == "holdem"
    assert replay_matches(expected_posts(raw), result) is True
    assert all(f["outcome"] == "unchanged" for f in reconcile_cache(result).values())


def test_other_room_negative_control(tmp_path):
    raw = (ROOT / "regression-test-files/cash/Stars/Flop" / NEGATIVE_CONTROL).read_text(encoding="utf8")
    result = run_worker(ROOT, tmp_path / "worker", raw.split("\n\n")[0] + "\n", options={"site": "PokerStars"})
    assert result["outcome"] == "imported"
    assert result["category"] == "holdem"
    assert len(result["players"]) == 6
    assert result["actions"]

def test_rejects_mismatched_server_options(monkeypatch):
    from tools.audit_winamax_blinds_1662 import worker_options

    monkeypatch.setenv("FPDB_1662_WORKER_OPTIONS", json.dumps({"database": {"db-backend": 4}}))
    with pytest.raises(ValueError):
        worker_options()


def test_reconcile_detects_wrong_position():
    result = {"outcome": "imported", "players": {"1": {"metrics": {"position": 0}}},
              "hud_cache": [{"seat": "1", "position": "M", "n": 1, "metrics": {}}]}
    assert reconcile_cache(result)["1"]["outcome"] == "different"


def test_explicit_postgres_endpoint_never_uses_peer(monkeypatch):
    import sys
    from types import SimpleNamespace

    from fpdb_3_legacy.database_connection import DatabaseConnectionMixin

    calls = []

    def connect(**kwargs):
        calls.append(kwargs)
        return object()

    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=connect, OperationalError=OSError))
    db = DatabaseConnectionMixin()
    db.host = "127.0.0.1"
    db._explicit_database_endpoint = True
    db.is_connected = lambda: getattr(db, "_Database__connected", False)
    db._connect_postgresql(db.host, 54321, "test_user", "secret", "test_db")
    assert len(calls) == 1
    assert {key: calls[0][key] for key in ("host", "port", "user", "password", "dbname")} == {
        "host": db.host, "port": 54321, "user": "test_user", "password": "secret", "dbname": "test_db"
    }
