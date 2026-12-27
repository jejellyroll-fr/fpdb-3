"""Synthetic, offline campaign coordination scenarios."""

import json
from unittest.mock import patch

import pytest

from tools.campaign_coordination import (
    CollectionError,
    GitHub,
    Snapshot,
    audit,
    classify,
    exit_code,
    premerge,
    records,
)


def pull(n, state="closed", merged=False, head=None, base=None, repo="org/project", body=""):
    return {
        "number": n,
        "state": state,
        "merged_at": "2026-12-10" if merged else None,
        "closed_at": "2026-12-10" if state == "closed" else None,
        "merge_commit_sha": str(n).zfill(40) if merged else "f" * 40,
        "html_url": f"https://github.com/{repo}/pull/{n}",
        "body": body,
        "draft": False,
        "user": {"login": "author"},
        "head": {"ref": head or f"topic-{n}", "repo": {"full_name": repo}},
        "base": {"ref": base or "development", "repo": {"full_name": repo}},
    }


def marker(record):
    return "<!-- campaign-coordination:v1\n" + json.dumps(record) + "\n-->"


def data(pulls):
    return {
        "complete": True,
        "pulls": pulls,
        "events": {str(p["number"]): [] for p in pulls},
        "comments": {str(p["number"]): [] for p in pulls},
        "files": {str(p["number"]): [f"file-{p['number']}"] for p in pulls},
        "contains": {},
    }


def verification(ids):
    return {
        "kind": "verification",
        "complete": True,
        "verified_by": "reviewer",
        "replacements": ids,
        "integrated": {str(n): str(n).zfill(40) for n in ids},
        "requirements": [
            {
                "requirement": f"behavior {n}",
                "code": f"module-{n}",
                "test": f"test-{n}",
                "proof": f"CI {n}",
                "replacement": n,
            }
            for n in ids
        ],
    }


@pytest.mark.parametrize("_scenario,deleted", [("no replacement", False), ("base removed", True)])
def test_closed_without_proof(_scenario, deleted):
    d = data([pull(1)])
    if deleted:
        d["events"]["1"] = [{"event": "base_ref_deleted"}]
    result = classify(Snapshot(d), d["pulls"][0])
    assert result["status"] == "à examiner"
    assert result["base_ref_deleted"] is deleted


@pytest.mark.parametrize("ids", [[2], [2, 3]], ids=["single or semantic or identical patch", "distributed"])
def test_verified_requires_complete_attestation_and_ancestry(ids):
    d = data([pull(1)] + [pull(n, merged=True) for n in ids])
    d["comments"]["1"] = [{"user": {"login": "reviewer"}, "body": marker(verification(ids))}]
    for n in ids:
        d["contains"][str(n).zfill(40) + ":development"] = True
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "reprise vérifiée"
    d["comments"]["1"][0]["user"]["login"] = "someone-else"
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "à examiner"


def test_open_replacement_is_pending_and_patch_or_title_is_insufficient():
    d = data([pull(1, body="Replaced by #2"), pull(2, state="open")])
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "reprise en attente"
    d["pulls"][1] = pull(2, merged=True)
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "à examiner"
    d["pulls"][0]["body"] = "Similar title, #2 and a shared patch"
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "à examiner"


def test_withdrawal_and_missing_data():
    d = data([pull(1)])
    d["comments"]["1"] = [
        {
            "user": {"login": "author"},
            "body": marker({"kind": "closure", "reason": "withdrawn", "evidence": "Author withdrew the contribution"}),
        }
    ]
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "fermeture documentée"
    del d["events"]["1"]
    assert exit_code(audit(Snapshot(d), "2026-12-01", "2026-12-31")) == 2


def test_stacks_include_drafts_transitive_and_fork_identity():
    parent = pull(1, "open", head="parent")
    child = pull(2, "open", head="child", base="parent")
    child["draft"] = True
    grandchild = pull(3, "open", base="child")
    fork = pull(4, "open", base="parent", repo="other/project")
    d = data([parent, child, grandchild, fork])
    d["files"]["1"] = d["files"]["4"] = ["locale/fpdb.pot"]
    result = premerge(Snapshot(d), 1)
    assert [p["number"] for p in result["children"]] == [2, 3]
    assert result["children"][0]["draft"]
    assert result["children"][0]["campaign_owner"] is None
    assert result["shared_paths"]["locale/fpdb.pot"] == [1, 4]
    assert exit_code(result) == 1


def test_parent_with_open_child_is_detected_before_base_deletion():
    d = data([pull(1, "open", head="feature"), pull(2, "open", base="feature")])
    assert premerge(Snapshot(d), 1)["children"][0]["number"] == 2


def test_pagination_and_api_failure():
    api = GitHub("org/project")
    with patch.object(api, "get", side_effect=[list(range(100)), [100]]):
        assert len(api.pages("endpoint")) == 101
    with patch("tools.campaign_coordination.subprocess.run", side_effect=OSError):
        with pytest.raises(CollectionError):
            api.get("endpoint")
    with patch.object(api, "get", return_value={"incomplete_results": True}):
        with pytest.raises(CollectionError):
            api.closed("2026-12-01", "2026-12-31")


def test_incomplete_snapshot_and_malformed_evidence():
    with pytest.raises(CollectionError):
        Snapshot({"complete": False})
    with pytest.raises(CollectionError):
        records("<!-- campaign-coordination:v1 {invalid} -->")
    d = data([pull(1), pull(2, merged=True)])
    r = verification([2])
    r["requirements"][0]["test"] = ""
    d["comments"]["1"] = [{"user": {"login": "reviewer"}, "body": marker(r)}]
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "à examiner"


@pytest.mark.parametrize(
    "_scenario,description,ids",
    [
        ("1697 to 1682 semantic", "Earlier external implementation in #2", [2]),
        ("1711 to 1707 identical patch", "Replaced by #2", [2]),
        ("1524 to 1492 included test", "#2 carries the same test", [2]),
        ("1246 to 1229 and 1237 distributed", "Superseded by #2 (first module) and #3 (remaining modules)", [2, 3]),
    ],
)
def test_documented_candidates_require_evidence(_scenario, description, ids):
    d = data([pull(1, body=description)] + [pull(n, merged=True) for n in ids])
    result = classify(Snapshot(d), d["pulls"][0])
    assert [r["number"] for r in result["replacements"]] == ids
    assert result["status"] == "à examiner"


@pytest.mark.parametrize("_scenario", ["596 to 597", "607 to 608"])
def test_deleted_base_with_open_replacement_stays_pending(_scenario):
    d = data([pull(1, body="Replaced by #2"), pull(2, "open")])
    d["events"]["1"] = [{"event": "base_ref_deleted"}]
    result = classify(Snapshot(d), d["pulls"][0])
    assert result["base_ref_deleted"] and result["status"] == "reprise en attente"


def test_verification_cannot_omit_a_documented_open_replacement():
    d = data([pull(1, body="Replaced by #2 and #3"), pull(2, merged=True), pull(3, "open")])
    d["comments"]["1"] = [{"user": {"login": "reviewer"}, "body": marker(verification([2]))}]
    d["contains"][str(2).zfill(40) + ":development"] = True
    assert classify(Snapshot(d), d["pulls"][0])["status"] == "reprise en attente"


def test_renamed_paths_are_checked():
    api = GitHub("org/project")
    with patch.object(api, "pages", return_value=[{"filename": "new.py", "previous_filename": "old.py"}]):
        assert set(api.files(1)) == {"old.py", "new.py"}


def test_invalid_api_objects_are_incomplete():
    api = GitHub("org/project")
    with patch.object(api, "get", return_value=None):
        with pytest.raises(CollectionError):
            api.closed("2026-12-01", "2026-12-31")
        with pytest.raises(CollectionError):
            api.contains("a" * 40, "development")
        with pytest.raises(CollectionError):
            api.pull(1)
