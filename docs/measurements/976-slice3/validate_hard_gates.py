"""Independently validate hard gates from final raw measurement JSON."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path("/tmp/fpdb976-final")


def main() -> None:
    output: dict[str, Any] = {}
    for run in ("baseline", "parent", "control", "candidate", "control_repeat"):
        path = ROOT / run / "combined/measurements.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        results = payload["results"]
        paint_statements = 0
        driver_errors = 0
        private_leaks = 0
        metadata_counts: list[int] = []
        for result in results:
            private_leaks += bool(result["private_leaks"])
            metadata = 0
            for group in result["queries"]:
                driver_errors += int(group["errors"])
                if group["phase"] == "paint":
                    paint_statements += int(group["statements"])
                if group["phase"] == "metadata":
                    metadata += int(group["statements"])
            if metadata:
                metadata_counts.append(metadata)
        output[run] = {
            "revision": payload["manifest"]["revision"],
            "repo": payload["manifest"]["repo"],
            "samples": len(results),
            "driver_errors": driver_errors,
            "samples_with_private_leaks": private_leaks,
            "paint_statements": paint_statements,
            "metadata_statements_min": min(metadata_counts) if metadata_counts else 0,
            "metadata_statements_max": max(metadata_counts) if metadata_counts else 0,
            "samples_with_metadata": len(metadata_counts),
        }
    comparison = json.loads((ROOT / "comparison-baseline-candidate/comparison.json").read_text(encoding="utf-8"))
    output["baseline_candidate"] = {
        "hard_gates": comparison["hard_gates"],
        "rows": len(comparison["comparisons"]),
        "compared": sum(row["status"] == "compared" for row in comparison["comparisons"]),
        "candidate_only": sum(row["status"] == "candidate_only" for row in comparison["comparisons"]),
        "baseline_only": sum(row["status"] == "baseline_only" for row in comparison["comparisons"]),
        "id_mismatches": sum(row.get("ids_match") is False for row in comparison["comparisons"]),
        "budget_failures": sum(row.get("budget_pass") is False for row in comparison["comparisons"]),
        "pass": comparison["pass"],
    }
    path = ROOT / "hard-gates-validation.json"
    path.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
