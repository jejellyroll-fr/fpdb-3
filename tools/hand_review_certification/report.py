"""Raw CSV/JSON artifacts and baseline comparisons for certification (#976)."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from tools.hand_review_certification.operations import Runner, expects_rendered

KEY_FIELDS = (
    "workload",
    "viewer",
    "filter",
    "filter_state",
    "filter_tags",
    "filter_mode",
    "connection",
    "cache",
    "page_size",
    "page",
)
# Pre-declared latency budget scope: equivalent plain cash pages only. Population
# queries, exports, edits and the tournament's non-paged reload are reported, but
# are not silently held to a budget approved for a different kind of workload.
PLAIN_PAGE_WORKLOADS = frozenset({"cash_cached_page", "cash_full_load"})
NO_BUDGET_VERDICT = None  # an unmatched or non-budget row has no verdict, not a password


def percentile(samples: Iterable[float], quantile: float) -> float:
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    rank = quantile * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    fraction = rank - low
    return ordered[low] * (1 - fraction) + ordered[high] * fraction


def timing(samples: Iterable[float]) -> dict[str, Any]:
    values = list(samples)
    return {
        "count": len(values),
        "min": min(values, default=0.0),
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "max": max(values, default=0.0),
        "mean": sum(values) / len(values) if values else 0.0,
    }


def result_key(result: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(
        json.dumps(result[field], sort_keys=True) if isinstance(result[field], list) else result[field]
        for field in KEY_FIELDS
    )


def _phase_count(result: dict[str, Any], phase: str) -> int:
    return sum(group["statements"] for group in result["queries"] if group["phase"] == phase)


def summarize(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate repeats while retaining every distinct ID set and privacy result."""
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        grouped[result_key(result)].append(result)
    summaries = []
    for _key, samples in sorted(grouped.items(), key=lambda item: str(item[0])):
        first = samples[0]
        render_checks = [sample.get("rendered_ids_match") for sample in samples]
        rendered_match: bool | None
        if expects_rendered(first["workload"]):
            rendered_match = all(check is True for check in render_checks)
        else:
            rendered_match = False if any(check is False for check in render_checks) else None
        summary = {field: first[field] for field in KEY_FIELDS}
        summary.update(
            {
                "revision": first["revision"],
                "label": first["label"],
                "repeats": len(samples),
                "wall_ms": timing(sample["wall_ms"] for sample in samples),
                "operation_ms": timing(sample["operation_ms"] for sample in samples),
                "paint_ms": timing(sample["paint_ms"] for sample in samples),
                "execute_ms": timing(sample["execute_ms"] for sample in samples),
                "fetch_ms": timing(sample["fetch_ms"] for sample in samples),
                "statement_count": timing(sample["statement_count"] for sample in samples),
                "rows_fetched": timing(sample["rows_fetched"] for sample in samples),
                "metadata_statements": timing(_phase_count(sample, "metadata") for sample in samples),
                "population_statements": timing(_phase_count(sample, "population") for sample in samples),
                "paint_statements": timing(_phase_count(sample, "paint") for sample in samples),
                "model_rows": sorted({sample["model_rows"] for sample in samples}),
                "rendered_ids_match": rendered_match,
                "rendered_row_counts": sorted(
                    {
                        int(sample["rendered_row_count"])
                        for sample in samples
                        if sample.get("rendered_row_count") is not None
                    }
                ),
                "expected_row_counts": sorted(
                    {
                        int(sample["expected_row_count"])
                        for sample in samples
                        if sample.get("expected_row_count") is not None
                    }
                ),
                "render_ok": all(sample.get("render_ok", True) is True for sample in samples)
                if expects_rendered(first["workload"])
                else None,
                "filter_request_statuses": sorted({str(sample.get("filter_request_status", "")) for sample in samples}),
                "population_counts": sorted({sample["population_count"] for sample in samples}),
                "ids_sha256": sorted({sample["ids_sha256"] for sample in samples}),
                "private_leaks": sorted({marker for sample in samples for marker in sample["private_leaks"]}),
            },
        )
        summaries.append(summary)
    return summaries


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    field: json.dumps(row.get(field), sort_keys=True)
                    if isinstance(row.get(field), (list, dict))
                    else row.get(field)
                    for field in fields
                }
            )


class _CombinedRunner:
    """The same write surface as Runner, backed by disjoint completed sections."""

    def __init__(
        self, out_dir: Path, fixture: Path, results: list[dict[str, Any]], notes: list[str], manifest: dict[str, Any]
    ) -> None:
        self.out_dir = out_dir
        self.fixture = fixture
        self.results = results
        self.notes = notes
        self.work_root = out_dir / "work"
        self._manifest = manifest

    def manifest(self) -> dict[str, Any]:
        return dict(self._manifest)


def write_run(runner: Runner | _CombinedRunner) -> dict[str, Any]:
    """Write all raw artifacts for one revision and remove only its temporary workdir."""
    runner.out_dir.mkdir(parents=True, exist_ok=True)
    manifest = runner.manifest()
    manifest["notes"] = runner.notes
    fixture_manifest = runner.fixture.parent / "fixture-manifest.json"
    if fixture_manifest.exists():
        manifest["fixture"] = json.loads(fixture_manifest.read_text(encoding="utf-8"))
    else:
        manifest["fixture"] = {"path": str(runner.fixture)}
    summaries = summarize(runner.results)
    payload = {"manifest": manifest, "summaries": summaries, "results": runner.results}
    (runner.out_dir / "measurements.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (runner.out_dir / "summary.json").write_text(
        json.dumps({"manifest": manifest, "summaries": summaries}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (runner.out_dir / "run-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    sample_fields = [
        "revision",
        "label",
        "fixture_clone",
        "workload",
        "viewer",
        "filter",
        "filter_state",
        "filter_tags",
        "filter_mode",
        "connection",
        "cache",
        "page_size",
        "page",
        "repeat",
        "operation_ms",
        "paint_ms",
        "wall_ms",
        "model_rows",
        "rendered_ids_match",
        "rendered_row_count",
        "expected_row_count",
        "rendered_ids_sha256",
        "expected_page_ids_sha256",
        "render_ok",
        "filter_request_status",
        "population_count",
        "ids_sha256",
        "private_leaks",
        "statement_count",
        "rows_fetched",
        "execute_ms",
        "fetch_ms",
        "value",
    ]
    _write_csv(runner.out_dir / "measurements.csv", runner.results, sample_fields)
    query_rows = []
    for result in runner.results:
        for group in result["queries"]:
            query_rows.append(
                {
                    "revision": result["revision"],
                    "run_label": result["label"],
                    "fixture_clone": result["fixture_clone"],
                    "workload": result["workload"],
                    "viewer": result["viewer"],
                    "filter": result["filter"],
                    "page_size": result["page_size"],
                    "page": result["page"],
                    "repeat": result["repeat"],
                    **{key: value for key, value in group.items() if key != "label"},
                    "sql_label": group["label"],
                },
            )
    _write_csv(
        runner.out_dir / "queries.csv",
        query_rows,
        [
            "revision",
            "run_label",
            "fixture_clone",
            "workload",
            "viewer",
            "filter",
            "page_size",
            "page",
            "repeat",
            "phase",
            "sql_label",
            "statements",
            "rows",
            "execute_ms",
            "fetch_ms",
            "errors",
            "sql_sample",
        ],
    )
    if runner.work_root.exists():
        shutil.rmtree(runner.work_root)
    return payload


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def combine_runs(run_dirs: list[Path], out_dir: Path) -> dict[str, Any]:
    """Combine complete, disjoint workload sections without changing their samples."""
    if not run_dirs:
        raise ValueError("At least one completed section is required")
    payloads = [(path, json.loads((path / "measurements.json").read_text(encoding="utf-8"))) for path in run_dirs]
    first = payloads[0][1]["manifest"]
    identity_fields = (
        "label",
        "revision",
        "repo",
        "fixture_path",
        "repeats",
        "python",
        "platform",
        "qt",
        "environment",
    )
    results: list[dict[str, Any]] = []
    notes: list[str] = []
    sections = []
    seen_keys: set[tuple[Any, ...]] = set()
    for path, payload in payloads:
        manifest = payload["manifest"]
        for field in identity_fields:
            if manifest.get(field) != first.get(field):
                raise ValueError(f"Section {path} has a different {field}")
        fixture = manifest.get("fixture")
        first_fixture = first.get("fixture")
        fixture_hash = fixture.get("database_sha256") if isinstance(fixture, dict) else None
        first_hash = first_fixture.get("database_sha256") if isinstance(first_fixture, dict) else None
        if fixture_hash != first_hash:
            raise ValueError(f"Section {path} has a different fixture hash")
        expected_repeats = set(range(int(manifest["repeats"])))
        by_key: dict[tuple[Any, ...], list[int]] = defaultdict(list)
        for result in payload["results"]:
            by_key[result_key(result)].append(int(result["repeat"]))
        duplicates = {key: sorted(repeats) for key, repeats in by_key.items() if len(repeats) != len(set(repeats))}
        if duplicates:
            raise ValueError(f"Section {path} has duplicate repeat ids: {duplicates}")
        incomplete = {key: sorted(repeats) for key, repeats in by_key.items() if set(repeats) != expected_repeats}
        if incomplete:
            raise ValueError(f"Section {path} has incomplete repeat sets: {incomplete}")
        keys = set(by_key)
        if seen_keys & keys:
            raise ValueError(f"Section {path} duplicates workloads from an earlier section")
        seen_keys.update(keys)
        results.extend(payload["results"])
        notes.extend(payload["manifest"].get("notes", []))
        sections.append(
            {
                "suite": manifest.get("suite", "unknown"),
                "path": str(path),
                "results": len(payload["results"]),
                "measurements_sha256": _file_sha256(path / "measurements.json"),
            },
        )
    combined_manifest = {
        field: first.get(field)
        for field in (
            "label",
            "revision",
            "repo",
            "fixture_path",
            "repeats",
            "python",
            "platform",
            "qt",
            "environment",
        )
    }
    combined_manifest.update(
        {
            "suite": "combined",
            "page_sizes": sorted(
                {size for _, payload in payloads for size in payload["manifest"].get("page_sizes", [])}
            ),
            "fixture_clone_methods": sorted({result["fixture_clone"] for result in results}),
            "results": len(results),
            "sections": sections,
        },
    )
    combined = _CombinedRunner(
        out_dir,
        Path(str(first["fixture_path"])),
        results,
        list(dict.fromkeys(notes)),
        combined_manifest,
    )
    return write_run(combined)


def _load_summary(path: Path) -> dict[str, Any]:
    return json.loads((path / "summary.json").read_text(encoding="utf-8"))


def _delta(candidate: float, baseline: float) -> float | None:
    if baseline == 0:
        return None
    return (candidate - baseline) / baseline * 100


def _available_measurements(row: dict[str, Any], before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
    """Copy only measurements that actually exist; never invent a missing baseline."""
    for prefix, summary in (("baseline", before), ("candidate", after)):
        if summary is None:
            continue
        row[f"{prefix}_revision"] = summary["revision"]
        row[f"{prefix}_wall_p50_ms"] = summary["wall_ms"]["p50"]
        row[f"{prefix}_wall_p95_ms"] = summary["wall_ms"]["p95"]
        row[f"{prefix}_statements_p50"] = summary["statement_count"]["p50"]
        row[f"{prefix}_rendered_ids_match"] = summary.get("rendered_ids_match")
        row[f"{prefix}_rendered_row_counts"] = summary.get("rendered_row_counts", [])
        row[f"{prefix}_expected_row_counts"] = summary.get("expected_row_counts", [])
    if after is not None:
        row["private_leaks"] = after["private_leaks"]


def _rendering_passed(summary: dict[str, Any]) -> bool:
    """Fail closed when a rendering workload lacks positive ID evidence."""
    if expects_rendered(summary["workload"]):
        return summary.get("rendered_ids_match") is True
    return summary.get("rendered_ids_match") is not False


def compare_runs(
    run_dirs: dict[str, Path],
    out_dir: Path,
    *,
    baseline: str = "baseline",
    candidate: str = "candidate",
) -> dict[str, Any]:
    """Compare equivalent keys and apply the budget only to plain cash pages."""
    payloads = {label: _load_summary(path) for label, path in run_dirs.items()}
    maps = {
        label: {result_key(summary): summary for summary in payload["summaries"]} for label, payload in payloads.items()
    }
    baseline_map = maps[baseline]
    candidate_map = maps[candidate]
    comparisons = []
    for key in sorted(set(baseline_map) | set(candidate_map), key=str):
        before = baseline_map.get(key)
        after = candidate_map.get(key)
        first = after if after is not None else before
        if first is None:
            continue
        row = {field: first[field] for field in KEY_FIELDS}
        _available_measurements(row, before, after)
        if before is None or after is None:
            row.update(
                {
                    "status": "candidate_only" if before is None else "baseline_only",
                    "budget_applicable": False,
                    "budget_pass": NO_BUDGET_VERDICT,
                    "ids_match": None,
                },
            )
            comparisons.append(row)
            continue
        median_delta = _delta(after["wall_ms"]["p50"], before["wall_ms"]["p50"])
        p95_delta = _delta(after["wall_ms"]["p95"], before["wall_ms"]["p95"])
        ids_match = before["ids_sha256"] == after["ids_sha256"]
        budget_applicable = after["workload"] in PLAIN_PAGE_WORKLOADS
        budget_pass = (
            median_delta is not None and p95_delta is not None and median_delta <= 10.0 and p95_delta <= 20.0
            if budget_applicable
            else NO_BUDGET_VERDICT
        )
        row.update(
            {
                "status": "compared",
                "median_delta_percent": median_delta,
                "p95_delta_percent": p95_delta,
                "ids_match": ids_match,
                "budget_applicable": budget_applicable,
                "budget_pass": budget_pass,
            },
        )
        comparisons.append(row)
    candidate_summaries = payloads[candidate]["summaries"]
    hard_gates = {
        "zero_paint_statements": all(summary["paint_statements"]["max"] == 0 for summary in candidate_summaries),
        "no_private_leaks": all(not summary["private_leaks"] for summary in candidate_summaries),
        "bounded_metadata": all(summary["metadata_statements"]["max"] <= 2 for summary in candidate_summaries),
        "equivalent_ids_match": all(row["ids_match"] for row in comparisons if row["status"] == "compared"),
        "rendered_rows_match": all(
            _rendering_passed(summary) for payload in payloads.values() for summary in payload["summaries"]
        ),
        "latency_budget": all(
            row["budget_pass"] for row in comparisons if row["status"] == "compared" and row["budget_applicable"]
        ),
    }
    result = {
        "baseline": baseline,
        "candidate": candidate,
        "budget": {
            "median_percent": 10.0,
            "p95_percent": 20.0,
            "plain_page_workloads": sorted(PLAIN_PAGE_WORKLOADS),
        },
        "hard_gates": hard_gates,
        "pass": all(hard_gates.values()),
        "runs": {label: payload["manifest"] for label, payload in payloads.items()},
        "comparisons": comparisons,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_csv(out_dir / "comparison.csv", comparisons, sorted({field for row in comparisons for field in row}))
    (out_dir / "summary.md").write_text(_markdown(result), encoding="utf-8")
    return result


def _number(value: Any) -> str:
    return "—" if value is None else f"{value:.2f}"


def _markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Hand Review certification comparison",
        "",
        f"Baseline: `{result['baseline']}`; candidate: `{result['candidate']}`.",
        "",
        "Budget scope: "
        + ", ".join(f"`{name}`" for name in result["budget"]["plain_page_workloads"])
        + " (median ≤ 10%, p95 ≤ 20%). Other workloads are reported without that budget.",
        "",
        "## Hard gates",
        "",
    ]
    lines.extend(f"- {name}: {'PASS' if passed else 'FAIL'}" for name, passed in result["hard_gates"].items())
    lines.extend(
        [
            "",
            "## Equivalent workloads",
            "",
            "| Workload | Filter | Page size | Median delta % | p95 delta % | IDs | Budget |",
            "| --- | --- | ---: | ---: | ---: | --- | --- |",
        ],
    )
    for row in result["comparisons"]:
        if row["status"] != "compared":
            continue
        budget = "n/a" if not row["budget_applicable"] else ("PASS" if row["budget_pass"] else "FAIL")
        lines.append(
            f"| {row['workload']} | {row['filter']} | {row['page_size']} | "
            f"{_number(row['median_delta_percent'])} | {_number(row['p95_delta_percent'])} | "
            f"{'match' if row['ids_match'] else 'DIFFER'} | {budget} |",
        )
    unmatched = [row for row in result["comparisons"] if row["status"] != "compared"]
    lines.extend(
        [
            "",
            "## Workloads without an equivalent baseline",
            "",
            "Missing cells are genuinely unavailable, not zero.",
            "",
            "| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |",
            "| --- | --- | ---: | --- | ---: | ---: |",
        ],
    )
    for row in unmatched:
        baseline = "—"
        if "baseline_wall_p50_ms" in row:
            baseline = f"{_number(row['baseline_wall_p50_ms'])} / {_number(row['baseline_wall_p95_ms'])}"
        candidate = "—"
        if "candidate_wall_p50_ms" in row:
            candidate = f"{_number(row['candidate_wall_p50_ms'])} / {_number(row['candidate_wall_p95_ms'])}"
        lines.append(
            f"| {row['workload']} | {row['filter']} | {row['page_size']} | {row['status']} | {baseline} | {candidate} |",
        )
    lines.append("")
    return "\n".join(lines)
