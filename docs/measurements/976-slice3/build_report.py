"""Build Markdown tables for the #976 slice-3 certification from raw artifacts."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path("/tmp/fpdb976-final")
VISUAL = Path("/tmp/fpdb976-visual")
RUNS = ("baseline", "parent", "control", "candidate", "control_repeat")


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row["workload"], row["viewer"], row["filter"], row["connection"],
        row["page_size"], row["page"],
    )


def summaries(run: str) -> dict[tuple[Any, ...], dict[str, Any]]:
    payload = load(ROOT / run / "combined/summary.json")
    return {key(row): row for row in payload["summaries"]}


def f(value: float) -> str:
    return f"{value:.2f}"


def query_tables() -> list[str]:
    maps = {run: summaries(run) for run in ("baseline", "candidate")}
    lines = [
        "| Workload | Page | Position | Baseline metadata | Candidate metadata | Baseline total | Candidate total | IDs |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    rows = load(ROOT / "comparison-baseline-candidate/comparison.json")["comparisons"]
    for row in rows:
        if row["status"] != "compared" or row["workload"] not in {
            "cash_population_metadata", "tournament_population_metadata", "cash_cached_page"
        }:
            continue
        if row["filter"] != "all":
            continue
        k = key(row)
        before = maps["baseline"][k]
        after = maps["candidate"][k]
        ids = "match" if row["ids_match"] else "DIFFER"
        lines.append(
            f"| {row['workload']} | {row['page_size']} | {row['page']} | "
            f"{f(before['metadata_statements']['p50'])} | {f(after['metadata_statements']['p50'])} | "
            f"{f(before['statement_count']['p50'])} | {f(after['statement_count']['p50'])} | {ids} |"
        )
    return lines


def latency_table() -> list[str]:
    rows = load(ROOT / "comparison-baseline-candidate/comparison.json")["comparisons"]
    lines = [
        "| Workload | Filter | Page | Position | Connection | Baseline p50 ms | Candidate p50 ms | Δ median | Baseline p95 ms | Candidate p95 ms | Δ p95 | Budget |",
        "| --- | --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in rows:
        if row["status"] != "compared" or not row.get("budget_applicable"):
            continue
        verdict = "PASS" if row["budget_pass"] else "**FAIL**"
        lines.append(
            f"| {row['workload']} | {row['filter']} | {row['page_size']} | {row['page']} | {row['connection']} | "
            f"{f(row['baseline_wall_p50_ms'])} | {f(row['candidate_wall_p50_ms'])} | {f(row['median_delta_percent'])}% | "
            f"{f(row['baseline_wall_p95_ms'])} | {f(row['candidate_wall_p95_ms'])} | {f(row['p95_delta_percent'])}% | {verdict} |"
        )
    return lines


def candidate_only_table() -> list[str]:
    rows = load(ROOT / "comparison-baseline-candidate/comparison.json")["comparisons"]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row["status"] == "candidate_only":
            groups[(row["workload"], row["filter"])].append(row)
    lines = [
        "| Candidate-only workload | Filter | Rows | Candidate p50 range ms | Candidate p95 range ms | Baseline |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for (workload, filter_name), items in sorted(groups.items()):
        p50 = [row["candidate_wall_p50_ms"] for row in items]
        p95 = [row["candidate_wall_p95_ms"] for row in items]
        lines.append(
            f"| {workload} | {filter_name} | {len(items)} | {f(min(p50))}–{f(max(p50))} | {f(min(p95))}–{f(max(p95))} | not available; no fictitious baseline |"
        )
    return lines


def controls_table() -> list[str]:
    names = (
        "baseline-candidate", "baseline-control", "parent-candidate", "control-candidate",
        "control-repeat-candidate", "control-repeatability", "baseline-control-repeat",
    )
    lines = [
        "| Comparison | Budget rows | Budget failures | ID mismatches | Overall verdict (hard gates + budget) |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for name in names:
        payload = load(ROOT / f"comparison-{name}/comparison.json")
        applicable = sum(row.get("budget_applicable") is True and row["status"] == "compared" for row in payload["comparisons"])
        failures = sum(row.get("budget_pass") is False for row in payload["comparisons"])
        mismatches = sum(row.get("ids_match") is False for row in payload["comparisons"])
        lines.append(f"| {name} | {applicable} | {failures} | {mismatches} | {'PASS' if payload['pass'] else '**FAIL**'} |")
    return lines


def visual_summary() -> dict[str, Any]:
    result: dict[str, Any] = {"audits": {}, "supplemental": {}}
    for name in ("hand-viewer", "tourney-viewer", "baseline-hand-viewer"):
        payload = load(VISUAL / f"audit-{name}/audit.json")
        result["audits"][name] = {
            "variants": len(payload["variants"]),
            "opened": len(payload["opened"]),
            "new": len(payload["new"]),
            "checks": dict(Counter(row["check"] for row in payload["new"])),
            "not_opened": len(payload["not_opened"]),
            "known": len(payload["known"]),
            "resolved": len(payload["resolved"]),
        }
    directories = (
        "supplemental-offscreen", "supplemental-offscreen-small-final-2",
        "supplemental-offscreen-tournament-small-scrolled", "supplemental-simulated-dpr2",
        "supplemental-native-retina-final-2", "supplemental-native-tournament-scrolled-2",
        "supplemental-baseline", "supplemental-baseline-native-2", "supplemental-native-retina",
        "supplemental-baseline-native", "supplemental-native-tournament-scrolled",
    )
    for name in directories:
        payload = load(VISUAL / name / "manifest.json")
        cases = payload["cases"]
        result["supplemental"][name] = {
            "platform": payload["platform"],
            "application_dpr": payload["application_device_pixel_ratio"],
            "summary": payload["summary"],
            "statuses": dict(Counter(case["status"] for case in cases)),
            "finding_checks": dict(Counter(finding["check"] for case in cases for finding in case["findings"])),
            "actual_dpr": dict(Counter(str(case.get("actual_image_dpr")) for case in cases)),
            "keyboard": dict(Counter(str(case.get("keyboard_moved")) for case in cases if case.get("keyboard_moved") is not None)),
            "overflow_tags": dict(Counter(str(case.get("annotations", {}).get("tag_count")) for case in cases)),
            "private_leaks": sum(bool(case.get("export", {}).get("private_leaks")) for case in cases),
            "row_tags_scrolled": dict(Counter(str(case.get("row_tags_scrolled_status")) for case in cases if case.get("row_tags_scrolled_status"))),
            "annotations_scrolled": dict(Counter(str(case.get("annotations_scrolled_status")) for case in cases if case.get("annotations_scrolled_status"))),
            "contrast": sorted({
                (case["viewer"], case["theme"], case.get("selection_crop", {}).get("contrast", {}).get("ratio"))
                for case in cases if case.get("selection_crop", {}).get("contrast")
            }),
        }
    return result


def visual_cases_table() -> list[str]:
    directories = (
        "supplemental-offscreen", "supplemental-offscreen-small-final-2",
        "supplemental-offscreen-tournament-small-scrolled", "supplemental-simulated-dpr2",
        "supplemental-native-retina-final-2", "supplemental-native-tournament-scrolled-2",
        "supplemental-baseline", "supplemental-baseline-native-2", "supplemental-native-retina",
        "supplemental-baseline-native", "supplemental-native-tournament-scrolled",
    )
    lines = [
        "| Capture | Case | Verdict | Platform / actual DPR | Findings | Keyboard moved | Tags held | Scroll reachability | Export leaks | Contrast | Note |",
        "| --- | --- | --- | --- | ---: | --- | ---: | --- | ---: | ---: | --- |",
    ]
    for name in directories:
        payload = load(VISUAL / name / "manifest.json")
        for case in payload["cases"]:
            annotations = case.get("annotations", {})
            tags = annotations.get("tag_count")
            keyboard = case.get("keyboard_moved")
            scroll = []
            for field, label in (("row_tags_scrolled_status", "row tags"), ("annotations_scrolled_status", "Annotations")):
                if case.get(field):
                    scroll.append(f"{label} {case[field]}")
            contrast = case.get("selection_crop", {}).get("contrast")
            contrast_text = "—" if contrast is None else f"{contrast['ratio']:.4f}:1"
            leaks = len(case.get("export", {}).get("private_leaks", []))
            note = case.get("error", "")
            lines.append(
                f"| {name} | {case['case']} | {case['status']} | {case.get('platform')} / {case.get('actual_image_dpr')} | "
                f"{len(case['findings'])} | {keyboard if keyboard is not None else '—'} | {tags if tags is not None else '—'} | "
                f"{'; '.join(scroll) or '—'} | {leaks} | {contrast_text} | {note} |"
            )
    return lines


def main() -> None:
    sections = {
        "query-tables.md": query_tables(),
        "latency-table.md": latency_table(),
        "candidate-only-table.md": candidate_only_table(),
        "controls-table.md": controls_table(),
        "visual-cases-table.md": visual_cases_table(),
    }
    for name, lines in sections.items():
        (ROOT / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    visual = visual_summary()
    (ROOT / "visual-summary.json").write_text(json.dumps(visual, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({name: len(lines) for name, lines in sections.items()}, indent=2))
    print(json.dumps(visual, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
