"""Source-level checks for the Windows frozen-candidate recovery probe."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from tools.windows_candidate_recovery import _check_interrupt, _writer, exercise

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


def test_recovery_probe_round_trip(tmp_path):
    result = exercise(tmp_path / "probe", FIXTURE)
    assert set(result.values()) == {"passed"}
    assert {"import", "duplicate", "annotations", "report_cache", "replay", "interrupted_write", "double_restore", "integrity"} == set(result)


def test_probe_refuses_existing_profile(tmp_path):
    with pytest.raises(FileExistsError):
        exercise(tmp_path, FIXTURE)


def test_writer_refuses_other_database(tmp_path, monkeypatch):
    monkeypatch.setenv("FPDB_CANDIDATE_RECOVERY_ROOT", str(tmp_path / "probe"))
    with pytest.raises(ValueError):
        _writer(tmp_path / "other.sqlite3", tmp_path / "writer-ready")
    assert not (tmp_path / "other.sqlite3").exists()


def test_interruption_and_restore_checks_detect_uncommitted_and_retained_rows(tmp_path):
    path = tmp_path / "probe.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            connection.execute("CREATE TABLE acceptance_interrupt_probe (value INTEGER)")
    _check_interrupt(path, restored=False)
    with pytest.raises(AssertionError, match="restore left"):
        _check_interrupt(path, restored=True)
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            connection.execute("INSERT INTO acceptance_interrupt_probe VALUES (1)")
    with pytest.raises(AssertionError, match="not rolled back"):
        _check_interrupt(path, restored=False)
