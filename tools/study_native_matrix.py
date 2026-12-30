"""Run Study Explorer acceptance with a native Qt platform and record results."""

import argparse
import json
import os
import platform
import subprocess  # nosec B404
import sys
from pathlib import Path

from defusedxml.ElementTree import parse

PLATFORMS = ("windows", "cocoa", "xcb")
SCALES = ("1", "1.25", "1.5", "2")
TESTS = (
    "tests/qt/test_study_assembled_acceptance.py",
    "tests/qt/test_study_states_acceptance_1731.py",
)


def junit_counts(path):
    """Count actual test cases, including skips and failures."""
    root = parse(path).getroot()  # noqa: S314 - locally generated pytest report
    cases = list(root.iter("testcase"))
    return {
        "tests": len(cases),
        "skipped": sum(case.find("skipped") is not None for case in cases),
        "failures": sum(case.find("failure") is not None for case in cases),
        "errors": sum(case.find("error") is not None for case in cases),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=PLATFORMS, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scales", nargs="+", choices=SCALES, default=list(SCALES))
    args = parser.parse_args()
    revision = subprocess.run(  # noqa: S603, S607  # nosec B603, B607 - fixed git command
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        parser.error("--output must be an empty directory to avoid mixing runs")
    if len(set(args.scales)) != len(args.scales):
        parser.error("--scales must not contain duplicates")
    results = []
    for scale in args.scales:
        folder = args.output / f"scale-{scale}"
        folder.mkdir(exist_ok=True)
        report = folder / "junit.xml"
        env = os.environ | {
            "QT_QPA_PLATFORM": args.platform,
            "QT_SCALE_FACTOR": scale,
            "FPDB_STUDY_QA_EXPECT_PLATFORM": args.platform,
            "FPDB_STUDY_QA_CAPTURE": str(folder / "captures"),
            "FPDB_STUDY_QA_SCREENSHOTS": "1" if scale == "1" else "0",
            "FPDB_STUDY_QA_REVISION": revision,
        }
        run = subprocess.run(  # noqa: S603  # nosec B603  # nosemgrep
            [  # nosemgrep - fixed pytest executable and arguments, no shell
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-o",
                "addopts=",
                "--disable-warnings",
                f"--junitxml={report}",
                *TESTS,
            ],
            env=env,
            check=False,
        )
        counts = junit_counts(report) if report.exists() else None
        results.append({"qt_scale_factor": scale, "exit_code": run.returncode, "counts": counts})
    (args.output / "summary.json").write_text(
        json.dumps(
            {
                "revision": revision,
                "os": platform.platform(),
                "qt_platform": args.platform,
                "scale_method": "Qt scale factor on native platform, not OS display scaling",
                "results": results,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return int(
        any(
            row["exit_code"]
            or not row["counts"]
            or row["counts"]["tests"] <= row["counts"]["skipped"]
            or row["counts"]["failures"]
            or row["counts"]["errors"]
            for row in results
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
