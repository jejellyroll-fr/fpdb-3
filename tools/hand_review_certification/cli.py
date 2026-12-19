"""Command-line entry points for reproducible Hand Review certification (#976)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from tools.hand_review_certification.harness import use_repo


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fixture = commands.add_parser("fixture", help="build the seeded relational fixture")
    fixture.add_argument("--repo", type=Path, required=True)
    fixture.add_argument("--out-dir", type=Path, required=True)
    fixture.add_argument("--cash-hands", type=int, default=90_000)
    fixture.add_argument("--tournament-hands", type=int, default=10_000)
    fixture.add_argument("--seed", type=int, default=976)
    measure = commands.add_parser("measure", help="measure one application revision")
    measure.add_argument("--repo", type=Path, required=True)
    measure.add_argument("--fixture", type=Path, required=True)
    measure.add_argument("--out-dir", type=Path, required=True)
    measure.add_argument("--label", required=True)
    measure.add_argument("--repeats", type=int, default=20)
    measure.add_argument("--page-sizes", default="100,500,1000")
    measure.add_argument(
        "--suite",
        choices=("full", "core", "cash_population", "cash_loads", "cash_pages", "tournament"),
        default="full",
    )
    combine = commands.add_parser("combine", help="combine disjoint workload-section artifacts")
    combine.add_argument("--run", action="append", required=True, metavar="DIR")
    combine.add_argument("--out-dir", type=Path, required=True)
    compare = commands.add_parser("compare", help="compare raw revision artifacts")
    compare.add_argument("--run", action="append", default=[], metavar="LABEL=DIR")
    compare.add_argument("--baseline", default="baseline")
    compare.add_argument("--candidate", default="candidate")
    compare.add_argument("--out-dir", type=Path, required=True)
    return parser


def _runs(values: list[str]) -> dict[str, Path]:
    runs = {}
    for value in values:
        label, separator, path = value.partition("=")
        if not separator or not label or not path:
            raise ValueError(f"--run expects LABEL=DIR, not {value!r}")
        runs[label] = Path(path)
    return runs


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "fixture":
        use_repo(args.repo)
        from tools.hand_review_certification.fixture import build_fixture

        manifest = build_fixture(
            args.repo,
            args.out_dir,
            cash_hands=args.cash_hands,
            tournament_hands=args.tournament_hands,
            seed=args.seed,
        )
        print(json.dumps(manifest["distributions"], sort_keys=True))
        print(manifest["database_sha256"])
        return 0
    if args.command == "measure":
        use_repo(args.repo)
        from tools.hand_review_certification.measure import measure_revision
        from tools.hand_review_certification.report import write_run

        runner = measure_revision(
            args.repo,
            args.fixture,
            args.out_dir,
            args.label,
            repeats=args.repeats,
            page_sizes=[int(value) for value in args.page_sizes.split(",") if value],
            suite=args.suite,
        )
        payload = write_run(runner)
        print(f"{args.label}: {len(payload['results'])} samples -> {args.out_dir}")
        for note in runner.notes:
            print(f"NOTE: {note}")
        return 0
    if args.command == "combine":
        from tools.hand_review_certification.report import combine_runs

        payload = combine_runs([Path(value) for value in args.run], args.out_dir)
        print(f"combined: {len(payload['results'])} samples -> {args.out_dir}")
        return 0
    if args.command == "compare":
        from tools.hand_review_certification.report import compare_runs

        result = compare_runs(
            _runs(args.run),
            args.out_dir,
            baseline=args.baseline,
            candidate=args.candidate,
        )
        print(json.dumps({"pass": result["pass"], "hard_gates": result["hard_gates"]}, sort_keys=True))
        return 0 if result["pass"] else 1
    return 2
