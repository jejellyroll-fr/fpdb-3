import datetime as dt
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "project_sync", os.environ.get("PROJECT_SYNC_MODULE", Path(__file__).parents[1] / "tools/project_sync.py")
)
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def item(state="OPEN", reason=None, **values):
    return {
        "id": "item",
        "archived": False,
        "values": values,
        "content": {
            "__typename": "Issue",
            "number": 42,
            "state": state,
            "stateReason": reason,
            "closedAt": "2026-12-29T01:00:00Z",
            "repository": {"nameWithOwner": sync.REPO},
        },
    }


def active(draft=False, changes=False):
    return {"draft": draft, "changes_requested": changes, "number": 7}


def test_mentions_do_not_trigger_writes():
    assert sync.decide(item(Phase="Backlog"), {"mentions": [7]}) == []


def test_intermediate_or_stale_delivery_cannot_certify():
    assert sync.decide(item(Phase="En cours"), {"intermediate": True, "stale_sha": True}) == []
    assert sync.decide(item(Phase="En cours"), {"delivery": {"certified": False}})[0][1] == "À certifier"


def test_multiple_prs_and_reviews():
    assert sync.decide(item(Phase="Backlog"), {"active": [active(), active(draft=True)]})[0][1] == "En cours"
    assert sync.decide(item(Phase="En cours"), {"active": [active(changes=True)]}) == []
    assert sync.decide(item(Phase="En cours"), {"active": [active()]})[0][1] == "En revue"
    assert sync.decide(item(Phase="En cours"), {"active": [active()], "delivery": {"certified": True}})[0][0] == "Phase"


def test_certification_requires_separate_proof():
    changes = sync.decide(item(Phase="À certifier"), {"delivery": {"certified": True}, "ci": "verte"})
    assert {c[0] for c in changes} == {"Certification", "Clôture candidate"}
    assert not sync.decide(item(Phase="À certifier"), {"delivery": {"certified": False}})


@pytest.mark.parametrize(
    "values",
    [
        {"Nature": "épic"},
        {"Nature": "parent"},
        {"Exception manuelle": "Oui"},
        {"Blocage": "hold"},
        {"Certification": "réserves"},
        {"Phase": "unknown"},
    ],
)
def test_manual_and_parent_protection(values):
    assert sync.decide(item(**values), {"active": [active()], "delivery": {"certified": True}}) == []
    assert sync.decide(item("CLOSED", "COMPLETED", **values), {}) == []


def test_closed_reason_and_no_issue_closure():
    assert sync.decide(item("CLOSED", "COMPLETED", Phase="Backlog"), {})[0][:2] == ("Phase", "Terminé")
    assert not sync.decide(item("CLOSED", "NOT_PLANNED", Phase="Backlog"), {})
    assert not sync.decide(item("CLOSED", "COMPLETED", Phase="Terminé"), {})
    assert all(c[0] in sync.FIELDS and c[0] != "Status" for c in sync.decide(item(), {"delivery": {"certified": True}}))


@pytest.mark.parametrize(
    "day,hours", [(dt.date(2026, 3, 29), 23), (dt.date(2026, 10, 25), 25), (dt.date(2026, 12, 29), 24)]
)
def test_paris_day(day, hours):
    a, b = sync.paris_window(day)
    assert (b - a).total_seconds() == hours * 3600


def test_cancelled_and_rerun(monkeypatch):
    config = {"required_checks": [{"name": "test", "app_id": 1}]}
    runs = [
        {"id": 1, "name": "test", "app": {"id": 1}, "head_sha": "abc", "status": "completed", "conclusion": "cancelled"}
    ]
    monkeypatch.setattr(sync, "command", lambda *a: {"check_runs": runs})
    assert sync.ci_observation("abc", config) == "annulée"
    runs.append({**runs[0], "id": 2, "conclusion": "success"})
    assert sync.ci_observation("abc", config) == "verte"
    assert sync.ci_observation("other", config) == "en attente"
    config["required_checks"].append({"name": "missing", "app_id": 1})
    runs.append({**runs[0], "id": 3, "conclusion": "cancelled"})
    assert sync.ci_observation("abc", config) == "annulée"


def test_delivery_rejects_stale_sha_and_scope(monkeypatch):
    config = {
        "deliveries": {"42": {"approved_by": "reviewer", "scope": "scope", "sha": "a" * 40, "prs": [7]}},
        "target_branch": "development",
        "certification_checks": [],
    }
    monkeypatch.setattr(
        sync,
        "command",
        lambda path: (
            {"merged_at": "date", "merge_commit_sha": "b" * 40} if "/pulls/" in path else {"status": "diverged"}
        ),
    )
    assert sync.verified_delivery(42, item(**{"Périmètre suivi": "scope"}), config) is None
    assert sync.verified_delivery(42, item(**{"Périmètre suivi": "other"}), config) is None


def test_old_integrated_sha_cannot_certify(monkeypatch):
    config = {
        "deliveries": {"42": {"approved_by": "reviewer", "scope": "scope", "sha": "a" * 40, "prs": [7]}},
        "target_branch": "development",
        "certification_checks": [],
    }
    monkeypatch.setattr(
        sync,
        "command",
        lambda path: {"merged_at": "date", "merge_commit_sha": "b" * 40} if "/pulls/" in path else {"status": "ahead"},
    )
    assert sync.verified_delivery(42, item(**{"Périmètre suivi": "scope"}), config) is None


def test_pagination_and_incomplete(monkeypatch):
    pages = [
        {"x": {"nodes": [1], "pageInfo": {"hasNextPage": True, "endCursor": "a"}}},
        {"x": {"nodes": [2], "pageInfo": {"hasNextPage": False}}},
    ]
    monkeypatch.setattr(sync, "graphql", lambda *a, **k: pages.pop(0))
    assert list(sync.connection("query", ["x"])) == [1, 2]
    with pytest.raises(sync.Failure):
        sync.normalize_item({"fieldValues": {"pageInfo": {"hasNextPage": True}}})


def test_project_collection_includes_archived_and_active(monkeypatch):
    def connection(query, path):
        assert "archivedStates:[ARCHIVED,NOT_ARCHIVED]" in query
        assert path == ["node", "items"]
        return []

    monkeypatch.setattr(sync, "connection", connection)
    assert sync.project_items() == []


def test_graphql_errors_even_on_success(monkeypatch):
    monkeypatch.setattr(
        sync.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout='{"errors":[{"message":"denied"}]}', stderr=""),
    )
    with pytest.raises(sync.Failure):
        sync.command("graphql")


def test_concurrent_edit_never_overwritten(monkeypatch, tmp_path):
    before = item(Phase="Backlog")
    monkeypatch.setattr(sync, "read_item", lambda _: item(Phase="Backlog", Blocage="human"))
    monkeypatch.setattr(sync, "mutate", lambda *a, **k: pytest.fail("unexpected write"))
    with pytest.raises(sync.Failure):
        sync.apply_changes(
            [
                {
                    "kind": "field",
                    "issue": 42,
                    "item_id": "item",
                    "before": before,
                    "field": "Phase",
                    "old": "Backlog",
                    "new": "Terminé",
                }
            ],
            {"Phase": {"id": "field", "options": [{"name": "Terminé", "id": "t"}]}},
            tmp_path / "journal",
            10,
        )


def test_idempotence_and_historical_add_guard():
    config = {
        "excluded_issues": [],
        "deliveries": {},
        "work": {},
        "new_issues_since": "2026-12-29T14:00:00Z",
        "reconcile_closed_since": "2026-12-28T23:00:00Z",
    }
    fields = {"Phase": {"options": [{"name": "Terminé", "id": "done"}]}}
    closed = item("CLOSED", "COMPLETED", Phase="Terminé")
    assert sync.plan_changes([closed], {}, {}, config, fields)[0] == []
    issue = {"state": "open", "created_at": "2020", "node_id": "id", "updated_at": "2020"}
    changes, reviews = sync.plan_changes([], {42: issue}, {}, config, fields)
    assert not changes and reviews
    closed["archived"] = True
    closed["values"]["Phase"] = "Backlog"
    assert sync.plan_changes([closed], {}, {}, config, fields)[0] == []


def test_add_requires_open_event_or_explicit_review():
    config = {
        "excluded_issues": [],
        "work": {},
        "deliveries": {},
        "new_issues_since": "2026-12-29T14:00:00Z",
        "reconcile_closed_since": "2026-12-28T23:00:00Z",
    }
    issue = {"state": "open", "created_at": "2026-12-29T15:00:00Z", "updated_at": "now", "node_id": "id"}
    assert not sync.plan_changes([], {42: issue}, {}, config, {})[0]
    changes, _ = sync.plan_changes([], {42: issue}, {}, config, {}, opened_issue=42)
    assert changes[0]["kind"] == "add"
    archived = item(Phase="Backlog")
    archived["archived"] = True
    assert not sync.plan_changes([archived], {42: issue}, {}, config, {}, opened_issue=42)[0]


def test_protected_content_is_added_without_phase_and_remains_manual():
    config = {
        "excluded_issues": [], "work": {}, "deliveries": {},
        "protected_content_ids": ["epic-id"],
        "new_issues_since": "2026-12-29T14:00:00Z",
        "reconcile_closed_since": "2026-12-28T23:00:00Z",
    }
    issue = {"state": "open", "created_at": "2020", "updated_at": "now", "node_id": "epic-id"}
    changes, _ = sync.plan_changes([], {42: issue}, {42: [active()]}, config, {}, {42}, True, True)
    assert changes[0]["kind"] == "add" and changes[0]["initial"] is None
    existing = item(Phase="Backlog")
    existing["content"]["id"] = "epic-id"
    assert not sync.plan_changes([existing], {42: issue}, {42: [active()]}, config, {})[0]


def test_approved_plan_rejects_drift():
    changes = [{"issue": 42, "kind": "add", "initial": None}]
    approved = {"project": sync.PROJECT, "changes": changes}
    sync.validate_approved_plan(approved, changes)
    with pytest.raises(sync.Failure):
        sync.validate_approved_plan(approved, [{**changes[0], "initial": "Backlog"}])
    with pytest.raises(sync.Failure):
        sync.validate_approved_plan(approved, [*changes, {"issue": 43}])


def test_absence_summary_hides_private_identifiers():
    reviews = [{"issue": 42, "reason": "Absence à vérifier avant ajout"}]
    assert "#42" in sync.absence_summary(reviews, True)
    assert "42" not in sync.absence_summary(reviews, False)


def test_resolved_delivery_rechecks_head_ancestry_and_application(monkeypatch):
    head = "a" * 40
    selector = {"name": "business", "app_id": 1}
    config = {
        "deliveries": {"42": {"approved_by": "reviewer", "scope": "scope", "prs": [7],
                               "resolve_head": True, "certification_check": selector}},
        "target_branch": "development", "certification_checks": [selector],
    }
    runs = [
        {"id": 1, "name": "business", "app": {"id": 1}, "head_sha": head, "status": "completed", "conclusion": "success"},
        {"id": 2, "name": "business", "app": {"id": 2}, "head_sha": head, "status": "completed", "conclusion": "success"},
    ]
    def command(path):
        if "/commits/development" in path:
            return {"sha": head}
        if "/pulls/" in path:
            return {"merged_at": "date", "merge_commit_sha": "b" * 40}
        if "/check-runs/" in path:
            return next(r for r in runs if r["id"] == int(path.rsplit("/", 1)[1]))
        return {"status": "identical" if path.endswith("development") else "ahead"}
    monkeypatch.setattr(sync, "command", command)
    monkeypatch.setattr(sync, "check_runs", lambda _: runs)
    scoped = item(**{"Périmètre suivi": "scope"})
    assert sync.verified_delivery(42, scoped, config)["certified"]
    runs.append({**runs[0], "id": 3, "conclusion": "failure"})
    assert not sync.verified_delivery(42, scoped, config)["certified"]
    monkeypatch.setattr(sync, "command", lambda path: {"sha": head} if "/commits/" in path else
                        {"merged_at": "date", "merge_commit_sha": "b" * 40} if "/pulls/" in path else {"status": "diverged"})
    assert sync.verified_delivery(42, scoped, config) is None


def test_revalidation_rejects_changed_pr(monkeypatch):
    change = {"kind": "field", "issue": 42, "field": "Phase", "before": item(), "evidence": {"active": [active()]}}
    monkeypatch.setattr(sync, "linked_prs", lambda: {42: [active(draft=True)]})
    with pytest.raises(sync.Failure):
        sync.revalidate_evidence(change, {"work": {}, "deliveries": {}})


def test_limit_prevents_all_writes(monkeypatch, tmp_path):
    monkeypatch.setattr(sync, "mutate", lambda *a, **k: pytest.fail("unexpected write"))
    with pytest.raises(sync.Failure):
        sync.apply_changes([{"kind": "add"}], {}, tmp_path / "journal", 1)


def test_explicit_closed_confirmation_preserves_other_fields():
    config = {
        "excluded_issues": [],
        "work": {},
        "deliveries": {},
        "new_issues_since": "2026-12-29T14:00:00Z",
        "reconcile_closed_since": "2026-12-28T23:00:00Z",
    }
    fields = {"Phase": {"options": [{"name": "Terminé", "id": "done"}]}}
    protected = item("CLOSED", "COMPLETED", Phase="Backlog", **{"Exception manuelle": "Oui", "Blocage": "hold"})
    assert not sync.plan_changes([protected], {}, {}, config, fields, {42})[0]
    assert not sync.plan_changes([protected], {}, {}, config, fields, {42}, confirm_closed=True)[0]
    protected["values"] = {"Phase": "Backlog"}
    changes, _ = sync.plan_changes([protected], {}, {}, config, fields, {42}, confirm_closed=True)
    assert [(c["field"], c["new"]) for c in changes] == [("Phase", "Terminé")]
    protected["content"]["state"] = "OPEN"
    assert not sync.plan_changes([protected], {}, {}, config, fields, {42}, confirm_closed=True)[0]


def test_restore_never_overwrites_human_change(monkeypatch, tmp_path):
    journal = tmp_path / "journal"
    sync.journal_write(
        journal, {"event": "verified", "item_id": "item", "field": "Phase", "old": "Backlog", "new": "Terminé"}
    )
    monkeypatch.setattr(sync, "read_item", lambda _: item(Phase="Prêt"))
    with pytest.raises(sync.Failure):
        sync.restore(journal, {"Phase": {"id": "field", "options": [{"name": "Backlog", "id": "b"}]}}, "item", "Phase")


def test_restore_is_idempotent(monkeypatch, tmp_path):
    journal = tmp_path / "journal"
    sync.journal_write(
        journal,
        {
            "event": "verified",
            "item_id": "item",
            "field": "Phase",
            "old": "Backlog",
            "new": "Terminé",
            "operation": "sync",
        },
    )
    values = {"Phase": "Terminé"}
    writes = []
    monkeypatch.setattr(sync, "read_item", lambda _: {"values": values})

    def fake_set(item_id, field, old, new, fields, path, operation):
        writes.append(new)
        values[field] = new
        sync.journal_write(
            path,
            {"event": "verified", "item_id": item_id, "field": field, "old": old, "new": new, "operation": operation},
        )

    monkeypatch.setattr(sync, "set_field", fake_set)
    sync.restore(journal, {}, "item", "Phase")
    sync.restore(journal, {}, "item", "Phase")
    assert writes == ["Backlog"]


def test_output_plan_cannot_replace_the_reviewed_plan(tmp_path):
    approved = tmp_path / "approved.json"
    approved.write_text('{"changes": []}')
    alias = tmp_path / "alias.json"
    alias.hardlink_to(approved)
    for output in (approved, alias):
        with pytest.raises(SystemExit) as exc:
            sync.main(["--apply", "--journal", str(tmp_path / "journal"), "--plan", str(output),
                       "--approved-plan", str(approved)])
        assert exc.value.code == 2
        assert approved.read_text() == '{"changes": []}'
