"""The database-integration job in ci.yml runs every live-database test there is.

A test gated on ``FPDB_TEST_DATABASES`` is skipped wherever that variable is not
set, which is everywhere but in that job, and the job names its files one by one.
A file left out of the list is therefore skipped on all three systems without
anything turning red: five files, twelve tests, had gone unrun that way.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
GATE = re.compile(r"FPDB_TEST_DATABASES|\b_enabled_backends\b")


def _job() -> str:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    start = workflow.index("\n  database-integration:\n")
    return workflow[start : workflow.index("\n  release:\n", start)]


def _gated_test_files() -> set[str]:
    return {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests").rglob("test_*.py")
        if path != Path(__file__).resolve() and GATE.search(path.read_text(encoding="utf-8"))
    }


def test_every_live_database_test_file_runs_in_the_job() -> None:
    gated = _gated_test_files()
    named = set(re.findall(r"^ +(tests/\S+?\.py)(?:::\S+)?$", _job(), re.MULTILINE))

    assert "tests/test_database_backend_integration.py" in gated, "the gate pattern no longer finds anything"
    assert not gated - named, "add these to the database-integration job in ci.yml"


def test_the_job_asks_for_both_backends_everywhere() -> None:
    job = _job()

    assert job.count("FPDB_TEST_DATABASES: postgresql,mysql\n") == job.count("python -m pytest")
