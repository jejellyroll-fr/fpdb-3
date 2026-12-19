"""Package the curated #976 slice-3 evidence on the companion docs worktree."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

FINAL = Path("/tmp/fpdb976-final")
VISUAL = Path("/tmp/fpdb976-visual")
FIXTURE = Path("/tmp/fpdb976-fixture-full")
RED = Path("/tmp/fpdb976-red-base")
DOCS = Path("/tmp/wt976c-docs")
MEASUREMENTS = DOCS / "docs/measurements/976-slice3"
SCREENSHOTS = DOCS / "docs/screenshots/976-slice3"
RUNS = ("baseline", "parent", "control", "candidate", "control_repeat")
FINAL_SUPPLEMENTAL = (
    "supplemental-offscreen",
    "supplemental-offscreen-small-final-2",
    "supplemental-offscreen-tournament-small-scrolled",
    "supplemental-simulated-dpr2",
    "supplemental-native-retina-final-2",
    "supplemental-native-tournament-scrolled-2",
    "supplemental-baseline",
    "supplemental-baseline-native-2",
)
FAILED_SUPPLEMENTAL = (
    "supplemental-native-retina",
    "supplemental-baseline-native",
    "supplemental-native-tournament-scrolled",
)
AUDITS = ("audit-hand-viewer", "audit-tourney-viewer", "audit-baseline-hand-viewer")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy(source: Path, destination: Path) -> None:
    if not source.exists():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_tree_files(source: Path, destination: Path, *, images_only: bool = False) -> None:
    if not source.exists():
        return
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(source)
        if "work" in relative.parts or "workspaces" in relative.parts or "__pycache__" in relative.parts:
            continue
        if images_only and path.suffix.lower() != ".png" and path.name != "manifest.json":
            continue
        copy(path, destination / relative)


def compress(source: Path, destination: Path) -> dict[str, Any]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as input_stream, destination.open("wb") as raw_output:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_output, mtime=0) as output:
            shutil.copyfileobj(input_stream, output, length=1024 * 1024)
    return {
        "source": str(source),
        "original_bytes": source.stat().st_size,
        "original_sha256": sha256(source),
        "compressed_bytes": destination.stat().st_size,
        "compressed_sha256": sha256(destination),
    }


def main() -> None:
    for target in (MEASUREMENTS, SCREENSHOTS):
        if target.exists():
            shutil.rmtree(target)
    MEASUREMENTS.mkdir(parents=True)
    SCREENSHOTS.mkdir(parents=True)

    root_files = (
        "fixture-validation.json", "infrastructure.json", "environment-limitations.json",
        "backend-probe.json", "display-probe.json", "import-provenance.json", "load-summary.json",
        "hard-gates-validation.json", "repeat-validation.json", "render-validation.json", "report-validation.json",
        "review-fixes.json", "duplicate-matrix-finding.json",
        "visual-summary.json", "query-tables.md", "latency-table.md", "candidate-only-table.md", "controls-table.md",
        "visual-cases-table.md", "build_report.py", "validate_hard_gates.py",
        "import_provenance.py", "compose_certification.py",
        "final-results.json", "package_artifacts.py",
    )
    for name in root_files:
        copy(FINAL / name, MEASUREMENTS / name)
    copy(FINAL / "certification-template.md", MEASUREMENTS / "certification-template.txt")
    for name in ("fixture-manifest.json", "schema.sql"):
        copy(FIXTURE / name, MEASUREMENTS / "fixture" / name)

    compression: list[dict[str, Any]] = []
    for run in RUNS:
        combined = FINAL / run / "combined"
        for name in ("measurements.csv", "queries.csv", "summary.json", "run-manifest.json"):
            copy(combined / name, MEASUREMENTS / "runs" / run / "combined" / name)
        sections = FINAL / run / "sections"
        if not sections.exists():
            continue
        for section in sorted(sections.iterdir()):
            if not section.is_dir():
                continue
            destination = MEASUREMENTS / "runs" / run / "sections" / section.name
            for name in ("measurements.csv", "queries.csv", "summary.json", "run-manifest.json"):
                copy(section / name, destination / name)
            raw = section / "measurements.json"
            if raw.exists():
                record = compress(raw, destination / "measurements.json.gz")
                record.update({"run": run, "section": section.name})
                compression.append(record)

    for comparison in sorted(FINAL.glob("comparison-*")):
        if not comparison.is_dir():
            continue
        for name in ("comparison.json", "comparison.csv", "summary.md"):
            copy(comparison / name, MEASUREMENTS / "comparisons" / comparison.name / name)

    log_names = (
        "targeted-backend.log", "targeted-qt.log", "hud-deck-wiring.log",
        "ruff-check.log", "ruff-format.log", "mypy-application.log",
        "mypy-certification.log", "pyright.log", "pyright-hud.log",
        "update-pot.log", "todo-inventory.log", "check-docs-links.log",
        "full-nonqt.log", "full-qt.log", "full-nonqt-stopped-at-15-percent.log",
        "duplicate-repeat-red.log", "matrix-test-red.log", "matrix-test-fixed-precheck.log",
        "tooling-after-duplicate-fix.log", "check-docs-links-docs-branch.log",
        "combine.log", "comparisons.log", "hard-gates-validation.log",
        "pylint-certification-pythonpath.log", "pylint-certification-clean.log", "pylint-tests.log",
        "bandit-certification.log", "bandit-certification-clean.log",
        "render-gate-red.log", "render-gate-green.log", "harness-review-red.log", "harness-review-green.log",
    )
    for name in log_names:
        copy(FINAL / name, MEASUREMENTS / "logs" / name)
    copy_tree_files(FINAL / "measure-logs", MEASUREMENTS / "logs/measure-logs")
    red_names = (
        "tooling-final.log", "qt-final.log", "tooling-direct-base.log",
        "qt-direct-base.log", "ruff-current-base.log", "ruff.log",
    )
    for name in red_names:
        copy(RED / name, MEASUREMENTS / "logs/red-base" / name)

    copy(VISUAL / "annotations-manifest.json", SCREENSHOTS / "annotations-manifest.json")
    for name in ("seed_annotations.py", "capture_viewers.py"):
        copy(VISUAL / name, SCREENSHOTS / name)
    for name in AUDITS:
        copy_tree_files(VISUAL / name, SCREENSHOTS / "audits" / name)
    for name in FINAL_SUPPLEMENTAL:
        copy_tree_files(VISUAL / name, SCREENSHOTS / "supplemental" / name, images_only=True)
        copy(VISUAL / f"{name}.log", SCREENSHOTS / "supplemental" / name / "capture.log")
    for name in FAILED_SUPPLEMENTAL:
        destination = SCREENSHOTS / "failed-attempts" / name
        copy(VISUAL / name / "manifest.json", destination / "manifest.json")
        copy(VISUAL / f"{name}.log", destination / "capture.log")
    for name in ("crop-cash-annotations-native", "crop-tournament-annotations-native"):
        copy_tree_files(VISUAL / name, SCREENSHOTS / "crops" / name, images_only=True)

    report = DOCS / "docs/hand-review-certification-976.md"
    copy(Path("/tmp/wt976c/docs/hand-review-certification-976.md"), report)

    (MEASUREMENTS / "README.md").write_text(
        """# #976 slice-3 measurement artifacts

**Verdict: NOT CERTIFIED.** Bounded-query, exact-ID, zero-paint-query and
privacy gates pass. The declared latency budget fails on 1 of 21 applicable
rows. Visual audits fail. Local PostgreSQL/MySQL integration is NOT VERIFIED.

- `runs/<run>/combined/`: raw combined CSVs, summaries and run manifests.
- `runs/<run>/sections/`: raw per-section CSVs and manifests plus deterministic
  `measurements.json.gz`. `compression-manifest.json` records each original
  byte count and SHA-256, so compression can be verified without trusting this
  package's summaries.
- `comparisons/`: every baseline/candidate/control comparison, including all
  latency exceedances and candidate-only rows.
- `fixture/`: generator manifest and schema. The 265 MB synthetic database is
  deliberately excluded; seed 976 and the committed generator reproduce it.
- `logs/`: targeted, static, full-suite and red-on-base output actually read.
- `artifact-manifest.json`: path, byte count and SHA-256 for every curated file.
- `exclusions.json`: working databases, smoke/superseded captures and failed
  single-process runs excluded from this curated package.

The report generator and independent hard-gate/import probes are included.
Wall-clock measurements are evidence artifacts, not correctness-suite tests.
""",
        encoding="utf-8",
    )
    (SCREENSHOTS / "README.md").write_text(
        """# #976 slice-3 visual evidence

**Visual verdict: FAIL.** These are synthetic captures, not real player data.
The `audits/` directories are fpdb-visual-qa skill outputs. The
`supplemental/` directories are real-viewer capture harness output and are
explicitly **not** skill audits. `failed-attempts/` contains manifests and logs
only for NOT VERIFIED attempts; their images are not presented as evidence.

Native Cocoa DPR 2 captures reached 2800×1640 physical pixels from a 1400×820
logical window. Simulated DPR 2 is labelled separately and is not
physical-display evidence. Every final supplemental case and every failed attempt is
listed in the report's per-case appendix and in the raw manifests.

Representative native crops (both are from cases with recorded FAIL verdicts):

- [Cash Annotations, French, native Retina](crops/crop-cash-annotations-native/cash-dark_teal-fr_FR-1400x820-selected-native.png)
- [Tournament Annotations after horizontal scrolling, French, native Retina](crops/crop-tournament-annotations-native/tournament-dark_teal-fr_FR-1400x820-annotations-scrolled-native.png)

The tournament column is offscreen by default and reached through public
horizontal scrolling. Selection contrast fails in both themes and is identical
on baseline controls. See `docs/hand-review-certification-976.md` for all
findings, measurements, NOT VERIFIED cases, and maintainer decisions remaining.
""",
        encoding="utf-8",
    )

    excluded = {
        "fixture_database": str(FIXTURE / "fixture.sqlite3"),
        "fixture_reason": "265 MB synthetic database excluded; deterministic generator, seed, schema, row counts and hashes are published",
        "visual_workspaces": "all workspaces/, work/, demo database directories, __pycache__ and smoke/superseded captures excluded",
        "failed_attempt_images": "failed NOT VERIFIED attempts publish manifests and logs only, not misleading images",
        "single_process_runs": [
            "/tmp/fpdb976-measure-full-control (exit -15, no artifacts)",
            "/tmp/fpdb976-measure-full-baseline (pilot, superseded by section layout)",
        ],
        "duplicate_matrix_runs": "/tmp/fpdb976-final-duplicate excluded after repeat validation found two 40-sample cells per run; finding and red tests published, stale raw runs not published",
        "pre_review_measurements": "/tmp/fpdb976-final-pre-review excluded after the deletion-population and rendered-row review findings; superseded raw runs are not published as final",
        "accidental_parent_non_core_cash_pages": "/tmp/fpdb976-final-pre-review/parent-cash-pages-not-core excluded because the parent has no approved core cash-pages workload",
        "mixed_head_candidate_launches": "/tmp/fpdb976-final-pre-review/candidate-mixed-revision excluded; final candidate sections were rerun in the detached application-base worktree with only certification tools overlaid",
        "superseded_visual_directories": sorted(
            path.name for path in VISUAL.iterdir()
            if path.is_dir()
            and path.name not in set(AUDITS) | set(FINAL_SUPPLEMENTAL) | set(FAILED_SUPPLEMENTAL)
            and path.name not in {"crop-cash-annotations-native", "crop-tournament-annotations-native", "demo"}
        ),
    }
    (MEASUREMENTS / "compression-manifest.json").write_text(
        json.dumps(compression, indent=2) + "\n", encoding="utf-8"
    )
    (MEASUREMENTS / "exclusions.json").write_text(
        json.dumps(excluded, indent=2) + "\n", encoding="utf-8"
    )

    artifacts = []
    for root in (MEASUREMENTS, SCREENSHOTS):
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.name != "artifact-manifest.json":
                artifacts.append({
                    "path": str(path.relative_to(DOCS)),
                    "bytes": path.stat().st_size,
                    "sha256": sha256(path),
                })
    if report.exists():
        artifacts.append({"path": str(report.relative_to(DOCS)), "bytes": report.stat().st_size, "sha256": sha256(report)})
    manifest = {
        "issue": 976,
        "slice": 3,
        "verdict": "NOT CERTIFIED: query/privacy gates pass; latency and visual fail; local PostgreSQL/MySQL NOT VERIFIED",
        "artifact_count": len(artifacts),
        "total_bytes": sum(item["bytes"] for item in artifacts),
        "artifacts": artifacts,
    }
    (MEASUREMENTS / "artifact-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: value for key, value in manifest.items() if key != "artifacts"}, indent=2))
    print(f"compressed raw sections: {len(compression)}")


if __name__ == "__main__":
    main()
