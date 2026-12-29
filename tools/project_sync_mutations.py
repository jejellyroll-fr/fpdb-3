#!/usr/bin/env python3
"""Run targeted offline mutation checks against the project sync tests."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "tools/project_sync.py").read_text()
MUTANTS = {
    "reopened": (
        '        "À certifier",\n        "Terminé",',
        '        "À certifier",',
    ),
    "stale_candidate": (
        'if (facts.get("active") or facts.get("partial")) and (values.get("Clôture candidate") or values.get("Certification") == "validée"):',
        'if False and facts.get("active") and values.get("Clôture candidate"):',
    ),
    "partial_delivery": (
        'and not active and not facts.get("partial"):',
        'and not active:',
    ),
    "failed_ci": (
        'and facts.get("ci") == "verte":',
        'and True:',
    ),
    "mention": (
        'c, v = item["content"], item["values"]',
        'c, v = item["content"], item["values"]\n    if facts.get("mentions"): return [("Phase", "En cours", "mention")]',
    ),
    "intermediate": (
        'if comparison["status"] != "identical":',
        'if comparison["status"] not in ("ahead", "identical"):',
    ),
    "cancelled": ('return "annulée"', 'return "verte"'),
    "parent": ('values.get("Nature") in ("épic", "parent", "feuille de route")', "False"),
    "manual": ("if digest(current) != digest(baseline):", "if False:"),
    "idempotence": ('v.get("Phase") != "Terminé"', "True"),
    "status": (
        'return [("Phase", "Terminé", "Issue fermée comme terminée")]',
        'return [("Status", "Done", "Issue fermée comme terminée")]',
    ),
}


def main():
    pytest = shutil.which("pytest")
    if not pytest:
        raise SystemExit("pytest unavailable")
    survivors = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "project_sync.py"
        for name, (old, new) in MUTANTS.items():
            if old not in SOURCE:
                raise SystemExit(f"Mutation anchor missing: {name}")
            mutated = SOURCE.replace(old, new)
            if name == "manual":
                # Remove both concurrency guards to simulate an unsafe writer.
                mutated = mutated.replace(" or (expected and digest(current) != digest(expected))", "")
            path.write_text(mutated)
            result = subprocess.run(
                [pytest, "-o", "addopts=", "-q", str(ROOT / "tests/test_project_sync.py"),
                 str(ROOT / "tests/test_counter_sync.py")],
                env={**os.environ, "PROJECT_SYNC_MODULE": str(path)},
                capture_output=True,
                text=True,
            )
            if result.returncode not in (0, 1):
                raise SystemExit(result.stdout + result.stderr)
            print(name, "survived" if result.returncode == 0 else "killed")
            if result.returncode == 0:
                survivors.append(name)
    return bool(survivors)


if __name__ == "__main__":
    sys.exit(main())
