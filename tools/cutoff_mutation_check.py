#!/usr/bin/env python3
"""Seed one fault at a time into the historical cutoff and report which tests notice (#988).

The point-in-time contract of the dynamic HUD is a property of *behaviour*, not of
the presence of a function: a suite can pin the statements it knows about and still
let a later composition step admit the future. So the certification asks the
opposite question from a coverage report -- which faults would go unnoticed?

Each mutation below is one way the reconstruction could leak the future or lose
eligible history, written as an exact replacement on the shipped source. The tool
asserts the anchor is still there (a refactor that renames the expression must
update this table, and ``tests/test_cutoff_mutation_anchors.py`` fails until it
does), applies it, runs the cutoff selection, and restores the file whatever
happens. A mutation nothing fails on is a **survivor** and is reported as a
finding rather than hidden: the survivor recorded in
``docs/replay-cutoff-certification.md`` was killed by a test this exercise asked
for.

    python tools/cutoff_mutation_check.py                # run the whole matrix
    python tools/cutoff_mutation_check.py --only M8      # one mutation
    python tools/cutoff_mutation_check.py --report out.md

The tool rewrites files in the working tree, so it refuses to run on a dirty one
unless ``--allow-dirty`` is given; run it in a throwaway worktree. Exit status is
0 when every mutation was detected, 1 when one survived or a run failed.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess  # nosec B404  # nosemgrep
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: The tests that describe the point-in-time contract. Deliberately the whole
#: selection rather than the one file a mutation "belongs" to: a fault in the
#: compiler must be caught by the replay tests too, or the two disagree silently.
SELECTION: tuple[str, ...] = (
    "tests/test_analytics_query_cutoff.py",
    "tests/test_hud_point_in_time.py",
    "tests/test_analytics_profit.py",
    "tests/test_analytics_cache.py",
)


@dataclass(frozen=True)
class Mutation:
    """One seeded fault: what it breaks, where, and the exact text it replaces."""

    name: str
    fault: str
    path: str
    anchor: str
    replacement: str


#: The matrix. Kept ordered so a report reads like the contract: the bound itself,
#: then the paths that must all apply it, then the composition steps that could
#: widen it, then the execution-side SQL of the replay adapter.
MUTATIONS: tuple[Mutation, ...] = (
    Mutation(
        name="M1",
        fault="the bound admits the instant it excludes",
        path="fpdb_3_legacy/analytics_query.py",
        anchor='    return f"H.startTime < {placeholder}", [bound_value(cutoff.start_time)]',
        replacement='    return f"H.startTime <= {placeholder}", [bound_value(cutoff.start_time)]',
    ),
    Mutation(
        name="M2",
        fault="an undated hand is admitted",
        path="fpdb_3_legacy/analytics_query.py",
        anchor='    return f"H.startTime < {placeholder}", [bound_value(cutoff.start_time)]',
        replacement=(
            '    return f"(H.startTime < {placeholder} OR H.startTime IS NULL)", [bound_value(cutoff.start_time)]'
        ),
    ),
    Mutation(
        name="M3",
        fault="the bound is compiled but never applied",
        path="fpdb_3_legacy/analytics_query.py",
        anchor=(
            "    condition = _cutoff_condition(query, placeholder)\n"
            "    if condition is None:\n"
            "        return\n"
            "    sql, params = condition\n"
            "    where.insert(0, sql)"
        ),
        replacement=(
            "    condition = _cutoff_condition(query, placeholder)\n"
            "    if condition is None:\n"
            "        return\n"
            "    sql, params = condition\n"
            "    where.append('1=1')"
        ),
    ),
    Mutation(
        name="M4",
        fault="a caller's own date filter cancels the bound",
        path="fpdb_3_legacy/analytics_query.py",
        anchor="    cutoff = query.cutoff\n    if cutoff is None:\n        return None",
        replacement='    cutoff = query.cutoff\n    if cutoff is None or "date_from" in query.filters:\n        return None',
    ),
    Mutation(
        name="M5",
        fault="an import-order bound is accepted under a cutoff",
        path="fpdb_3_legacy/analytics_query.py",
        anchor='_IMPORT_ORDER_FILTERS: Final[frozenset[str]] = frozenset({"hand_id_to"})',
        replacement="_IMPORT_ORDER_FILTERS: Final[frozenset[str]] = frozenset()",
    ),
    Mutation(
        name="M6",
        fault="the money report covers every hand",
        path="fpdb_3_legacy/analytics_profit.py",
        anchor="    _apply_cutoff(query, where, where_params, aliases, placeholder)",
        replacement="    pass  # the bound is dropped from the money report",
    ),
    Mutation(
        name="M7",
        fault="the cache shares one entry across instants",
        path="fpdb_3_legacy/replay_population.py",
        anchor="            self.hand.cutoff.strftime(SQL_TIME_FORMAT),",
        replacement="            'no-instant',",
    ),
    Mutation(
        name="M8",
        fault="the replayed hand is counted in its own population",
        path="fpdb_3_legacy/replay_population_sql.py",
        anchor='    conditions.append(f"h.id <> {placeholder}")',
        replacement='    conditions.append(f"(h.id <> {placeholder} OR 1=1)")',
    ),
    Mutation(
        name="M9",
        fault="the executed bound admits the tie",
        path="fpdb_3_legacy/replay_population_sql.py",
        anchor='    conditions.append(f"h.startTime < {placeholder}")',
        replacement='    conditions.append(f"h.startTime <= {placeholder}")',
    ),
    Mutation(
        name="M10",
        fault="the context window start is dropped",
        path="fpdb_3_legacy/replay_population_sql.py",
        anchor=(
            "    if window.start is not None:\n"
            '        conditions.append(f"h.startTime >= {placeholder}")\n'
            "        params.append(window.start.strftime(SQL_TIME_FORMAT))"
        ),
        replacement=(
            "    if False:\n"
            '        conditions.append(f"h.startTime >= {placeholder}")\n'
            "        params.append(window.start.strftime(SQL_TIME_FORMAT))"
        ),
    ),
)


def failing_tests(output: str) -> list[str]:
    """The test ids pytest reported as failures, in the order it printed them."""
    return [line.split(" ", 2)[1] for line in output.splitlines() if line.startswith("FAILED ")]


def run_selection(python: str) -> subprocess.CompletedProcess[str]:
    """Run the cutoff selection once, keeping its output rather than streaming it."""
    # The interpreter and the test ids are this tool's own; nothing here comes
    # from a caller, which is why the call is not filtered through a shell.
    return subprocess.run(  # nosec B603  # nosemgrep
        [python, "-m", "pytest", *SELECTION, "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=3600,
        check=False,
    )


def git_executable() -> str:
    """The absolute git this checkout ships with, so the call is not a bare name."""
    found = shutil.which("git")
    if found is None:
        raise SystemExit("git is not on PATH; this tool needs it to tell whether the tree is dirty")
    return found


def is_dirty() -> bool:
    """Whether the working tree holds changes this tool would overwrite."""
    result = subprocess.run(  # nosec B603  # nosemgrep
        [git_executable(), "status", "--porcelain"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(result.stdout.strip())


def apply_and_run(mutation: Mutation, python: str) -> tuple[bool | None, list[str]]:
    """Seed one mutation, run the selection, restore the file.

    Returns:
        ``(anchor_found, failures)``: ``False`` when the anchor is gone, so the
        mutation could not be applied at all -- a fault the matrix can no longer
        describe, which the anchor test in ``tests/`` also reports.
    """
    path = ROOT / mutation.path
    original = path.read_text(encoding="utf-8")
    if mutation.anchor not in original:
        return False, []
    path.write_text(original.replace(mutation.anchor, mutation.replacement, 1), encoding="utf-8")
    try:
        result = run_selection(python)
    finally:
        path.write_text(original, encoding="utf-8")
    return True, failing_tests(result.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seed one fault at a time into the historical cutoff and report which tests notice.",
    )
    parser.add_argument("--only", action="append", default=[], help="one mutation name, repeatable")
    parser.add_argument("--report", type=Path, help="write the matrix to this Markdown file")
    parser.add_argument("--allow-dirty", action="store_true", help="run on a dirty tree anyway")
    parser.add_argument("--python", default=sys.executable, help="the interpreter to run pytest with")
    arguments = parser.parse_args(argv)

    if is_dirty() and not arguments.allow_dirty:
        print(
            "The working tree has changes; this tool rewrites source files. Use a throwaway worktree or --allow-dirty."
        )
        return 2

    chosen = [m for m in MUTATIONS if not arguments.only or m.name in arguments.only]
    if not chosen:
        print(f"No mutation matches {arguments.only!r}; known: {[m.name for m in MUTATIONS]}")
        return 2

    baseline = run_selection(arguments.python)
    if baseline.returncode != 0:
        print("The selection does not pass on the unmodified tree, so a mutation would prove nothing:")
        print(baseline.stdout[-4000:])
        return 1
    print(f"baseline: passes — {baseline.stdout.strip().splitlines()[-1]}")

    rows: list[tuple[Mutation, str, list[str]]] = []
    for mutation in chosen:
        found, failures = apply_and_run(mutation, arguments.python)
        if not found:
            print(f"{mutation.name}: anchor missing in {mutation.path} — the matrix is stale")
            rows.append((mutation, "stale", []))
            continue
        verdict = "killed" if failures else "SURVIVED"
        print(f"{mutation.name} {mutation.fault}: {verdict} — {len(failures)} failing test(s)")
        for test in failures[:5]:
            print(f"    {test}")
        rows.append((mutation, verdict, failures))

    survivors = [mutation.name for mutation, verdict, _ in rows if verdict != "killed"]
    if arguments.report:
        write_report(arguments.report, rows, survivors)
        print(f"wrote {arguments.report}")
    print()
    print("survivors:", ", ".join(survivors) if survivors else "none")
    return 0 if not survivors else 1


def write_report(path: Path, rows: list[tuple[Mutation, str, list[str]]], survivors: list[str]) -> None:
    """Write the matrix as the table the certification document quotes."""
    lines = [
        "| mutation | fault | verdict | first test to fail |",
        "| --- | --- | --- | --- |",
    ]
    for mutation, verdict, failures in rows:
        first = failures[0].split("::")[-1] if failures else "—"
        lines.append(f"| {mutation.name} | {mutation.fault} | {verdict} | `{first}` |")
    if survivors:
        lines.append("")
        lines.append(f"Survivors: {', '.join(survivors)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
