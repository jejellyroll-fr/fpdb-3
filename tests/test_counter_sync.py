"""Offline policy regressions for scoped project reconciliation."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "project_sync", os.environ.get("PROJECT_SYNC_MODULE", ROOT / "tools/project_sync.py")
)
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
SHA = "a" * 40
SCOPE = "ticket-42"
DRAFT = {"number": 8, "draft": True, "changes_requested": False}
STALE = {"Phase": "À certifier", "Certification": "validée", "CI": "verte", "Clôture candidate": "À examiner"}


@pytest.fixture
def plan(monkeypatch):
    cfg = json.loads((ROOT / "tools/project_sync.json").read_text())
    opts = ["Terminé", "Backlog", "En cours", "En revue", "À certifier", "validée", "À examiner",
            "échec", "verte", "à vérifier"]
    fields = {k: {"id": k, "options": [{"name": v, "id": v} for v in opts]} for k in sync.FIELDS}

    def run(values, state="OPEN", draft=False, partial=False, delivery=False, red=False):
        card = {"id": "card", "archived": False, "values": {"Périmètre suivi": SCOPE, **values}, "content": {
            "__typename": "Issue", "number": 42, "state": state, "repository": {"nameWithOwner": sync.REPO},
            "stateReason": "COMPLETED" if state == "CLOSED" else "REOPENED",
            "closedAt": "2026-12-29T04:30:00Z" if state == "CLOSED" else None}}
        scope = {"scope": SCOPE, "approved_by": "reviewer"}
        if partial:
            cfg["work"] = {"42": {**scope, "prs": [7]}}
        if delivery:
            cfg["deliveries"] = {"42": {**scope, "sha": SHA, "prs": [9], "certification_check_id": 11}}
            cfg["certification_checks"] = [{"name": "scope-test", "app_id": 1}]
            cfg["required_checks"] = [{"name": "CI", "app_id": 1}]
        good = {"name": "scope-test", "head_sha": SHA, "id": 11, "app": {"id": 1},
                "status": "completed", "conclusion": "success"}
        ci = {**good, "name": "CI", "id": 12, "conclusion": "failure" if red else "success"}

        def response(route):
            if "/pulls/" in route:
                return {"merged_at": "2026-12-29T01:00:00Z", "state": "closed", "merge_commit_sha": "b" * 40}
            if "/compare/" in route:
                return {"status": "identical" if route.endswith("...development") else "ahead"}
            if "/check-runs/11" in route:
                return good
            if "/check-runs?" in route:
                return {"check_runs": [good, ci]}
            raise AssertionError(route)

        monkeypatch.setattr(sync, "command", response)
        changes, reviews = sync.plan_changes([card], {}, {42: [DRAFT]} if draft else {}, cfg, fields)
        assert all(c["issue"] == 42 and c["field"] in sync.FIELDS for c in changes)
        assert all(r["issue"] == 42 for r in reviews)
        return {c["field"]: c["new"] for c in changes}, reviews

    return run


def test_closed_control(plan):
    assert plan({"Phase": "En cours"}, state="CLOSED") == ({"Phase": "Terminé"}, [])


def test_protected_control(plan):
    changes, _ = plan({"Phase": "En cours", "Exception manuelle": "oui"}, state="CLOSED")
    assert changes == {}


def test_reopened_with_draft_needs_reconciliation_or_review(plan):
    changes, reviews = plan({"Phase": "Terminé"}, draft=True)
    assert changes == {"Phase": "En cours"} or any(
        r["issue"] == 42 and "rouvert" in r["reason"].lower() for r in reviews
    )


def test_active_work_requires_review_of_stale_candidate(plan):
    changes, reviews = plan(STALE, draft=True)
    assert changes == {"Phase": "En cours"}
    assert any(r["issue"] == 42 and "candidat" in r["reason"].lower()
               and "périm" in r["reason"].lower() for r in reviews)


def test_partial_work_cannot_be_silently_certified(plan):
    changes, reviews = plan({"Phase": "En cours"}, partial=True, delivery=True)
    assert changes == {"Phase": "En cours"} or changes == {}
    assert any(r["issue"] == 42 and "partiel" in r["reason"].lower()
               and "7" in r["reason"] for r in reviews)


def test_partial_work_reviews_stale_candidate(plan):
    changes, reviews = plan(STALE, partial=True)
    assert changes == {"Phase": "En cours"}
    assert any(r["issue"] == 42 and "candidat" in r["reason"].lower() for r in reviews)


def test_failed_ci_needs_review_before_candidacy(plan):
    changes, reviews = plan({"Phase": "En cours"}, delivery=True, red=True)
    assert changes.get("CI") == "échec"
    assert changes.get("Certification") == "validée"
    assert "Clôture candidate" not in changes
    assert any(r["issue"] == 42 and "CI" in r["reason"] and "échec" in r["reason"] for r in reviews)


def test_reopened_completed_issue_refreshes_failed_ci(plan):
    changes, reviews = plan({"Phase": "Terminé", "CI": "verte"}, delivery=True, red=True)
    assert changes == {"Phase": "À certifier", "Certification": "validée", "CI": "échec"}
    assert any(r["issue"] == 42 and "CI échec" in r["reason"] for r in reviews)


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([], "en attente"),
        ([{"id": 1, "app": {"id": 2}}], "en attente"),
        ([{"id": 1, "head_sha": "b" * 40}], "en attente"),
        ([{"id": 1, "conclusion": "cancelled"}], "annulée"),
        ([{"id": 1, "status": "in_progress", "conclusion": None}], "en cours"),
        ([{"id": 1, "conclusion": "success"}, {"id": 2, "conclusion": "failure"}], "échec"),
        ([{"id": 1, "conclusion": "failure"}, {"id": 2, "conclusion": "success"}], "verte"),
    ],
)
def test_required_checks_need_exact_sha_application_and_latest_run(monkeypatch, runs, expected):
    base = {"name": "CI", "head_sha": SHA, "app": {"id": 1}, "status": "completed", "conclusion": "success"}
    monkeypatch.setattr(sync, "check_runs", lambda sha: [{**base, **run} for run in runs])
    assert sync.ci_observation(SHA, {"required_checks": [{"name": "CI", "app_id": 1}]}) == expected
    assert sync.ci_observation(SHA, {"required_checks": []}) is None


def test_reconciliation_is_idempotent_after_verified_delivery(plan):
    changes, _ = plan({"Phase": "En cours"}, delivery=True)
    assert changes == {"Phase": "À certifier", "Certification": "validée", "CI": "verte",
                       "Clôture candidate": "À examiner"}
    assert plan(changes, delivery=True) == ({}, [])
