"""Run bounded recovery preview mutations in disposable subprocesses."""

import json
import os
import subprocess  # nosec B404 - isolated test execution
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = "fpdb_3_legacy.import_recovery_journal"
SNAPSHOT = "fpdb_3_legacy.import_recovery_snapshot"
PROBES = {
    "filename-only": (
        JOURNAL, "if source_digest == record.source_digest and record_digest == record.record_digest:",
        "if True:",
        "tests/test_recovery_preview_evidence_2169.py::test_relocation_rewrite_and_boundaries_survive_restart",
    ),
    "shifted-boundary": (
        JOURNAL, "_read_record(path, record.offset, record.length)",
        "_read_record(path, record.offset + 1, record.length)",
        "tests/test_recovery_preview_evidence_2169.py::test_relocation_rewrite_and_boundaries_survive_restart",
    ),
    "ignored-original-namespace": (
        SNAPSHOT, "decision.id_namespace == namespace", "True",
        "tests/test_recovery_preview_evidence_2169.py::test_tournament_preview_preserves_all_rows_and_rechecks_origin_and_revision",
    ),
    "orphan-tournament-write": (
        SNAPSHOT, "        number = legacy_hand_number(external_id)",
        "        path = self.connection.execute(\"PRAGMA database_list\").fetchone()[2]\n"
        "        with sqlite3.connect(path) as writer:\n"
        "            writer.execute(\"INSERT INTO Tourneys (tourneyTypeId,siteTourneyNo) "
        "SELECT id,999999 FROM TourneyTypes LIMIT 1\")\n"
        "        number = legacy_hand_number(external_id)",
        "tests/test_recovery_preview_evidence_2169.py::test_tournament_preview_preserves_all_rows_and_rechecks_origin_and_revision",
    ),
}

BOOTSTRAP = """
import importlib.abc
import importlib.util
import json
import os
import sys
mapping = json.loads(os.environ["FPDB_RECOVERY_MUTATIONS"])
class Overlay(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname in mapping:
            return importlib.util.spec_from_file_location(fullname, mapping[fullname])
        return None
sys.meta_path.insert(0, Overlay())
import pytest
sys.exit(pytest.main(sys.argv[1:]))
"""


def run(test, mapping):
    env = dict(os.environ, FPDB_RECOVERY_MUTATIONS=json.dumps(mapping), PYTHONDONTWRITEBYTECODE="1",
               QT_QPA_PLATFORM="offscreen")
    return subprocess.run(  # nosec B603 B607 - executable is the resolved interpreter
        ["python", "-c", BOOTSTRAP, "-q", "-o", "addopts=", "-p", "no:cacheprovider",
         "--disable-warnings", test], executable=str(Path(sys.executable).resolve()), cwd=ROOT, env=env, capture_output=True, text=True, timeout=90, check=False,
    )


def main():
    results = {}
    with tempfile.TemporaryDirectory(prefix="fpdb-recovery-mutations-") as directory:
        for name, (module, before, after, test) in PROBES.items():
            source = (ROOT / (module.replace(".", "/") + ".py")).read_text(encoding="utf-8")
            if source.count(before) != 1:
                raise ValueError(f"{name}: mutation anchor must occur once")
            baseline = run(test, {})
            if baseline.returncode:
                raise RuntimeError(f"{name}: baseline failed\n{baseline.stdout}\n{baseline.stderr}")
            overlay = Path(directory) / (name + ".py")
            overlay.write_text(source.replace(before, after), encoding="utf-8")
            mutant = run(test, {module: str(overlay)})
            restored = run(test, {})
            if restored.returncode:
                raise RuntimeError(f"{name}: restored baseline failed\n{restored.stdout}\n{restored.stderr}")
            # Pytest exit 2 or higher means collection or infrastructure failed.
            results[name] = "killed" if mutant.returncode == 1 else "survived" if mutant.returncode == 0 else "blocked"
            print(f"{name}: {results[name]} ({test})", flush=True)
    return 0 if all(value == "killed" for value in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
