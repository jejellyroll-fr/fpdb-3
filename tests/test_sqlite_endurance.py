"""tools/sqlite_endurance.py replays a multi-table session and checks what must hold at any speed (#969)."""

from __future__ import annotations

import random
import sqlite3
import threading

import pytest

from tools import sqlite_endurance as endurance
from tools.sqlite_endurance import Config

QUICK = {"duration": 2.0, "prefill_hands": 500, "speedup": 600.0}


def test_a_short_run_loses_and_duplicates_nothing_and_keeps_the_database_intact() -> None:
    report = endurance.execute(Config(tables=6, **QUICK))

    checks = report["checks"]
    assert report["errors"] == []
    assert report["submitted_hands"] > 0
    assert checks["hands"] == checks["expected_hands"] == 500 + report["submitted_hands"]
    assert checks["no_hand_lost"]
    assert checks["no_hand_duplicated"]
    assert checks["players_consistent"]
    assert checks["cache_consistent"]
    assert checks["integrity_check"] == "ok"
    assert report["verdict"]["correct"] is True
    assert report["import_latency_s"]["count"] == report["hud_latency_s"]["count"] == report["submitted_hands"]


def test_bursts_and_a_connection_shared_with_the_hud_are_checked_the_same_way() -> None:
    report = endurance.execute(Config(tables=12, burst_every=0.5, hud_connections="shared", **QUICK))

    assert report["verdict"]["correct"] is True
    assert report["batch_size"]["max"] > 1, "a burst of twelve hands is written as a batch"
    assert report["config"]["hud_connections"] == "shared"


@pytest.mark.skipif(endurance.db_backup is None, reason="db_backup is not in this tree yet")
def test_a_backup_taken_under_load_is_consistent_and_does_not_break_the_run() -> None:
    report = endurance.execute(Config(tables=6, backup_every=0.4, **QUICK))

    assert report["verdict"]["correct"] is True
    assert report["backups"]["count"] >= 1
    assert report["errors"] == []


def test_a_lost_hand_is_caught(monkeypatch) -> None:
    real = endurance._write_batch

    def dropping(run, connection, batch, rng):
        real(run, connection, batch[:-1], rng)  # the last hand of every batch is never written

    monkeypatch.setattr(endurance, "_write_batch", dropping)

    report = endurance.execute(Config(tables=6, burst_every=0.3, **QUICK))

    assert report["checks"]["no_hand_lost"] is False
    assert report["verdict"]["correct"] is False


def test_the_command_line_reports_and_exits_with_the_verdict(capsys, tmp_path) -> None:
    out = tmp_path / "run.json"

    code = endurance.main(
        ["--tables", "3", "--duration", "1", "--prefill-hands", "200", "--speedup", "600", "--json", str(out)]
    )

    assert code == 0
    assert "SQLite endurance" in capsys.readouterr().out
    assert out.read_text().startswith("{")


def test_the_arrival_schedule_is_repeatable_and_has_every_burst() -> None:
    config = Config(tables=4, duration=10.0, burst_every=2.0, speedup=0.0)

    first = endurance.arrival_schedule(config, random.Random(3))
    second = endurance.arrival_schedule(config, random.Random(3))

    assert first == second
    assert len(first) == 4 * 4  # bursts at 2, 4, 6 and 8 seconds, one hand per table
    assert [offset for offset, _ in first] == sorted(offset for offset, _ in first)


def test_percentiles_use_the_nearest_rank() -> None:
    values = [float(n) for n in range(1, 101)]

    assert endurance.percentile(values, 0.5) == 50.0
    assert endurance.percentile(values, 0.95) == 95.0
    assert endurance.percentile(values, 0.99) == 99.0
    assert endurance.percentile([], 0.95) is None
    assert endurance.summarise([2.0, 1.0])["max"] == 2.0


def test_a_growing_backlog_has_a_positive_slope() -> None:
    growing = [(float(t), t * 3, 0, 0) for t in range(10)]
    flat = [(float(t), 4, 0, 0) for t in range(10)]

    assert endurance.backlog_trend(growing) == pytest.approx(3.0)
    assert endurance.backlog_trend(flat) == 0.0
    assert endurance.backlog_trend(flat[:2]) == 0.0


@pytest.mark.perf
def test_24_tables_on_a_larger_database_stay_correct_under_bursts_and_backups() -> None:
    """Advisory and longer: the provisional shape of the issue's target, scaled to run in a minute."""
    report = endurance.execute(
        Config(
            tables=24,
            hands_per_hour=80,
            speedup=300.0,
            duration=20.0,
            prefill_hands=100_000,
            burst_every=5.0,
            backup_every=8.0 if endurance.db_backup is not None else 0.0,
        )
    )

    assert report["verdict"]["correct"] is True, endurance.render(report)


def test_a_cache_with_wrong_winnings_is_caught(monkeypatch) -> None:
    real = endurance.verify

    def tampered(path, prefilled, submitted):
        import sqlite3

        connection = sqlite3.connect(path)
        connection.execute("UPDATE HudCache SET won = won + 1000")
        connection.commit()
        connection.close()
        return real(path, prefilled, submitted)

    monkeypatch.setattr(endurance, "verify", tampered)

    report = endurance.execute(Config(tables=3, **QUICK))

    assert report["checks"]["cache_consistent"] is False
    assert report["verdict"]["correct"] is False


def test_a_failing_importer_connection_ends_the_run_with_an_error(monkeypatch) -> None:
    real = endurance.connect
    calls = {"n": 0}

    def flaky(path):
        calls["n"] += 1
        if threading.current_thread().name == "importer":
            msg = "cannot open"
            raise sqlite3.OperationalError(msg)
        return real(path)

    monkeypatch.setattr(endurance, "connect", flaky)

    report = endurance.execute(Config(tables=3, **QUICK))

    assert any("importer" in error for error in report["errors"])
    assert report["verdict"]["correct"] is False
