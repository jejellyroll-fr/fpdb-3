"""Interrupted journal replacement must preserve previously tracked copies."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import staging

ROOT = Path(__file__).resolve().parents[1]


def test_failed_journal_replacement_preserves_prior_entries(tmp_path, monkeypatch):
    stage = tmp_path / "stage"
    stage.mkdir()
    target = tmp_path / "output"
    first = staging.make_partial_dir(stage, target)
    (first / "masked.txt").write_bytes(b"synthetic")
    journal = stage / staging._JOURNAL
    before = journal.read_bytes()

    def fail_replace(*_args):
        raise OSError("synthetic disk failure")

    with monkeypatch.context() as patch:
        patch.setattr(staging.os, "replace", fail_replace)
        with pytest.raises(OSError, match="synthetic disk failure"):
            staging.make_partial_dir(stage, target)
    assert journal.read_bytes() == before
    assert list(tmp_path.glob(staging.PARTIAL_PREFIX + "partial-*")) == [first]
    assert not list(stage.glob(staging._JOURNAL + "-*"))
    second = staging.make_partial_dir(stage, target)
    assert staging.clear_partials(stage)
    assert not first.exists() and not second.exists()


def test_concurrent_journal_updates_keep_all_entries(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    paths = [tmp_path / f"{staging.PARTIAL_PREFIX}test-{i}" for i in range(12)]
    for path in paths:
        path.mkdir()
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(lambda path: staging.journal(stage, path), paths))
    assert staging.clear_partials(stage)
    assert not any(path.exists() for path in paths)


def test_process_death_before_replace_preserves_cleanup_records(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    first = staging.make_partial_dir(stage, tmp_path / "output")
    (first / "masked.txt").write_bytes(b"synthetic")
    journal = stage / staging._JOURNAL
    before = journal.read_bytes()
    script = """
import os, sys
from pathlib import Path
from fpdb_3_legacy.hh_batch import staging
staging.os.replace = lambda *_args: os._exit(77)
staging.journal(Path(sys.argv[1]), Path(sys.argv[2]))
"""
    result = subprocess.run(  # nosec B603  # nosemgrep - fixed script, no shell
        [sys.executable, "-c", script, str(stage), str(first)], cwd=ROOT, timeout=30, check=False
    )
    assert result.returncode == 77
    assert journal.read_bytes() == before
    assert staging.clear_partials(stage)
    assert not first.exists()
