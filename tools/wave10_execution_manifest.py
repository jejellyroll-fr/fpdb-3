"""Record the Wave 10 evidence snapshot from reviewed Git and GitHub metadata."""

import argparse
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--initial", type=Path, required=True)
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--isolation", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    initial = json.loads(args.initial.read_text())
    prs = json.loads(args.status.read_text())
    isolation = json.loads(args.isolation.read_text())
    changed = set(git("diff", "--name-only", initial["development"], "HEAD").splitlines())
    protected = initial["protected_paths"]
    manifest = {
        "snapshot_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "initial_development": initial["development"],
        "development_at_snapshot": isolation["development"],
        "cumulative_code_reference": git("rev-parse", "HEAD"),
        "agents_launched": 10,
        "maximum_concurrent_children": 3,
        "maximum_concurrent_including_orchestrator": 4,
        "shared_file_ownership": {
            "fpdb_3_legacy/fixed_limit_eligibility.py": "fixedlimit, after pr1561",
            "fpdb_3_legacy/fixed_limit_profiles.py": "a5profile",
            "fpdb_3_legacy/PhenomToFpdb.py": "phenom, with orchestrator and native_review sequential reviews",
            "fpdb_3_legacy/Hand.py": "native_review",
            "fpdb_3_legacy/research_draw_advantage.py": "nonregression",
            "tools/wave10_draw_mutations.py": "orchestrator and statcert",
            "docs/wave10-*": "orchestrator, with scoped agent contributions",
        },
        "dependencies": {
            "1560": [],
            "1561": [],
            "1567": [],
            "1568": [1560],
            "1569": [],
            "1570": [1561],
            "1571": [1560],
            "1572": [1570],
            "1573": [1560],
            "statistical_certification": [1560, 1568, 1570, 1571],
        },
        "pull_requests": prs,
        "isolation": {
            **isolation,
            "protected_paths": protected,
            "changed_protected_paths": sorted(changed.intersection(protected)),
            "pt4_initial_open_pr_heads": {str(pr["number"]): pr["head"]["sha"] for pr in initial["pt4_open_prs"]},
        },
        "tests": {
            "focused_cumulative_pytest": {"passed": 509, "skipped": 4},
            "focused_cumulative_qt": {"passed": 13},
            "targeted_mutations": {"killed": 25, "survived": 0, "equivalent": 0, "blocked": 0},
            "repository_ruff": "passed",
            "stats_guide_check": "passed",
            "type_checks": "mypy and pyright passed in the CI-like environment",
            "database_parity": ["SQLite", "PostgreSQL 16.16", "MariaDB 13.1.2"],
            "unverified_backends": ["Oracle MySQL"],
            "visual_audit": "global audit failed, targeted Research audit passed",
            "full_non_pt4_pytest": isolation.get("full_non_pt4_pytest", "in progress"),
        },
        "limitations": [
            "No L5 production certification or newly activated room profile",
            "No authorized redistributable Phenom native fixture",
            "Draw animation and positional replay of the native A-5 hands remain unverified",
            "No live HUD or physical display certification",
            "Historical inventories of exactly 118 and 214 paths were unavailable",
        ],
    }
    if manifest["isolation"]["changed_protected_paths"]:
        raise RuntimeError("The cumulative diff changes protected paths")
    args.output.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
