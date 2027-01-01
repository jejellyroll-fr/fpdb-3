"""Verify the Qt selection and calendar/HUD contracts in disposable copies.

Run from the repository root with the test dependencies installed. No mutation
is written to the checkout. The optional JSON output must be a new file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404  # isolated pytest subprocesses
import sys
import tempfile
from pathlib import Path

KEYBOARD = "tests/qt/test_first_run_setup_keyboard_2055.py"
TABLE = "tests/test_hud_multitable_2056.py"
SETUP = "tests/test_first_run_setup_2055.py"
PERIOD = "tests/test_period_results.py"
REPLAY = "tests/test_replay_hud_reader.py"
CONTRACTS = "tests/test_post_merge_calendar_hud.py"
PRODUCTION = "fpdb_3_legacy/"
SELECTION = [
    KEYBOARD, TABLE, SETUP, "tests/test_first_run_integration_2055.py",
    "tests/test_historical_fx_2059.py", "tests/test_historical_fx_dialog_2059.py",
]
CALENDAR = [PERIOD, REPLAY, CONTRACTS]

# Each edit must match exactly once. The last field identifies the assertion
# or collection boundary expected to detect the change.
MUTATIONS = {
    "A01": (KEYBOARD, "pytestmark = pytest.mark.qt", "", "qtbot"),
    "A02": (TABLE, "pytestmark = pytest.mark.qt", "", "qapp"),
    "A03": (TABLE, "pytestmark = pytest.mark.qt", "pytestmark = [pytest.mark.qt, pytest.mark.perf]", TABLE),
    "A04": (KEYBOARD, "def test_cancel_leaves_profile_unchanged_and_defer_is_resumable(",
            "@pytest.mark.skip(reason='synthetic mutation')\ndef test_cancel_leaves_profile_unchanged_and_defer_is_resumable(",
            "test_cancel_leaves_profile_unchanged_and_defer_is_resumable"),
    "A05": (SETUP, "def test_new_profile_and_deferred_resume(",
            "import pytest\n\npytestmark = pytest.mark.qt\n\n\ndef test_new_profile_and_deferred_resume(", SETUP),
    "A06": (KEYBOARD, "def test_cancel_leaves_profile_unchanged_and_defer_is_resumable(",
            "def test_cancel_renamed_and_defer_is_resumable(", "test_cancel_leaves_profile_unchanged_and_defer_is_resumable"),
    "B01": (PERIOD, "def rate_rows(new_york):\n    assert new_york is None and hud_day.local_offset is _new_york", "def rate_rows():", "test_rate_scenario_uses_new_york_and_noon_rows"),
    "B02": (PERIOD, "datetime(2026, 1, 1, 12), 10, 10, False, 10",
            "datetime(2026, 1, 1), 10, 10, False, 10", "test_rate_scenario_uses_new_york_and_noon_rows"),
    "B03": (REPLAY, "datetime(2026, 6, 1, tzinfo=UTC).timestamp()",
            "datetime(2026, 6, 1).timestamp()", "test_session_scenario_consumes_explicit_utc_instants"),
    "B04": (REPLAY, "datetime(2026, 5, 1, 14, 10, tzinfo=UTC).timestamp()",
            "datetime(2026, 5, 1, 14, 15, tzinfo=UTC).timestamp()", "test_session_scenario_consumes_explicit_utc_instants"),
    "B05": (REPLAY, "datetime(2026, 5, 1, 14, 10, tzinfo=UTC).timestamp()",
            "datetime(2026, 5, 1, 14, 10).timestamp()", "test_session_scenario_consumes_explicit_utc_instants"),
    "B06": (REPLAY, "datetime(2026, 5, 1, 14, 10, tzinfo=UTC).timestamp()",
            "datetime(2026, 5, 1, 12, 10, tzinfo=UTC).timestamp()", "test_session_scenario_consumes_explicit_utc_instants"),
    "P01": (PRODUCTION + "period_results.py", "self.pfr / self.pfr_opportunities * 100",
            "self.pfr / self.vpip_opportunities * 100", "test_t02_local_year_and_opportunity_rates"),
    "P02": (PRODUCTION + "period_results.py", "100 if self.vpip_opportunities else None",
            "100 if self.vpip_opportunities else 0", "test_t02_local_year_and_opportunity_rates"),
    "P03": (PRODUCTION + "period_results.py", "hud_day.local_offset(utc) - timedelta(hours=day_start)",
            "hud_day.local_offset(utc)", "test_t06_fractional_day_start_boundaries"),
    "P04": (PRODUCTION + "session_guard.py", "now - last.end_timestamp > SESSION_GAP_SECONDS",
            "now - last.end_timestamp >= SESSION_GAP_SECONDS", "test_t03_session_guard_strict_boundary"),
    "P05": (PRODUCTION + "replay_hud_reader.py",
            'return _("the session in progress could not be checked ({error})").format(error=exc)',
            'return ""', "test_t03_session_guard_strict_boundary"),
    "P06": (PRODUCTION + "session_analytics.py", "SESSION_GAP_SECONDS = 30 * 60",
            "SESSION_GAP_SECONDS = 3600", "test_t03_session_guard_strict_boundary"),
    "P07": (PRODUCTION + "period_results.py", "100 if self.pfr_opportunities else None",
            "100 if self.pfr_opportunities else 0", "test_t02_local_year_and_opportunity_rates"),
    "P08": (PRODUCTION + "period_results.py", "timedelta(hours=day_start)",
            "timedelta(hours=int(day_start))", "test_t06_fractional_day_start_boundaries"),
}


# Pytest loads this module as a plugin in each child process.
def pytest_collection_finish(session):
    session._post_merge_ids = [item.nodeid for item in session.items]


def pytest_runtest_logreport(report):
    if not os.environ.get("FPDB_POST_MERGE_REPORT"):
        return
    with open(os.environ["FPDB_POST_MERGE_REPORT"] + ".events", "a", encoding="utf-8") as stream:
        stream.write(json.dumps({
            "id": report.nodeid, "phase": report.when, "outcome": report.outcome,
            "detail": str(report.longrepr) if report.failed else "",
            "xfail": bool(getattr(report, "wasxfail", False)),
        }) + "\n")


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get("FPDB_POST_MERGE_REPORT")
    if path:
        Path(path).write_text(json.dumps({
            "ids": getattr(session, "_post_merge_ids", []), "exit": int(exitstatus),
            "collection_errors": session.testsfailed if int(exitstatus) == 2 else 0,
        }), encoding="utf-8")


def run_pytest(root, scratch, name, args):
    report = scratch / (name + ".json")
    env = dict(os.environ, TZ="America/Los_Angeles", QT_QPA_PLATFORM="offscreen",
               PYTHONPATH=str(root), FPDB_POST_MERGE_REPORT=str(report),
               PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTEST_ADDOPTS", None)
    command = [sys.executable, "-m", "pytest", "-p", "tools.verify_post_merge_2542_2543",
               "-o", "addopts=", "--strict-markers", "-q", "--tb=short", *args]
    try:
        proc = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True,  # nosemgrep
                              timeout=180, check=False)  # noqa: S603  # nosec B603  # nosemgrep  # fixed pytest executable
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{name}: timeout") from exc
    if not report.exists():
        raise RuntimeError(f"{name}: pytest did not write a report: {proc.stderr[-1000:]}")
    data = json.loads(report.read_text(encoding="utf-8"))
    events = Path(str(report) + ".events")
    data["events"] = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()] if events.exists() else []
    if proc.returncode != data["exit"] or data["collection_errors"] or not data["ids"]:
        raise RuntimeError(f"{name}: invalid collection or exit {proc.returncode}: {proc.stdout[-1000:]}")
    return data


def select(root, scratch, label):
    return [
        run_pytest(root, scratch, label + "-plain", ["-p", "no:pytest-qt", "-m", "not qt and not perf", *SELECTION]),
        run_pytest(root, scratch, label + "-qt", ["-m", "qt and not perf", *SELECTION]),
    ]


def failures(data):
    return [e for e in data["events"] if e["outcome"] == "failed"]


def states(data):
    return {e["id"]: e["outcome"] for e in data["events"]
            if e["phase"] == "call" or e["outcome"] == "skipped"}


def healthy(data):
    return data["exit"] == 0 and not failures(data) and all(v == "passed" for v in states(data).values()) and len(states(data)) == len(data["ids"])


def check_selection_baseline(pair):
    return all(healthy(d) for d in pair) and [len(d["ids"]) for d in pair] == [24, 8] and len(set(pair[0]["ids"] + pair[1]["ids"])) == 32


def check_mutant(mid, baseline, observed, target):
    if mid.startswith("A"):
        plain, qt = observed
        if mid in ("A01", "A02"):
            expected = [n for n in plain["ids"] if (KEYBOARD if mid == "A01" else TABLE) in n]
            err = failures(plain)
            return (plain["exit"] == 1 and len(expected) == (3 if mid == "A01" else 1)
                    and {e["id"] for e in err} == set(expected)
                    and all(f"fixture '{target}' not found" in e["detail"] for e in err))
        if mid == "A04":
            return (all(d["exit"] == 0 and d["ids"] == b["ids"] for d, b in zip(observed, baseline))
                    and any(target in n and state == "skipped" for n, state in states(qt).items()))
        if mid == "A06":
            before = set(baseline[1]["ids"])
            after = set(qt["ids"])
            return (all(d["exit"] == 0 for d in observed) and len(before) == len(after)
                    and len(before - after) == len(after - before) == 1
                    and target in next(iter(before - after))
                    and "test_cancel_renamed_and_defer_is_resumable" in next(iter(after - before)))
        moved = set(baseline[1]["ids"]) - set(qt["ids"])
        if mid == "A03":
            return all(d["exit"] == 0 for d in observed) and len(moved) == 1 and target in next(iter(moved)) and not any(target in n for n in plain["ids"])
        return (all(d["exit"] == 0 for d in observed)
                and any(target in n for n in set(qt["ids"]) - set(baseline[1]["ids"]))
                and not any(target in n for n in plain["ids"]))
    data = observed[0]
    errors = failures(data)
    return (data["exit"] == 1 and data["ids"] == baseline[0]["ids"] and bool(errors)
            and all(e["phase"] == "call" and not e["xfail"]
                    and re.search(r"^E\s+(assert |AssertionError)", e["detail"], re.MULTILINE) for e in errors)
            and any(target in e["id"] for e in errors)
            and all(e["outcome"] == "passed" or e["phase"] == "call"
                    for e in data["events"]))


def summarize(data, root):
    return {
        "exit": data["exit"], "ids": data["ids"],
        "events": [{**e, "detail": e["detail"].replace(str(root), "<checkout>")}
                   for e in data["events"] if e["phase"] == "call" or e["outcome"] != "passed"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new JSON evidence file outside the checkout")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    if args.output and (args.output.resolve().is_relative_to(root) or args.output.exists()):
        parser.error("--output must be a new file outside the checkout")
    if os.name != "posix":
        parser.error("the mutation matrix requires POSIX timezone support")
    if not __debug__:
        parser.error("Python must run without -O")
    evidence = {"mutations": {}}
    with tempfile.TemporaryDirectory(prefix="fpdb-post-merge-") as directory:
        scratch = Path(directory)
        before_a = select(root, scratch, "before")
        before_b = run_pytest(root, scratch, "before-calendar", CALENDAR)
        if not check_selection_baseline(before_a) or not healthy(before_b):
            raise RuntimeError("unhealthy baseline")
        evidence["before"] = [summarize(d, root) for d in [*before_a, before_b]]
        for mid, (path, old, new, target) in MUTATIONS.items():
            copy = scratch / "checkout"
            shutil.copytree(root, copy, ignore=shutil.ignore_patterns(
                ".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"))
            try:
                file = copy / path
                source = file.read_text(encoding="utf-8")
                if source.count(old) != 1 or old == new:
                    raise RuntimeError(f"{mid}: injection target is not unique")
                file.write_text(source.replace(old, new, 1), encoding="utf-8")
                if mid.startswith("A"):
                    observed = select(copy, scratch, mid)
                    baseline = before_a
                else:
                    observed = [run_pytest(copy, scratch, mid, CALENDAR)]
                    baseline = [before_b]
                detected = bool(check_mutant(mid, baseline, observed, target))
                evidence["mutations"][mid] = {
                    "detected": detected, "expected": target,
                    "runs": [summarize(d, copy) for d in observed],
                }
                print(f"{mid}: {'detected' if detected else 'INVALID or survived'}", flush=True)
            finally:
                shutil.rmtree(copy)
        after_a = select(root, scratch, "after")
        after_b = run_pytest(root, scratch, "after-calendar", CALENDAR)
        evidence["after"] = [summarize(d, root) for d in [*after_a, after_b]]
        stable = all(healthy(a) and a["ids"] == b["ids"]
                     for a, b in zip([*after_a, after_b], [*before_a, before_b]))
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(evidence, stream, indent=2)
    return 0 if stable and all(m["detected"] for m in evidence["mutations"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
