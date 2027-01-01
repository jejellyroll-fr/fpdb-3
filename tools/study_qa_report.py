"""Pytest plugin that records Study Explorer test outcomes for each scale."""

import json
import os
from pathlib import Path

_results = {}


def pytest_sessionstart(session):
    _results.clear()


def pytest_runtest_logreport(report):
    row = _results.setdefault(report.nodeid, {"nodeid": report.nodeid, "outcome": "passed"})
    if report.failed:
        row["outcome"] = "failed"
    elif report.skipped and row["outcome"] != "failed":
        row["outcome"] = "skipped"
        row["skip_reason"] = str(report.longrepr[-1]) if isinstance(report.longrepr, tuple) else "skipped"


def pytest_sessionfinish(session, exitstatus):
    if not (destination := os.environ.get("FPDB_STUDY_QA_RESULTS")):
        return
    rows = sorted(_results.values(), key=lambda row: row["nodeid"])
    controls = {row["nodeid"]: row["outcome"] for row in rows
                if "detects_stale_theme" in row["nodeid"] or "detects_clipping" in row["nodeid"]}
    report = {
        "qt_scale_factor": os.environ.get("QT_SCALE_FACTOR", "1"),
        "revision": os.environ.get("FPDB_STUDY_QA_REVISION", "unrecorded"),
        "exitstatus": int(exitstatus),
        "counts": {outcome: sum(row["outcome"] == outcome for row in rows)
                   for outcome in ("passed", "failed", "skipped")},
        "negative_controls": controls,
        "tests": rows,
    }
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
