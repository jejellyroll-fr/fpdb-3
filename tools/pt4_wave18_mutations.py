"""Run explicit Wave 18 mutation probes against a disposable Git archive.

Run from a committed candidate with its Python dependencies installed. No live
database or private fixture is used. Each mutant replaces one unique source
fragment and runs the named tests. Failures are distinguished from errors.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Mutation:
    id: str
    file: str
    before: str
    after: str
    tests: str
    description: str
    extra_before: str = ""
    extra_after: str = ""


ORACLE = "tools/pt4_betting_oracle.py"
FOUR = "tools/pt4_fourbet_certification.py"
REVIEW = "tools/pt4_residual_review.py"
FOLD = "tools/pt4_fold_threebet_support.py"
BOUND = "tests/test_pt4_wave18_mutation_boundaries.py"
OT = "tests/test_pt4_betting_oracle.py"
FT = "tests/test_pt4_fourbet_certification.py"
RT = "tests/test_pt4_residual_review.py"
JT = "tests/test_pt4_join_validation.py"
DT = "tests/test_pt4_differential_audit.py"
LT = "tests/test_pt4_top20_live.py"
FTS = "tests/test_pt4_fold_threebet_support.py"
MUTATIONS = (
    Mutation(
        "M01",
        ORACLE,
        "other.live + other.remaining > current_bet",
        "other.live + other.remaining >= current_bet",
        BOUND,
        "Responder capacity boundary",
    ),
    Mutation(
        "M02",
        ORACLE,
        "reopened and responsive and maximum > current_bet",
        "reopened and responsive and maximum >= current_bet",
        OT,
        "Stack equal to call",
    ),
    Mutation(
        "M03",
        ORACLE,
        "if increase >= last_full_raise:",
        "if increase > ZERO:",
        OT,
        "Short raise replaces full increment",
    ),
    Mutation(
        "M04",
        ORACLE,
        "reopened = player.last_acted_bet is None or current_bet - player.last_acted_bet >= player.last_required_raise",
        "reopened = True",
        OT,
        "Unconditional reopening",
    ),
    Mutation("M05", ORACLE, "short = allowed and not full", "short = False", OT, "Suppress short all-in"),
    Mutation(
        "M06",
        ORACLE,
        "player.last_acted_bet = current_bet",
        "player.last_acted_bet = None",
        OT,
        "Forget previous decision",
    ),
    Mutation("M07", ORACLE, "current_bet - player.live", "current_bet", OT, "Ignore existing contribution"),
    Mutation(
        "M08",
        ORACLE,
        "active and reopened and responsive and maximum",
        "active and reopened and maximum",
        OT,
        "Ignore responsive opponent",
    ),
    Mutation(
        "M09",
        ORACLE,
        "target = _money(action.amount)",
        "target = _money(action.amount) + player.live",
        BOUND,
        "Confuse raise-to and raise-by",
    ),
    Mutation(
        "M10",
        FOUR,
        "if True in values:",
        "if values.count(True) == 1:",
        FT,
        "Fail to union overlapping direct and cold",
    ),
    Mutation(
        "M11",
        FOUR,
        "for layer in RaiseLayer)",
        "for layer in RaiseLayer if layer != RaiseLayer.FIVE)",
        BOUND,
        "Omit 5Bet",
    ),
    Mutation(
        "M12",
        FOUR,
        "for layer in RaiseLayer)",
        "for layer in RaiseLayer if layer != RaiseLayer.SIX)",
        BOUND,
        "Omit 6Bet",
    ),
    Mutation(
        "M13",
        FOUR,
        'identity if grain == "decision" else',
        "identity if True else",
        FT,
        "Count decisions as player-hand rows",
    ),
    Mutation(
        "M14",
        FOUR,
        "return None if None in values or not values else False",
        "return False",
        FT,
        "Convert unknown to false",
    ),
    Mutation(
        "M15",
        "tools/pt4_differential_audit.py",
        'return "VERIFIED_MATCH" if left == right else "UNRESOLVED"',
        'return "VERIFIED_MATCH" if round(left / 100, 1) == round(right / 100, 1) else "UNRESOLVED"',
        DT,
        "Accept rounded counter equality",
    ),
    Mutation(
        "M16",
        "tools/pt4_top20_live.py",
        '{"8": "BB", "9": "SB", "0": "BTN"}',
        '{"8": "SB", "9": "BB", "0": "BTN"}',
        BOUND,
        "Swap blind positions",
    ),
    Mutation(
        "M17",
        "tools/pt4_join_validation.py",
        "counts.duplicate_destination_key_count > 0,",
        "False,",
        JT,
        "Ignore duplicate join destination",
    ),
    Mutation(
        "M18",
        "tools/pt4_join_validation.py",
        "counts.unmatched_nonnull_source_rows != contract.expected_unmatched_nonnull,",
        "False,",
        JT,
        "Ignore orphan source",
    ),
    Mutation("M19", REVIEW, "if not alignment_verified:", "if False:", RT, "Certify unknown alignment"),
    Mutation(
        "M20",
        FOUR,
        "oracle = independent.get(key, missing)",
        "oracle = native_flags",
        FT,
        "Substitute native for independent evidence",
    ),
    Mutation(
        "M21",
        FOLD,
        "chance = int(opportunity is True)",
        "chance = int(opportunity is True and four_bet_opportunity)",
        BOUND,
        "Require a four-bet opportunity for folding to a three-bet",
        "def project_leaves(action: str | None, opportunity: bool | None) -> FoldProjection:",
        "def project_leaves(action: str | None, opportunity: bool | None, four_bet_opportunity: bool = False) -> FoldProjection:",
    ),
    Mutation(
        "M22",
        FOUR,
        "native = _union(row.native for row in group)",
        "native = _union(row.native for row in group[:1])",
        BOUND,
        "Omit intermediate decisions",
    ),
    Mutation(
        "M23",
        REVIEW,
        "if not source_verified or decision is None:",
        "if decision is None:",
        BOUND,
        "Accept unverified source",
    ),
    Mutation(
        "M24",
        "tools/pt4_top20_live.py",
        "if any(set(counters) != expected for counters in projection.player_hand_counters.values()):",
        "if False:",
        LT,
        "Accept mismatched native cohort",
    ),
)


def _test_environment(root: Path) -> dict[str, str]:
    # Do not forward database credentials, pytest options or import overrides.
    keys = ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env.update(
        HOME=str(root), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1", QT_QPA_PLATFORM="offscreen"
    )
    return env


def run_tests(root: Path, test: str, xml: Path) -> str:
    env = _test_environment(root)
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--disable-warnings",
            f"--junitxml={xml}",
            *test.split(),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if not xml.exists():
        return "ERROR"
    tree = ET.parse(xml)
    suites = tree.findall(".//testsuite")
    failures = sum(int(s.get("failures", "0")) for s in suites)
    errors = sum(int(s.get("errors", "0")) for s in suites)
    xml.unlink()
    if errors or result.returncode not in (0, 1):
        return "ERROR"
    if result.returncode == 1 and failures:
        return "KILLED"
    return "SURVIVED" if result.returncode == 0 else "ERROR"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args()
    archive = subprocess.run(["git", "-C", str(args.repo), "archive", "HEAD"], capture_output=True, check=True).stdout
    results = []
    with tempfile.TemporaryDirectory(prefix="fpdb-mutations-") as temp:
        root = Path(temp)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(root, filter="data")
        for mutation in MUTATIONS:
            path = root / mutation.file
            original = path.read_text()
            xml = root / "mutation-results.xml"
            try:
                baseline = run_tests(root, mutation.tests, xml)
                if (
                    baseline != "SURVIVED"
                    or original.count(mutation.before) != 1
                    or (mutation.extra_before and original.count(mutation.extra_before) != 1)
                ):
                    status = "ERROR"
                else:
                    mutated = original.replace(mutation.before, mutation.after, 1)
                    if mutation.extra_before:
                        mutated = mutated.replace(mutation.extra_before, mutation.extra_after, 1)
                    path.write_text(mutated)
                    status = run_tests(root, mutation.tests, xml)
            except (OSError, subprocess.SubprocessError, ET.ParseError):
                status = "ERROR"
            finally:
                path.write_text(original)
                xml.unlink(missing_ok=True)
            results.append(
                {
                    "id": mutation.id,
                    "status": status,
                    "description": mutation.description,
                    "file": mutation.file,
                    "tests": mutation.tests,
                }
            )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
