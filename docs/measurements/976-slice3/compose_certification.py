"""Compose the repository certification document from verified raw-artifact tables."""

import json
from pathlib import Path

ROOT = Path("/tmp/fpdb976-final")
TARGET = Path("/tmp/wt976c/docs/hand-review-certification-976.md")


def main() -> None:
    text = (ROOT / "certification-template.md").read_text(encoding="utf-8")
    for placeholder, filename in (
        ("{{QUERY_TABLES}}", "query-tables.md"),
        ("{{LATENCY_TABLE}}", "latency-table.md"),
        ("{{CONTROLS_TABLE}}", "controls-table.md"),
        ("{{CANDIDATE_ONLY_TABLE}}", "candidate-only-table.md"),
        ("{{VISUAL_CASES_TABLE}}", "visual-cases-table.md"),
    ):
        text = text.replace(placeholder, (ROOT / filename).read_text(encoding="utf-8").rstrip())
    results_path = ROOT / "final-results.json"
    results = json.loads(results_path.read_text(encoding="utf-8")) if results_path.exists() else {}
    text = text.replace("{{DOCS_LINK_RESULT}}", results.get("docs_links", "**PENDING** — run before commit"))
    text = text.replace(
        "{{FULL_SUITE_RESULTS}}",
        results.get("full_suites", "**PENDING** — full sequential non-Qt and Qt suites and CI results will be inserted only after their output is read."),
    )
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET}: {len(text.splitlines())} lines, {len(text.encode())} bytes")


if __name__ == "__main__":
    main()
