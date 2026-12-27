#!/usr/bin/env python3
"""Read-only checks for stacked PRs and documented campaign recoveries."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess  # nosec B404 - invokes the GitHub CLI
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlencode

MARKER = re.compile(r"<!--\s*campaign-coordination:v1\s*(\{.*?\})\s*-->", re.S)
REFERENCE = re.compile(
    r"(?:replaced by|replacement(?:\s+is)?|superseded by|recovered (?:in|by)|reprise (?:dans|par)"
    r"|earlier external implementation in|this change is also present in)\s*:?\s*"
    r"(#\d+(?:(?:,\s*|\s+and\s+)#\d+)*)"
    r"|(#\d+)\s+carries the same test",
    re.I,
)


class CollectionError(Exception):
    """A required observation could not be collected."""


class GitHub:
    def __init__(self, repo):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError("Invalid repository")
        self.repo = repo
        self.cache = {}

    def get(self, endpoint):
        try:
            executable = shutil.which("gh")
            if executable is None:
                raise CollectionError("GitHub CLI unavailable")
            result = subprocess.run(  # nosec B603 - fixed executable and argument list
                [executable, "api", "--method", "GET", endpoint], capture_output=True, text=True, check=True, timeout=60
            )
            return json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise CollectionError(f"GitHub collection failed: {endpoint}") from exc

    def pages(self, endpoint):
        result = []
        sep = "&" if "?" in endpoint else "?"
        for page in range(1, 10001):
            batch = self.get(f"{endpoint}{sep}per_page=100&page={page}")
            if not isinstance(batch, list):
                raise CollectionError("Invalid GitHub page")
            result.extend(batch)
            if len(batch) < 100:
                return result
        raise CollectionError("Pagination limit")

    def pull(self, n):
        if n not in self.cache:
            data = self.get(f"repos/{self.repo}/pulls/{n}")
            if not isinstance(data, dict) or data.get("number") != n:
                raise CollectionError(f"Invalid pull response: {n}")
            self.cache[n] = data
        return self.cache[n]

    def opened(self):
        return self.pages(f"repos/{self.repo}/pulls?state=open")

    def closed(self, since, until):
        query = urlencode({"q": f"repo:{self.repo} is:pr is:closed is:unmerged closed:{since}..{until}"})
        result: list[dict] = []
        for page in range(1, 11):
            data = self.get(f"search/issues?{query}&per_page=100&page={page}")
            if not isinstance(data, dict):
                raise CollectionError("Invalid search response")
            if data.get("incomplete_results") or data.get("total_count", 1001) > 1000:
                raise CollectionError("Incomplete search; use a shorter period")
            batch = data.get("items")
            if not isinstance(batch, list):
                raise CollectionError("Invalid search result")
            result.extend(self.pull(item["number"]) for item in batch)
            if len(result) >= data["total_count"]:
                return result
            if len(batch) < 100:
                raise CollectionError("Incomplete search page")
        raise CollectionError("Search pagination limit")

    def events(self, n):
        return self.pages(f"repos/{self.repo}/issues/{n}/events")

    def comments(self, n):
        return self.pages(f"repos/{self.repo}/issues/{n}/comments")

    def files(self, n):
        files = self.pages(f"repos/{self.repo}/pulls/{n}/files")
        if len(files) >= 3000:
            raise CollectionError(f"File limit for {n}")
        paths = []
        for entry in files:
            if not isinstance(entry, dict) or not isinstance(entry.get("filename"), str):
                raise CollectionError("Invalid file response")
            paths.append(entry["filename"])
            if entry.get("previous_filename"):
                paths.append(entry["previous_filename"])
        return paths

    def contains(self, sha, branch):
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            return False
        data = self.get(f"repos/{self.repo}/compare/{sha}...{quote(branch, safe='')}")
        if not isinstance(data, dict) or data.get("status") not in ("ahead", "identical", "behind", "diverged"):
            raise CollectionError("Invalid comparison response")
        return data["status"] in ("ahead", "identical")


class Snapshot:
    def __init__(self, data):
        if data.get("complete") is not True:
            raise CollectionError("Snapshot marked incomplete")
        self.data = data
        self.pulls = {p["number"]: p for p in data["pulls"]}

    def pull(self, n):
        try:
            return self.pulls[n]
        except KeyError as exc:
            raise CollectionError(f"Missing pull {n}") from exc

    def opened(self):
        return [p for p in self.pulls.values() if p["state"] == "open"]

    def closed(self, since, until):
        return [
            p
            for p in self.pulls.values()
            if p["state"] == "closed" and not p.get("merged_at") and since <= (p.get("closed_at") or "")[:10] <= until
        ]

    def entry(self, key, n):
        try:
            return self.data[key][str(n)]
        except KeyError as exc:
            raise CollectionError(f"Missing {key} for {n}") from exc

    def events(self, n):
        return self.entry("events", n)

    def comments(self, n):
        return self.entry("comments", n)

    def files(self, n):
        return self.entry("files", n)

    def contains(self, sha, branch):
        key = f"{sha}:{branch}"
        if key not in self.data.get("contains", {}):
            raise CollectionError("Missing integration ancestry")
        return self.data["contains"][key] is True


def records(body):
    result = []
    for match in MARKER.finditer(body or ""):
        try:
            record = json.loads(match.group(1))
        except ValueError as exc:
            raise CollectionError("Invalid coordination record") from exc
        if not isinstance(record, dict):
            raise CollectionError("Invalid coordination record")
        result.append(record)
    return result


def identity(ref):
    repo = (ref.get("repo") or {}).get("full_name")
    name = ref.get("ref")
    return (repo.casefold(), name) if repo and name else None


def summary(p):
    owner = next((r.get("owner") for r in records(p.get("body")) if r.get("kind") == "reservation"), None)
    return {
        "number": p["number"],
        "url": p.get("html_url"),
        "draft": bool(p.get("draft")),
        "base": identity(p.get("base") or {}),
        "campaign_owner": owner,
        "github_author": (p.get("user") or {}).get("login"),
    }


def premerge(source, number):
    parent = source.pull(number)
    opened = source.opened()
    if parent.get("state") != "open":
        raise CollectionError("Pre-merge target is not open")
    by_base: dict[tuple[str, str], list[dict]] = {}
    for p in opened:
        key = identity(p.get("base") or {})
        if key is None:
            raise CollectionError("Missing base repository or branch")
        by_base.setdefault(key, []).append(p)
    queue, seen, children = [parent], {number}, []
    while queue:
        current = queue.pop(0)
        head = identity(current.get("head") or {})
        if head is None:
            raise CollectionError(f"Missing head repository or branch: {current['number']}")
        for child in by_base.get(head, []):
            if child["number"] not in seen:
                seen.add(child["number"])
                children.append({**summary(child), "depends_on": current["number"]})
                queue.append(child)
    paths: dict[str, list[int]] = {}
    for p in opened:
        for path in set(source.files(p["number"])):
            paths.setdefault(path, []).append(p["number"])
    shared = {path: ids for path, ids in sorted(paths.items()) if len(ids) > 1 and seen.intersection(ids)}
    others = {n for ids in shared.values() for n in ids} - seen
    return {
        "mode": "premerge",
        "parent": summary(parent),
        "children": children,
        "shared_paths": shared,
        "overlaps": [summary(p) for p in opened if p["number"] in others],
    }


def classify(source, p):  # noqa: C901, PLR0912
    n = p["number"]
    events = source.events(n)
    comments = source.comments(n)
    bodies = [(p.get("body") or "", None)] + [
        (c.get("body") or "", (c.get("user") or {}).get("login")) for c in comments
    ]
    structured = [(r, author) for body, author in bodies for r in records(body)]
    replacements = {
        int(n) for body, _ in bodies for match in REFERENCE.finditer(body) for n in re.findall(r"#(\d+)", match.group())
    }
    for r, _ in structured:
        if r.get("kind") in ("replacement", "verification"):
            replacements.update(x for x in r.get("replacements", []) if isinstance(x, int) and not isinstance(x, bool))
    replacements.discard(n)
    details = []
    for number in sorted(replacements):
        other = source.pull(number)
        details.append(
            {
                "number": number,
                "url": other.get("html_url"),
                "state": "merged" if other.get("merged_at") else other["state"],
                "sha": other.get("merge_commit_sha") if other.get("merged_at") else None,
            }
        )
    lookup = {r["number"]: r for r in details}
    status, reason = "à examiner", "No complete functional verification recorded"
    for r, author in structured:
        if (
            r.get("kind") != "verification"
            or r.get("complete") is not True
            or not author
            or r.get("verified_by") != author
        ):
            continue
        required, rows, shas, branch = (
            r.get("replacements"),
            r.get("requirements"),
            r.get("integrated"),
            r.get("target", "development"),
        )
        if (
            not required
            or set(required) != replacements
            or not rows
            or not isinstance(shas, dict)
            or not isinstance(branch, str)
        ):
            continue
        if not all(
            isinstance(row, dict)
            and all(isinstance(row.get(k), str) and row[k].strip() for k in ("requirement", "code", "test", "proof"))
            and row.get("replacement") in required
            for row in rows
        ):
            continue
        if {row["replacement"] for row in rows} != set(required):
            continue
        if all(
            x in lookup
            and lookup[x]["state"] == "merged"
            and shas.get(str(x)) == lookup[x]["sha"]
            and source.contains(lookup[x]["sha"] or "", branch)
            for x in required
        ):
            status, reason = "reprise vérifiée", "Explicit reviewer attestation and integrated SHAs"
            break
    if status != "reprise vérifiée":
        if any(r["state"] == "open" for r in details):
            status, reason = "reprise en attente", "Documented replacement remains open"
        elif not details:
            for r, author in structured:
                if (
                    r.get("kind") == "closure"
                    and author
                    and r.get("reason") in ("withdrawn", "product abandonment", "moderation")
                    and r.get("evidence")
                ):
                    status, reason = "fermeture documentée", r["reason"]
                    break
    return {
        "number": n,
        "url": p.get("html_url"),
        "status": status,
        "reason": reason,
        "base_ref_deleted": any(e.get("event") == "base_ref_deleted" for e in events),
        "replacements": details,
    }


def audit(source, since, until):
    results, errors = [], []
    for p in source.closed(since, until):
        try:
            results.append(classify(source, p))
        except (CollectionError, KeyError, TypeError, ValueError) as exc:
            errors.append(
                {
                    "number": p.get("number"),
                    "status": "données insuffisantes",
                    "reason": str(exc) if isinstance(exc, CollectionError) else "Invalid record",
                }
            )
    return {"mode": "audit", "since": since, "until": until, "results": results, "errors": errors}


def exit_code(report):
    if report.get("errors"):
        return 2
    if report["mode"] == "premerge":
        return int(bool(report["children"] or report["shared_paths"]))
    return int(any(r["status"] in ("reprise en attente", "à examiner") for r in report["results"]))


def render(report):
    if "mode" not in report:
        return "Données insuffisantes\n" + "\n".join(report["errors"])
    if report["mode"] == "premerge":
        lines = [f"PR #{report['parent']['number']} · {report['parent']['url']}"]
        lines += [
            f"Enfant #{p['number']} → #{p['depends_on']} · {p['url']} · base={p['base']} · "
            f"responsable={p['campaign_owner'] or 'inconnu'}"
            for p in report["children"]
        ]
        lines += [f"Chemin partagé {path} · {ids}" for path, ids in report["shared_paths"].items()]
        if not report["children"] and not report["shared_paths"]:
            lines.append("Aucun enfant ouvert ni chemin partagé détecté.")
    else:
        lines = [f"Audit {report['since']} → {report['until']}"]
        lines += [
            f"#{r['number']} · {r['status']} · base supprimée={r['base_ref_deleted']} · {r['url']}"
            for r in report["results"]
        ]
        lines += [f"#{e['number']} · données insuffisantes · {e['reason']}" for e in report["errors"]]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot", type=Path)
    source.add_argument("--repo")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pr", type=int)
    mode.add_argument("--since")
    parser.add_argument("--until")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    if bool(args.since) != bool(args.until) or (args.pr is not None and (args.pr < 1 or args.until)):
        parser.error("Use --pr or both --since and --until")
    if args.since:
        try:
            if date.fromisoformat(args.since) > date.fromisoformat(args.until):
                parser.error("Invalid date range")
        except ValueError:
            parser.error("Dates must use YYYY-MM-DD")
    try:
        adapter = (
            Snapshot(json.loads(args.snapshot.read_text(encoding="utf-8"))) if args.snapshot else GitHub(args.repo)
        )
        report = premerge(adapter, args.pr) if args.pr is not None else audit(adapter, args.since, args.until)
        code = exit_code(report)
    except (CollectionError, OSError, ValueError, KeyError, TypeError) as exc:
        report = {"errors": [str(exc) if isinstance(exc, CollectionError) else "Invalid input or collection"]}
        code = 2
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.format == "json" else render(report))
    return code


if __name__ == "__main__":
    sys.exit(main())
