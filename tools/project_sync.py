#!/usr/bin/env python3
"""Reconcile the FPDB-3 personal project. Dry-run unless --apply is supplied."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

CONFIG = Path(__file__).with_name("project_sync.json")
PROJECT = "PVT_kwHOAtoZac4AoIdA"
REPO = "jejellyroll-fr/fpdb-3"
FIELDS = {"Phase", "CI", "Certification", "Clôture candidate"}
ITEM = """
 id isArchived type updatedAt
 content { __typename ... on Issue { id number state stateReason createdAt closedAt updatedAt repository { nameWithOwner } }
 ... on PullRequest { id number repository { nameWithOwner } } ... on DraftIssue { id } }
 fieldValues(first:100) { pageInfo { hasNextPage } nodes {
 ... on ProjectV2ItemFieldSingleSelectValue { name optionId field { ... on ProjectV2SingleSelectField { id name } } }
 ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2Field { id name } } }
 } }
"""
META = """
 query { user(login:"jejellyroll-fr") { projectV2(number:2) {
 id viewerCanUpdate fields(first:100) { nodes {
 ... on ProjectV2SingleSelectField { id name options { id name } }
 } } } } }
"""


class Failure(RuntimeError):
    """Incomplete observations or an unverified write."""


def paris_window(day):
    """Return a half-open UTC interval for a Paris calendar day."""
    zone = ZoneInfo("Europe/Paris")
    start = dt.datetime.combine(day, dt.time.min, zone)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, zone)
    return start.astimezone(dt.UTC), end.astimezone(dt.UTC)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def command(*args, write=False):
    for attempt in range(5):
        p = subprocess.run(["gh", "api", *args], capture_output=True, text=True, timeout=90)
        if p.returncode == 0:
            data = json.loads(p.stdout)
            if isinstance(data, dict) and data.get("errors"):
                raise Failure("GraphQL errors: " + json.dumps(data["errors"])[:400])
            return data
        if write or attempt == 4 or not any(s in p.stderr.lower() for s in ("rate limit", "502", "503", "timeout")):
            raise Failure("GitHub request failed: " + p.stderr[:300])
        time.sleep(2**attempt)
    raise Failure("Request failed")


def graphql(query, **variables):
    args = ["graphql", "-f", "query=" + query]
    for key, value in variables.items():
        args += ["-f", f"{key}={value}"]
    return command(*args)["data"]


def connection(query, path):
    cursor = None
    for _ in range(10000):
        data = graphql(query, **({"cursor": cursor} if cursor else {}))
        for key in path:
            data = data[key]
        yield from data["nodes"]
        if not data["pageInfo"]["hasNextPage"]:
            return
        new = data["pageInfo"]["endCursor"]
        if not new or new == cursor:
            raise Failure("Invalid cursor")
        cursor = new
    raise Failure("Pagination limit")


def rest_pages(path):
    for page in range(1, 10001):
        rows = command(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        if not isinstance(rows, list):
            raise Failure("Invalid REST page")
        yield from rows
        if len(rows) < 100:
            return
    raise Failure("REST pagination limit")


def normalize_item(item):
    if item["fieldValues"]["pageInfo"]["hasNextPage"]:
        raise Failure("Incomplete field values")
    values = {}
    for value in item["fieldValues"]["nodes"]:
        field = value.get("field")
        if field:
            values[field["name"]] = value.get("name", value.get("text"))
    return {"id": item["id"], "archived": item["isArchived"], "content": item["content"], "values": values}


def project_items():
    query = f"""query($cursor:String) {{ node(id:"{PROJECT}") {{ ... on ProjectV2 {{
      items(first:100,after:$cursor,archivedStates:[ARCHIVED,NOT_ARCHIVED]) {{
        pageInfo {{ hasNextPage endCursor }} nodes {{ {ITEM} }}
      }}
    }} }} }}"""
    return [normalize_item(i) for i in connection(query, ["node", "items"])]


def read_item(item_id):
    q = f"query($id:ID!) {{ node(id:$id) {{ ... on ProjectV2Item {{ {ITEM} }} }} }}"
    return normalize_item(graphql(q, id=item_id)["node"])


def schema(require_write=False):
    p = graphql(META)["user"]["projectV2"]
    if not p or p["id"] != PROJECT or (require_write and not p["viewerCanUpdate"]):
        raise Failure("Personal project write permission unavailable")
    return {f["name"]: f for f in p["fields"]["nodes"] if f.get("name")}


def protected(values):
    return bool(
        values.get("Exception manuelle")
        or values.get("Blocage")
        or values.get("Certification") == "réserves"
        or values.get("Nature") in ("épic", "parent", "feuille de route")
        or values.get("Phase") not in (None, "Backlog", "Prêt", "En cours", "En revue", "À certifier", "Terminé")
    )


def decide(item, facts):  # noqa: C901, PLR0912
    """Pure policy. No native Status, issue state, or unrecognized field is writable."""
    c, v = item["content"], item["values"]
    if item["archived"] or not c or c.get("__typename") != "Issue":
        return []
    if c["repository"]["nameWithOwner"].casefold() != REPO.casefold():
        return []
    if protected(v):
        return []
    if c["state"] == "CLOSED":
        if c.get("stateReason") == "COMPLETED" and v.get("Phase") != "Terminé":
            return [("Phase", "Terminé", "Issue fermée comme terminée")]
        return []
    if c["state"] != "OPEN" or v.get("Exception manuelle") or v.get("Blocage"):
        return []
    # Explicit reservations and unknown phases require human review.
    if v.get("Certification") == "réserves" or v.get("Phase") not in (
        None,
        "Backlog",
        "Prêt",
        "En cours",
        "En revue",
        "À certifier",
        "Terminé",
    ):
        return []
    changes = []
    active = facts.get("active", [])
    delivery = facts.get("delivery")
    if v.get("Nature") in ("épic", "parent", "feuille de route"):
        return []
    if active:
        phase = "En cours" if any(p["draft"] or p["changes_requested"] for p in active) else "En revue"
        reason = "PR liées nativement encore actives"
    elif facts.get("partial"):
        phase, reason = "En cours", "Travail partiel vérifié, dépendances restantes"
    elif delivery:
        phase, reason = "À certifier", "Périmètre intégré vérifié"
    else:
        phase, reason = None, ""
    if phase and v.get("Phase") != phase:
        changes.append(("Phase", phase, reason))
    # Certification requires a separately verified check on the approved scope.
    if delivery and delivery.get("certified") and not active and not facts.get("partial"):
        if v.get("Certification") != "validée":
            changes.append(("Certification", "validée", "Preuve métier vérifiée sur le SHA approuvé"))
        if not v.get("Clôture candidate") and facts.get("ci") == "verte":
            changes.append(("Clôture candidate", "À examiner", "Certification vérifiée, clôture à examiner"))
    return changes


def linked_prs():
    pulls = list(rest_pages(f"repos/{REPO}/pulls?state=open"))
    result = {}
    for offset in range(0, len(pulls), 15):
        batch = pulls[offset : offset + 15]
        q = (
            'query { repository(owner:"jejellyroll-fr",name:"fpdb-3") { '
            + " ".join(
                (
                    "pNUMBER:pullRequest(number:NUMBER) { number isDraft reviewDecision closingIssuesReferences(first:100) { "
                    "nodes { number repository { nameWithOwner } } pageInfo { hasNextPage } } }"
                ).replace("NUMBER", str(p["number"]))
                for p in batch
            )
            + " } }"
        )
        for p in graphql(q)["repository"].values():
            links = p["closingIssuesReferences"]
            if links["pageInfo"]["hasNextPage"]:
                raise Failure("Incomplete PR links")
            for link in links["nodes"]:
                if link["repository"]["nameWithOwner"].casefold() == REPO.casefold():
                    result.setdefault(link["number"], []).append(
                        {
                            "number": p["number"],
                            "draft": p["isDraft"],
                            "changes_requested": p["reviewDecision"] == "CHANGES_REQUESTED",
                        }
                    )
    return result


def reviewed_work(number, item, config):
    """Only reviewed, scoped relationships may supplement native links."""
    record = config["work"].get(str(number))
    if not record or not record.get("approved_by") or not record.get("scope"):
        return [], False
    if item["values"].get("Périmètre suivi") != record["scope"]:
        return [], False
    active, partial = [], False
    for n in record["prs"]:
        if type(n) is not int or n < 1:
            raise Failure("Invalid reviewed PR")
        pr = command(f"repos/{REPO}/pulls/{n}")
        if pr["state"] == "open":
            q = (
                'query { repository(owner:"jejellyroll-fr",name:"fpdb-3") { '
                "pullRequest(number:NUMBER) { reviewDecision } } }"
            ).replace("NUMBER", str(n))
            review = graphql(q)["repository"]["pullRequest"]["reviewDecision"]
            active.append({"number": n, "draft": bool(pr["draft"]), "changes_requested": review == "CHANGES_REQUESTED"})
        elif pr.get("merged_at"):
            partial = True
    return active, partial


def verified_delivery(number, item, config):  # noqa: C901
    record = config["deliveries"].get(str(number))
    if not record or not record.get("approved_by") or not record.get("scope"):
        return None
    if item["values"].get("Périmètre suivi") != record["scope"]:
        return None
    # A reviewed scope may follow the trusted branch. Each observation still
    # verifies every merge and the current head independently.
    sha = (
        command(f"repos/{REPO}/commits/{config['target_branch']}")["sha"]
        if record.get("resolve_head") is True
        else record.get("sha", "")
    )
    if len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha) or not record.get("prs"):
        return None
    for n in record["prs"]:
        if type(n) is not int or n < 1:
            return None
        pr = command(f"repos/{REPO}/pulls/{n}")
        if not pr.get("merged_at") or not pr.get("merge_commit_sha"):
            return None
        comparison = command(f"repos/{REPO}/compare/{pr['merge_commit_sha']}...{sha}")
        if comparison["status"] not in ("ahead", "identical"):
            return None
    comparison = command(f"repos/{REPO}/compare/{sha}...{config['target_branch']}")
    if comparison["status"] != "identical":
        return None
    certified = False
    check_id = record.get("certification_check_id")
    selector = record.get("certification_check")
    if record.get("resolve_head") is True and selector in config["certification_checks"]:
        matching = [
            r for r in check_runs(sha)
            if r["head_sha"] == sha and {"name": r["name"], "app_id": r["app"]["id"]} == selector
        ]
        check_id = max((r["id"] for r in matching), default=None)
    if type(check_id) is int and check_id > 0:
        check = command(f"repos/{REPO}/check-runs/{check_id}")
        allowed = config["certification_checks"]
        certified = (
            check.get("head_sha") == sha
            and check.get("status") == "completed"
            and check.get("conclusion") == "success"
            and {"name": check["name"], "app_id": check["app"]["id"]} in allowed
        )
        if certified:
            latest = check_runs(sha)
            matching = [r for r in latest if r["name"] == check["name"] and r["app"]["id"] == check["app"]["id"] and r["head_sha"] == sha]
            certified = bool(matching) and max(r["id"] for r in matching) == check_id
    return {
        "sha": sha,
        "certified": certified,
        "prs": record["prs"],
        "certification_check_id": check_id,
        "scope": record["scope"],
    }


def check_runs(sha):
    runs = []
    # Check-run endpoint returns an object rather than a list.
    for page in range(1, 101):
        data = command(f"repos/{REPO}/commits/{sha}/check-runs?filter=all&per_page=100&page={page}")
        batch = data["check_runs"]
        runs.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise Failure("Check-run pagination limit")
    return runs


def ci_observation(sha, config, details=None):  # noqa: C901
    """Only configured checks on the exact tracked SHA can determine CI."""
    required = config["required_checks"]
    if not required:
        return None
    runs = check_runs(sha)
    selected = []
    missing = False
    for check in required:
        matches = [
            r for r in runs if r["name"] == check["name"] and r["app"]["id"] == check["app_id"] and r["head_sha"] == sha
        ]
        if not matches:
            missing = True
        else:
            selected.append(max(matches, key=lambda r: r["id"]))
    if details is not None:
        for r in selected:
            url = r.get("details_url") or ""
            match = re.search(r"https://github\.com/jejellyroll-fr/fpdb-3/actions/runs/(\d+)", url)
            run = command(f"repos/{REPO}/actions/runs/{match[1]}") if match else {}
            if run and run.get("head_sha") != sha:
                raise Failure("Check run SHA mismatch")
            details.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "sha": sha,
                    "url": url,
                    "branch": run.get("head_branch"),
                    "attempt": run.get("run_attempt"),
                    "conclusion": r["conclusion"],
                    "status": r["status"],
                }
            )
    if any(r["conclusion"] in ("failure", "timed_out", "action_required", "startup_failure") for r in selected):
        return "échec"
    if any(r["conclusion"] == "cancelled" for r in selected):
        return "annulée"
    if missing:
        return "en attente"
    if any(r["status"] != "completed" for r in selected):
        return "en cours"
    return "verte" if all(r["conclusion"] == "success" for r in selected) else "indéterminée"


def confirmed_closed(item):
    c, values = item["content"], item["values"]
    return (
        not protected(values)
        and c["state"] == "CLOSED"
        and c.get("stateReason") == "COMPLETED"
        and values.get("Phase") in ("Backlog", "Prêt", "En cours", "En revue", "À certifier")
        and values.get("Nature") not in ("épic", "parent", "feuille de route")
    )


def plan_changes(  # noqa: C901, PLR0912, PLR0915
    items,
    issues,
    links,
    config,
    fields,
    targets=None,
    historical=False,
    allow_add=False,
    opened_issue=None,
    confirm_closed=False,
):
    """Build a reproducible plan from a complete snapshot."""
    existing = {}
    for item in items:
        c = item["content"] or {}
        if c.get("__typename") == "Issue" and c["repository"]["nameWithOwner"].casefold() == REPO.casefold():
            if c["number"] in existing:
                raise Failure("Duplicate issue in project")
            existing[c["number"]] = item
    changes, reviews = [], []
    excluded = set(config["excluded_issues"])
    for number in sorted(set(existing) | set(issues)):
        if targets and number not in targets or number in excluded:
            continue
        item = existing.get(number)
        if item and item["archived"]:
            continue
        if item and item["content"].get("id") in config.get("protected_content_ids", []):
            continue
        if not item:
            issue = issues.get(number)
            if not issue or issue["state"] != "open":
                continue
            recent = issue["created_at"] >= config["new_issues_since"]
            if not (recent and number == opened_issue) and not (historical and targets and allow_add):
                reviews.append({"issue": number, "reason": "Absence à vérifier avant ajout"})
                continue
            initial = (
                "En cours"
                if any(p["draft"] or p["changes_requested"] for p in links.get(number, []))
                else ("En revue" if links.get(number) else "Backlog")
            )
            if issue["node_id"] in config.get("protected_content_ids", []):
                initial = None
            changes.append(
                {
                    "issue": number,
                    "kind": "add",
                    "content_id": issue["node_id"],
                    "updated_at": issue["updated_at"],
                    "initial": initial,
                    "links": links.get(number, []),
                    "reason": "Issue ouverte absente",
                    "confidence": "élevée",
                }
            )
            continue
        c = item["content"]
        if c["state"] == "CLOSED" and (c.get("closedAt") or "") < config["reconcile_closed_since"]:
            if not (historical and targets):
                if c.get("stateReason") == "COMPLETED" and item["values"].get("Phase") != "Terminé":
                    reviews.append({"issue": number, "reason": "Correction historique à valider"})
                continue
        facts = {"active": links.get(number, [])}
        if str(number) in config["work"] and c["state"] == "OPEN":
            extra, partial = reviewed_work(number, item, config)
            facts["active"] = list({p["number"]: p for p in [*facts["active"], *extra]}.values())
            facts["partial"] = partial
        if str(number) in config["deliveries"] and c["state"] == "OPEN":
            facts["delivery"] = verified_delivery(number, item, config)
        delivery = facts.get("delivery")
        values = item["values"]
        if c["state"] == "OPEN" and not protected(values):
            if delivery:
                facts["integrated_checks"] = []
                facts["ci"] = ci_observation(delivery["sha"], config, facts["integrated_checks"])
            if (facts.get("active") or facts.get("partial")) and (
                values.get("Clôture candidate") or values.get("Certification") == "validée"
            ):
                reviews.append({"issue": number, "reason": "Candidature et preuves de périmètre périmées après reprise du travail ; origine automatique non démontrée, la vue peut encore afficher la candidature"})
            if facts.get("partial") and delivery:
                prs = ", ".join(str(n) for n in config["work"][str(number)]["prs"])
                reviews.append({"issue": number, "reason": f"Conflit de travail partiel (PR {prs}) et livraison certifiée ; vérifier les dépendances restantes avant validation"})
            if delivery and delivery.get("certified") and not facts.get("partial") and not facts.get("active") and facts.get("ci") != "verte":
                reviews.append({"issue": number, "reason": f"CI {facts.get('ci') or 'sans preuve'} ; preuve métier distincte, nouvelle candidature suspendue"})
        if protected(values) and c["state"] == "CLOSED" and c.get("stateReason") == "COMPLETED" and values.get("Phase") != "Terminé":
            reviews.append({"issue": number, "reason": "Phase incohérente avec la fermeture, protection manuelle ou catégorie protégée à examiner"})
        proposals = decide(item, facts)
        if confirm_closed and targets and number in targets and confirmed_closed(item):
            proposals = [("Phase", "Terminé", "Fermeture terminée confirmée explicitement")]
        if (
            not proposals
            and c["state"] == "OPEN"
            and not item["values"].get("Phase")
            and c.get("createdAt", "") >= config["new_issues_since"]
            and not protected(item["values"])
        ):
            proposals.append(("Phase", "Backlog", "Initialisation d’une phase vide"))
        if delivery and not facts["active"] and not facts.get("partial") and not protected(values):
            ci = facts.get("ci")
            if ci and values.get("CI") != ci:
                proposals.append(("CI", ci, "Contrôles requis du SHA intégré"))
        for field, new, reason in proposals:
            validate_option(fields, field, new)
            changes.append(
                {
                    "issue": number,
                    "kind": "field",
                    "item_id": item["id"],
                    "field": field,
                    "old": item["values"].get(field),
                    "new": new,
                    "before": item,
                    "reason": reason,
                    "confidence": "élevée",
                    "evidence": facts,
                }
            )
        if c["state"] == "OPEN" and not facts.get("active") and not facts.get("delivery") and not proposals:
            reviews.append({"issue": number, "reason": "Preuve de livraison ou relation vérifiée absente"})
    return changes, reviews


def validate_option(fields, field, value):
    if field not in FIELDS or field not in fields:
        raise Failure("Field not allowed")
    options = {o["name"]: o["id"] for o in fields[field]["options"]}
    if value not in options:
        raise Failure("Unknown option: " + field)
    return options[value]


def validate_approved_plan(approved, changes):
    if approved.get("project") != PROJECT or approved.get("changes") != changes:
        raise Failure("Plan differs from the reviewed changes")


def check_approved_plan(path, changes):
    if path:
        validate_approved_plan(json.loads(path.read_text()), changes)


def absence_summary(reviews, public):
    numbers = sorted({r["issue"] for r in reviews if r["reason"] == "Absence à vérifier avant ajout"})
    lines = [f"Absences à examiner avant ajout : {len(numbers)}."]
    if public:
        lines.extend(f"- [#{n}](https://github.com/{REPO}/issues/{n})" for n in numbers)
    elif numbers:
        lines.append("Consulter le plan local avec un compte autorisé.")
    return "\n".join(lines)


def validate_initial(fields, initial):
    if initial is not None:
        validate_option(fields, "Phase", initial)


def initialize_added_phase(item_id, current, initial, fields, journal):
    if (
        initial is not None
        and not current["values"].get("Phase")
        and not protected(current["values"])
        and current["content"]["state"] == "OPEN"
    ):
        set_field(item_id, "Phase", None, initial, fields, journal, expected=current)


def mutate(query, **variables):
    args = ["graphql", "-f", "query=" + query]
    for k, v in variables.items():
        args += ["-f", f"{k}={v}"]
    return command(*args, write=True)["data"]


def journal_write(path, record):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": dt.datetime.now(dt.UTC).isoformat(), **record}, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def set_field(item_id, field, old, new, fields, journal, expected=None, operation="sync"):
    option = validate_option(fields, field, new) if new is not None else None
    if field not in FIELDS:
        raise Failure("Field not allowed")
    field_id = fields[field]["id"]
    current = read_item(item_id)
    if current["archived"] or current["values"].get(field) != old or (expected and digest(current) != digest(expected)):
        raise Failure("Concurrent field change")
    entry = {"item_id": item_id, "field": field, "old": old, "new": new, "operation": operation}
    journal_write(journal, {"event": "intent", **entry})
    if new is None:
        mutate(
            """mutation($p:ID!,$i:ID!,$f:ID!) {
          clearProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f}) { projectV2Item { id } } }""",
            p=PROJECT,
            i=item_id,
            f=field_id,
        )
    else:
        mutate(
            """mutation($p:ID!,$i:ID!,$f:ID!,$o:String!) {
          updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f,
          value:{singleSelectOptionId:$o}}) { projectV2Item { id } } }""",
            p=PROJECT,
            i=item_id,
            f=field_id,
            o=option,
        )
    if read_item(item_id)["values"].get(field) != new:
        raise Failure("Write could not be verified")
    journal_write(journal, {"event": "verified", **entry})


def apply_changes(changes, fields, journal, limit, revalidate=None):
    cost = sum(2 if c["kind"] == "add" else 1 for c in changes)
    if cost > limit:
        raise Failure(f"Safety limit exceeded: {cost} > {limit}")
    expected = {}
    for change in changes:
        if revalidate:
            revalidate(change)
        if change["kind"] == "add":
            # Re-read membership and issue state immediately before adding.
            if any((i["content"] or {}).get("id") == change["content_id"] for i in project_items()):
                raise Failure("Issue already present")
            issue = command(f"repos/{REPO}/issues/{change['issue']}")
            if issue["state"] != "open" or issue["updated_at"] != change["updated_at"]:
                raise Failure("Issue changed before addition")
            validate_initial(fields, change["initial"])
            journal_write(
                journal, {"event": "add_intent", "issue": change["issue"], "content_id": change["content_id"]}
            )
            data = mutate(
                """mutation($p:ID!,$c:ID!) {
              addProjectV2ItemById(input:{projectId:$p,contentId:$c}) { item { id } } }""",
                p=PROJECT,
                c=change["content_id"],
            )
            item_id = data["addProjectV2ItemById"]["item"]["id"]
            current = read_item(item_id)
            if (current["content"] or {}).get("id") != change["content_id"]:
                raise Failure("Addition could not be verified")
            journal_write(journal, {"event": "added", "issue": change["issue"], "item_id": item_id})
            initialize_added_phase(item_id, current, change["initial"], fields, journal)
            continue
        item_id = change["item_id"]
        current = read_item(item_id)
        baseline = expected.get(item_id, change["before"])
        if digest(current) != digest(baseline):
            raise Failure(f"Concurrent item change: {change['issue']}")
        set_field(item_id, change["field"], change["old"], change["new"], fields, journal, expected=baseline)
        baseline = json.loads(json.dumps(baseline))
        baseline["values"][change["field"]] = change["new"]
        expected[item_id] = baseline


def revalidate_evidence(change, config):
    """Recheck mutable PR and certification evidence just before each write."""
    if change["kind"] == "add":
        links = linked_prs().get(change["issue"], [])
        phase = (
            "En cours"
            if any(p["draft"] or p["changes_requested"] for p in links)
            else ("En revue" if links else "Backlog")
        )
        if sorted(links, key=lambda p: p["number"]) != sorted(change["links"], key=lambda p: p["number"]) or (
            change["initial"] is not None and phase != change["initial"]
        ):
            raise Failure("PR links changed before addition")
        return
    before = change["before"]
    if before["content"]["state"] != "OPEN":
        return
    number = change["issue"]
    active = linked_prs().get(number, [])
    partial = False
    if str(number) in config["work"]:
        extra, partial = reviewed_work(number, before, config)
        active = list({p["number"]: p for p in [*active, *extra]}.values())
    old = change["evidence"]
    if sorted(active, key=lambda p: p["number"]) != sorted(old["active"], key=lambda p: p["number"]):
        raise Failure("PR links changed")
    if partial != old.get("partial", False):
        raise Failure("Partial delivery changed")
    if str(number) in config["deliveries"]:
        delivery = verified_delivery(number, before, config)
        if delivery != old.get("delivery"):
            raise Failure("Delivery evidence changed")
        expected_ci = change["new"] if change["field"] == "CI" else "verte"
        if change["field"] in ("CI", "Clôture candidate") and (
            not delivery or ci_observation(delivery["sha"], config) != expected_ci
        ):
            raise Failure("CI evidence changed")


def restore(journal, fields, item_id, field):
    entries = [json.loads(line) for line in Path(journal).read_text().splitlines()]
    matches = [
        e
        for e in entries
        if e.get("event") == "verified"
        and e.get("item_id") == item_id
        and e.get("field") == field
        and e.get("operation", "sync") == "sync"
    ]
    if not matches:
        raise Failure("No verified write to restore")
    entry = matches[-1]
    if read_item(item_id)["values"].get(field) == entry["old"]:
        return
    set_field(item_id, field, entry["new"], entry["old"], fields, journal, operation="restore")


def validate_plan_paths(parser, args):
    if not args.approved_plan or not args.plan:
        return
    same_path = args.approved_plan.resolve() == args.plan.resolve()
    if not same_path and args.approved_plan.exists() and args.plan.exists():
        same_path = args.approved_plan.samefile(args.plan)
    if same_path:
        parser.error("--plan must not overwrite --approved-plan")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--issues", type=int, nargs="+")
    parser.add_argument("--historical", action="store_true")
    parser.add_argument("--allow-add", action="store_true")
    parser.add_argument("--opened-issue", type=int, help="Issue from a GitHub issues.opened event")
    parser.add_argument(
        "--confirm-closed", action="store_true", help="Confirm Phase corrections on explicitly named closed issues"
    )
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--approved-plan", type=Path, help="Require exact changes from a previously reviewed plan")
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--restore-item")
    parser.add_argument("--restore-field", choices=sorted(FIELDS))
    args = parser.parse_args(argv)
    validate_plan_paths(parser, args)
    if (args.apply or args.restore_item) and not args.journal:
        parser.error("--journal required for writes")
    if bool(args.restore_item) != bool(args.restore_field) or args.restore_item and not args.apply:
        parser.error("Restore requires --apply, --restore-item and --restore-field")
    if args.historical and not args.issues or args.allow_add and not args.historical:
        parser.error("Historical additions require explicit issues")
    if args.confirm_closed and not args.issues:
        parser.error("--confirm-closed requires explicit issues")
    try:
        config = json.loads(args.config.read_text())
        if config["repository"] != REPO or config["project_id"] != PROJECT or config["target_branch"] != "development":
            raise Failure("Configuration outside allowed scope")
        fields = schema(require_write=args.apply)
        if args.restore_item:
            restore(args.journal, fields, args.restore_item, args.restore_field)
            return 0
        items = project_items()
        issues = {i["number"]: i for i in rest_pages(f"repos/{REPO}/issues?state=open") if "pull_request" not in i}
        links = linked_prs()
        changes, reviews = plan_changes(
            items,
            issues,
            links,
            config,
            fields,
            set(args.issues) if args.issues else None,
            args.historical,
            args.allow_add,
            args.opened_issue,
            args.confirm_closed,
        )
        plan = {"at": dt.datetime.now(dt.UTC).isoformat(), "project": PROJECT, "changes": changes, "reviews": reviews}
        plan["fingerprint"] = digest(plan)
        check_approved_plan(args.approved_plan if args.apply else None, changes)
        if args.plan:
            fd = os.open(args.plan, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False, indent=2)
        print(
            json.dumps(
                {
                    "fingerprint": plan["fingerprint"],
                    "changes": len(changes),
                    "reviews": len(reviews),
                    "mode": "apply" if args.apply else "dry-run",
                }
            )
        )
        if args.apply:
            apply_changes(
                changes,
                fields,
                args.journal,
                config["max_changes"],
                revalidate=lambda change: revalidate_evidence(change, config),
            )
        return 0
    except (Failure, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("Synchronisation interrompue : " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
