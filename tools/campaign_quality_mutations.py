"""Reconstructed campaign probes. The original audit CSV is required for exact parity.

Run from the repository root with an isolated Python environment. Each probe
changes one unique anchor in a private copy and runs a green/mutant/green cycle.
SQL engine selection applies only to tests that actually use a database.
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess  # nosec B404 - isolated test execution
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from defusedxml import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")


@dataclass(frozen=True)
class Probe:
    ticket: int
    file: str
    before: str
    after: str
    test: str
    invariant: str
    sql: bool = False


RING = "fpdb_3_legacy/ring_stats/controller.py"
STARS = "fpdb_3_legacy/PokerStarsToFpdb.py"
ADMISSION = "fpdb_3_legacy/hand_admission.py"
WINNING = "fpdb_3_legacy/WinningToFpdb.py"
POSITION = (
    "tests/test_position_drilldown_backends_2202.py::test_position_pages_keep_capacity_currency_and_actor_filters"
)
PROJECTION = (
    "tests/test_ring_position_backends_2201.py::test_position_projection_uses_independent_chances_on_every_backend"
)
NAMESPACE = "tests/test_admission_provenance_identity.py::test_batch_admission_requires_matching_source_evidence"
ANTE = "tests/test_winning_p0_settlement.py::test_stud_conflicting_ante_is_rejected"
JP = "tests/test_wpn_jackpot_evidence_1754.py::test_jackpot_fee_must_reconcile[winning/modern_cash.txt-0.02]"
PROBES = {
    "position-denominator": Probe(
        2201,
        RING,
        'entry[f"{metric}_chances"] += int(chances)',
        'entry[f"{metric}_chances"] += hands',
        PROJECTION,
        "independent chances",
        True,
    ),
    "position-projection": Probe(
        2201,
        RING,
        'c = f"cast(hp.{chance} as <signed>integer)"',
        'c = f"cast(hp.{hit} as <signed>integer)"',
        PROJECTION,
        "independent projection",
        True,
    ),
    "position-capacity": Probe(
        2202,
        RING,
        'capacity_filter, currency_filter, f"and ({predicates[subset]})",',
        '"", currency_filter, f"and ({predicates[subset]})",',
        POSITION,
        "capacity scope",
        True,
    ),
    "position-currency": Probe(
        2202,
        RING,
        'capacity_filter, currency_filter, f"and ({predicates[subset]})",',
        'capacity_filter, "", f"and ({predicates[subset]})",',
        POSITION,
        "currency scope",
        True,
    ),
    "room-reset": Probe(
        2163,
        STARS,
        "self.sitename, initial_site_id = self._initial_site_identity",
        "initial_site_id = self.site_id",
        "tests/test_stars_room_boundaries_2163.py::test_failed_hand_resets_previous_room_identity",
        "previous room reset",
    ),
    "source-namespace": Probe(
        2163,
        ADMISSION,
        "return (decision.room, decision.network, decision.id_namespace, decision.kind, decision.reason)",
        "return (decision.room, decision.network, None, decision.kind, decision.reason)",
        NAMESPACE,
        "namespace conflict",
    ),
    "source-conflict": Probe(
        2163,
        ADMISSION,
        "previous_source == source and _compatible(previous, facts)",
        "True and _compatible(previous, facts)",
        NAMESPACE,
        "source conflict",
    ),
    "mpl-owner": Probe(
        2165,
        STARS,
        "self.sitename = room\n            self.site_id = OFFLINE_STARS_SITES[room][0]",
        'self.sitename = "PokerStars.COM"\n            self.site_id = SITE_POKERSTARS_COM',
        "tests/test_explicit_stars_headers_2165.py::test_required_room_dispatch[MPLPoker]",
        "MPL ownership",
    ),
    "suprema-owner": Probe(
        2165,
        "fpdb_3_legacy/offline_stars_rooms.py",
        "return canonical_club_room(name) or _NAMES.get(name.casefold())",
        'return canonical_club_room(name) or ("MPLPoker" if name.casefold() == "supremapoker" else _NAMES.get(name.casefold()))',
        "tests/test_explicit_stars_headers_2165.py::test_required_room_dispatch[SupremaPoker]",
        "Suprema ownership",
    ),
    "converted-source": Probe(
        2165,
        STARS,
        "if declaration and declaration.kind == SourceKind.CONVERTED:",
        "if False:",
        "tests/test_hand_provenance_2164.py::test_converted_source_is_not_silently_written_as_stars",
        "converted sources refused",
    ),
    "ante-amount": Probe(2139, WINNING, "if posted != expected:", "if False:", ANTE, "ante matches header"),
    "ante-duplicate": Probe(2139, WINNING, "if pname in posted_players:", "if False:", ANTE, "duplicate ante refused"),
    "jackpot-ledger": Probe(1754, WINNING, "or ledger != awards + charges", "", JP, "ledger reconciles charges"),
    "jackpot-duplicate": Probe(
        1754,
        WINNING,
        'if len(totals) > 1 or ("JP Fee" in summary and (len(total_lines) != 1 or not totals)):',
        'if "JP Fee" in summary and not totals:',
        "tests/test_wpn_duplicate_summary_1754.py::test_repeated_valid_total_is_rejected",
        "duplicate summary refused",
    ),
}

# The WPN currency fix changes the duplicate-summary guard. Select its
# equivalent anchor when the fix has been integrated.
WPN_DUPLICATE_INTEGRATED = ("len(total_lines) > 1", "False")

EXPECTED_FAILURE = {
    "position-denominator": "comparison failed",
    "position-projection": "At index 0 diff",
    "position-capacity": "Left contains one more item",
    "position-currency": "At index 2 diff",
    "room-reset": "PokerBros",
    "source-namespace": "2 != 1",
    "source-conflict": "2 != 1",
    "mpl-owner": "PokerStars.COM",
    "suprema-owner": "MPLPoker",
    "converted-source": "DID NOT RAISE FpdbParseError",
    "ante-amount": "Expected regex: 'Posted ante conflicts'",
    "ante-duplicate": "Expected regex: 'Duplicate posted ante'",
    "jackpot-ledger": "DID NOT RAISE FpdbHandPartial",
    "jackpot-duplicate": "DID NOT RAISE FpdbHandPartial",
}

# Loaded only in the mutant subprocess. The line trace records that the changed
# source was executed during the test call, excluding collection and setup.
TRACE_PLUGIN = """
import os
from pathlib import Path

target = os.environ.get("PROBE_FILE", "")
line = int(os.environ.get("PROBE_LINE", "0"))
hits = 0

def trace(frame, event, arg):
    global hits
    if event == "line" and frame.f_lineno == line and frame.f_code.co_filename.endswith(target):
        hits += 1
    return trace if frame.f_code.co_filename.endswith(target) else None

import pytest

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    import sys
    sys.settrace(trace)
    try:
        yield
    finally:
        sys.settrace(None)

def pytest_sessionfinish(session, exitstatus):
    import sys
    sys.settrace(None)
    Path(os.environ["PROBE_HITS"]).write_text(str(hits))
"""


def run_test(work, scratch, probe, engine, *, trace_line=0, expected_failure=None):
    if probe.test not in {item.test for item in PROBES.values()} or engine not in ("sqlite", "postgresql", "mariadb", "mysql"):
        raise ValueError("Unknown probe or engine")
    env = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "FPDB_ADMISSION_MYSQL_BINARY")
        if key in os.environ
    }
    for key in ("FPDB_POSITION_2201_ENGINES", "FPDB_POSITION_2202_ENGINES"):
        env.pop(key, None)
    if probe.sql and engine != "sqlite":
        env["FPDB_POSITION_2201_ENGINES"] = engine
        env["FPDB_POSITION_2202_ENGINES"] = engine
    test = probe.test
    if probe.sql and engine != "sqlite":
        test += f"[{engine}]"
    env.update(
        HOME=str(scratch / "home"),
        XDG_CACHE_HOME=str(scratch / "cache"),
        TMPDIR=str(scratch / "tmp"),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONPATH=os.pathsep.join((str(scratch), str(work))),
        QT_QPA_PLATFORM="offscreen",
    )
    report, hits = scratch / "result.xml", scratch / "hits"
    report.unlink(missing_ok=True)
    hits.unlink(missing_ok=True)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-o",
        "addopts=",
        "-p",
        "no:cacheprovider",
        "--tb=short",
        "-q",
        "--junitxml",
        str(report),
    ]
    if trace_line:
        env.update(PROBE_FILE=probe.file, PROBE_LINE=str(trace_line), PROBE_HITS=str(hits))
        command.extend(("-p", "campaign_probe_trace"))
    command.append(test)
    try:
        result = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, timeout=600, check=False)  # nosec B603  # nosemgrep - fixed pytest command and registered probe
    except subprocess.TimeoutExpired:
        return {"status": "infrastructure", "reason": "timeout"}
    if not report.exists():
        return {"status": "infrastructure", "reason": "missing report", "exit": result.returncode}
    cases = list(ET.parse(report).getroot().iter("testcase"))
    if len(cases) != 1 or cases[0].find("skipped") is not None or cases[0].find("error") is not None:
        return {"status": "infrastructure", "reason": "unexpected collection or skip", "cases": len(cases)}
    failure = cases[0].find("failure")
    count = int(hits.read_text()) if hits.exists() else 0
    if result.returncode == 0 and failure is None:
        return {"status": "passed", "hits": count}
    # Unexpected exceptions and process crashes cannot establish a killed probe.
    message = "" if failure is None else failure.get("message", "")
    assertion = message.startswith(
        ("assert ", "AssertionError: assert ", "AssertionError: Regex pattern did not match.", "Failed: DID NOT RAISE")
    )
    return {
        "status": "assertion" if result.returncode == 1 and assertion else "infrastructure",
        "hits": count,
        "expected_invariant": bool(expected_failure and expected_failure in message),
        "exit": result.returncode,
    }


def run_probe(work, scratch, name, engine, sha):
    probe = PROBES[name]
    path = work / probe.file
    original = path.read_text(encoding="utf-8")
    if name == "jackpot-duplicate" and probe.before not in original:
        probe = replace(probe, before=WPN_DUPLICATE_INTEGRATED[0], after=WPN_DUPLICATE_INTEGRATED[1])
    row = {
        "case": name,
        "ticket": probe.ticket,
        "engine": engine if probe.sql else "python",
        "test": probe.test,
        "invariant": probe.invariant,
        "sha": sha,
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version if probe.sql and engine == "sqlite" else None,
        "source_sha256": hashlib.sha256(original.encode()).hexdigest(),
    }
    if original.count(probe.before) != 1 or probe.before == probe.after:
        return dict(row, status="invalid", reason="anchor missing or repeated")
    row["baseline"] = run_test(work, scratch, probe, engine)
    if row["baseline"]["status"] != "passed":
        return dict(row, status="blocked")
    mutated = original.replace(probe.before, probe.after, 1)
    row["mutant_sha256"] = hashlib.sha256(mutated.encode()).hexdigest()
    line = original[: original.index(probe.before)].count("\n") + 1
    try:
        path.write_text(mutated, encoding="utf-8")
        row["mutant"] = run_test(work, scratch, probe, engine, trace_line=line, expected_failure=EXPECTED_FAILURE[name])
    finally:
        path.write_text(original, encoding="utf-8")
    row["restored"] = run_test(work, scratch, probe, engine)
    mutant = row["mutant"]
    status = "infrastructure"
    if mutant["status"] == "passed":
        status = "survived"
    elif mutant["status"] == "assertion":
        status = "killed" if mutant["expected_invariant"] else "unexpected_failure"
    if mutant["status"] in ("passed", "assertion") and not mutant.get("hits"):
        status = "not_reached"
    if row["restored"]["status"] != "passed":
        status = "infrastructure"
    return dict(row, status=status)


def copy_tracked_tree(destination):
    """Copy only a clean, tracked checkout. Never traverse ignored user files."""
    if not GIT:
        raise RuntimeError("Git is required")
    clean = subprocess.run([GIT, "diff", "--quiet", "HEAD", "--"], cwd=ROOT, check=False)  # nosec B603  # nosemgrep
    if clean.returncode:
        raise RuntimeError("Commit tracked changes before running the probe")
    listing = subprocess.run([GIT, "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)  # nosec B603  # nosemgrep
    for raw in listing.stdout.split(b"\0"):
        if not raw:
            continue
        relative = Path(os.fsdecode(raw))
        source = ROOT / relative
        if relative.is_absolute() or ".." in relative.parts or not source.resolve().is_relative_to(ROOT.resolve()):
            raise RuntimeError("Tracked path escapes the repository")
        if not source.is_file():
            raise RuntimeError("Tracked path is not a regular file")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", choices=PROBES)
    parser.add_argument("--engine", choices=("sqlite", "postgresql", "mariadb", "mysql"), default="sqlite")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not GIT:
        raise RuntimeError("Git is required")
    head = subprocess.run([GIT, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False)  # nosec B603  # nosemgrep
    sha = head.stdout.strip() if head.returncode == 0 else None
    results = []
    with tempfile.TemporaryDirectory(prefix="fpdb-quality-") as directory:
        scratch = Path(directory)
        work = scratch / "work"
        copy_tracked_tree(work)
        shutil.copyfile(work / "HUD_config.xml.example", work / "HUD_config.xml")
        for name in ("home", "cache", "tmp"):
            (scratch / name).mkdir()
        (scratch / "campaign_probe_trace.py").write_text(TRACE_PLUGIN, encoding="utf-8")
        for name in args.case or PROBES:
            if PROBES[name].sql or args.engine == "sqlite":
                results.append(run_probe(work, scratch, name, args.engine, sha))
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    for row in results:
        print(row["case"], row["status"])
    return 0 if results and all(row["status"] == "killed" for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
