"""Score locally recorded first-use attempts. No telemetry or filesystem scanning."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

TARGETS = {"install": 120, "launch": 15, "import": 180, "hud": 300, "replay": 300}
ROUTES = {"hud", "replay"}


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def validate_header(row):
    if not integer(row.get("version")) or row["version"] != 1 or row.get("route") not in ROUTES:
        raise ValueError("Unsupported version or route")
    for key in ("attempt_id", "os", "build"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"Missing {key}")
    if row.get("status") not in ("complete", "failed", "interrupted"):
        raise ValueError("Invalid status")


def validate_times(row):
    times = row.get("seconds", {})
    if not isinstance(times, dict) or set(times) - set(TARGETS):
        raise ValueError("Invalid milestones")
    route = row["route"]
    if times.get("replay" if route == "hud" else "hud") is not None:
        raise ValueError("Unexpected route milestone")
    previous = 0
    for stage in TARGETS:
        value = times.get(stage)
        if value is not None:
            if not number(value) or value < previous:
                raise ValueError("Invalid or decreasing cumulative time")
            previous = value
    wait = row.get("external_wait_seconds", 0)
    if not number(wait) or wait and (route != "hud" or times.get("hud") is None or wait > times["hud"]):
        raise ValueError("Invalid external wait")
    launch_start = row.get("launch_start_seconds")
    validate_launch_start(times, launch_start)
    return times, wait, launch_start


def validate_launch_start(times, launch_start):
    if launch_start is not None:
        if not number(launch_start):
            raise ValueError("Invalid launch start")
        if times.get("install") is not None and launch_start < times["install"]:
            raise ValueError("Invalid launch start")
        if times.get("launch") is not None and launch_start > times["launch"]:
            raise ValueError("Invalid launch start")


def validate_evidence(row):
    identity = row.get("identity", {})
    if not isinstance(identity, dict) or any(not isinstance(v, bool) for v in identity.values()):
        raise ValueError("Invalid identity evidence")
    layouts = row.get("layouts", {})
    if not isinstance(layouts, dict):
        raise ValueError("Invalid layout evidence")
    eligible, resolved = layouts.get("eligible"), layouts.get("resolved")
    if layouts and (not integer(eligible) or not integer(resolved) or not 0 <= resolved <= eligible):
        raise ValueError("Invalid layout counts")
    return identity, eligible, resolved


def score_milestone(stage, elapsed, identity, wait, launch_start, os_name):
    checks = {
        "import": ("hero", "hands"),
        "hud": ("hero", "hands", "table"),
        "replay": ("hero", "hands", "replay"),
    }.get(stage, ())
    if any(identity.get(key) is False for key in checks):
        state = "failed"
    elif elapsed is None or stage == "launch" and launch_start is None or any(key not in identity for key in checks):
        state = "unverified"
    else:
        adjusted = elapsed - (wait if stage == "hud" else launch_start if stage == "launch" else 0)
        state = (
            "measured"
            if stage == "install" and os_name != "Windows"
            else ("met" if adjusted < TARGETS[stage] else "missed")
        )
    duration = (
        elapsed - launch_start if stage == "launch" and elapsed is not None and launch_start is not None else elapsed
    )
    return {"state": state, "seconds": duration, "cumulative_seconds": elapsed}


def score_attempt(row):
    """Return one observation per applicable milestone; missing evidence stays unverified."""
    validate_header(row)
    times, wait, launch_start = validate_times(row)
    identity, eligible, resolved = validate_evidence(row)
    observations = {
        stage: score_milestone(stage, times.get(stage), identity, wait, launch_start, row["os"])
        for stage in ("install", "launch", "import", row["route"])
    }
    observations["layouts"] = {
        "state": "unverified" if not eligible else ("met" if resolved / eligible >= 0.95 else "missed"),
        "eligible": eligible,
        "resolved": resolved,
    }
    return observations


def report(rows):
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        observations = score_attempt(row)
        if row["attempt_id"] in seen:
            raise ValueError("Duplicate attempt_id")
        seen.add(row["attempt_id"])
        for stage, observation in observations.items():
            groups[(row["os"], row["build"], row["route"], stage)].append(
                {**observation, "attempt_status": row["status"]}
            )
    result = []
    for (os_name, build, route, stage), values in sorted(groups.items()):
        durations = [
            v["seconds"] for v in values if v["state"] in ("met", "missed", "measured") and v.get("seconds") is not None
        ]
        result.append(
            {
                "os": os_name,
                "build": build,
                "route": route,
                "milestone": stage,
                "attempts": len(values),
                "attempt_statuses": {
                    status: sum(v["attempt_status"] == status for v in values)
                    for status in ("complete", "failed", "interrupted")
                },
                "states": {
                    state: sum(v["state"] == state for v in values)
                    for state in ("met", "missed", "measured", "failed", "unverified")
                },
                "median_seconds": statistics.median(durations) if durations else None,
                "range_seconds": [min(durations), max(durations)] if durations else None,
            }
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attempts", type=Path, help="Local JSONL file")
    args = parser.parse_args()
    try:
        rows = [json.loads(line) for line in args.attempts.read_text(encoding="utf-8").splitlines() if line.strip()]
        print(json.dumps(report(rows), indent=2))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"Invalid evidence: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
