"""Run Study Explorer acceptance with a native Qt platform and record results."""

import argparse
import json
import os
import platform
import re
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


def junit_coverage(path):
    """Keep skipped geometry cases visible in the acceptance evidence."""
    root = parse(path).getroot()
    cases = []
    for case in root.iter("testcase"):
        skipped = case.find("skipped")
        status = (
            "error" if case.find("error") is not None
            else "failed" if case.find("failure") is not None
            else "skipped" if skipped is not None
            else "passed"
        )
        entry = {"suite": case.get("classname", "").split(".")[-1], "case": case.get("name", ""), "status": status}
        if skipped is not None:
            # Only retain the dimensions from our own window-manager message.
            geometry = re.search(r"Window manager allocated (?:width |height )?(\d+(?:x\d+)?) for (?:breakpoint )?(\d+(?:x\d+)?)",
                                 skipped.get("message", ""))
            entry["reason"] = "window_manager_geometry" if geometry else "other_skip"
            if geometry:
                entry["allocated"], entry["requested"] = geometry.groups()
        cases.append(entry)
    return cases


def required_cases():
    """The requested size, theme and language combinations for #1731."""
    assembled = "test_study_assembled_acceptance"
    states = "test_study_states_acceptance_1731"
    sizes = ("2048-1152", "1920-1080", "1440-900", "1366-768", "1024-768", "960-1040", "768-900", "705-920")
    required = {(assembled, f"test_study_navigation_in_tabbed_host[{size}]") for size in sizes}
    required.update(
        (assembled, f"test_study_theme_and_language_in_host[{size}-{language}-{theme}]")
        for size in sizes for language in ("en", "fr_FR") for theme in ("light_blue.xml", "dark_teal.xml")
    )
    required.update((assembled, name) for name in (
        "test_study_layout_breakpoints_preserve_selection",
        "test_study_acceptance_detects_clipping_and_lost_selection",
        "test_study_keyboard_reaches_primary_action_in_host",
        "test_study_acceptance_detects_stale_theme",
        "test_guided_route_returns_to_same_study_in_host",
        "test_study_variants_in_tabbed_host[holdem-True-mtt_shove_spots-None]",
        "test_study_variants_in_tabbed_host[omahahi-False-plo_srp_pfr_ip_flop-None]",
        "test_study_variants_in_tabbed_host[5_omahahi-False-plo_srp_pfr_ip_flop-None]",
        "test_study_variants_in_tabbed_host[omahahi-False-plo_river_srp_bb_facing_barrel-15]",
    ))
    required.update((states, name) for name in (
        "test_loading_failure_and_retry_in_host",
        "test_full_and_compact_hosts_preserve_independent_empty_and_long_search",
        "test_unavailable_panel_keeps_reason_and_cannot_be_selected",
    ))
    return required


def coverage_complete(cases):
    observed = {(case["suite"], case["case"]) for case in cases if case["status"] == "passed"}
    return required_cases() <= observed and all(case["status"] == "passed" for case in cases)


def missing_cases(cases):
    observed = {(case["suite"], case["case"]) for case in cases if case["status"] == "passed"}
    return [{"suite": suite, "case": case} for suite, case in sorted(required_cases() - observed)]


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
        cases = junit_coverage(report) if report.exists() else []
        results.append({
            "qt_scale_factor": scale, "exit_code": run.returncode, "counts": counts,
            "coverage": "complete" if coverage_complete(cases) else "incomplete",
            "missing_cases": missing_cases(cases), "cases": cases,
        })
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
            or row["coverage"] != "complete"
            or not row["counts"]
            or row["counts"]["tests"] <= row["counts"]["skipped"]
            or row["counts"]["failures"]
            or row["counts"]["errors"]
            for row in results
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
