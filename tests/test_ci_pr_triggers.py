"""Stacked Codex pull requests and newly ready drafts must run CI."""

from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"


def test_stacked_codex_prs_trigger_ci() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    pull_request = workflow.split("\n  pull_request:\n", 1)[1].split("\n  workflow_dispatch:", 1)[0]
    assert "'codex/**'" in pull_request
    assert "types: [ opened, reopened, synchronize, ready_for_review ]" in pull_request
