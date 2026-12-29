"""Run the existing #969 database load model inside the pinned Windows candidate."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

if __package__:
    from tools import sqlite_endurance as endurance
else:
    import sqlite_endurance as endurance


def run_endurance(config=None):
    """Return only shareable checks and measurements from the synthetic load."""
    if config is None:
        config = endurance.Config(tables=24, hands_per_hour=80, speedup=300, duration=10,
                                  prefill_hands=100_000, burst_every=2, backup_every=3)
    began = time.perf_counter()
    report = endurance.execute(config)
    checks = report["checks"]
    passed = (report["verdict"]["correct"] and report["submitted_hands"] > 0
              and report["backups"]["count"] > 0 and (report["batch_size"]["max"] or 0) > 1)
    return {"status": "passed" if passed else "failed", "tables": config.tables,
            "prefill_hands": config.prefill_hands, "submitted_hands": report["submitted_hands"],
            "backup_count": report["backups"]["count"], "error_count": len(report["errors"]),
            "checks": {key: checks[key] for key in ("no_hand_lost", "no_hand_duplicated", "players_consistent",
                                                    "cache_consistent", "integrity_check")},
            "sqlite_version": report["runtime"]["sqlite_version"],
            "import_p95_s": report["import_latency_s"]["p95"], "hud_p95_s": report["hud_latency_s"]["p95"],
            "elapsed_s": round(time.perf_counter() - began, 3)}


def main():
    result_path = Path(os.environ["FPDB_CANDIDATE_ENDURANCE_RESULT"])
    try:
        result = run_endurance()
    except Exception as error:
        result = {"status": "failed", "error_type": type(error).__name__}
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
