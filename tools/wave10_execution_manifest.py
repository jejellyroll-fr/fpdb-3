"""Record the Wave 10 evidence snapshot from reviewed Git and GitHub metadata."""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from tools.wave10_git_head import read_head
else:
    from wave10_git_head import read_head


def paths_from_git_diff(path: Path) -> set[str]:
    """Read the NUL-delimited path list produced by git diff --name-only -z."""
    raw = path.read_bytes()
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Git diff path list must be NUL-terminated")
    return set(raw.decode("utf-8").split("\0")) - {""}


def review_matrix(prs: list[dict]) -> str:
    lines = [
        "# Tableau des reviews et des fusions Wave 10",
        "",
        "État relevé à la date du manifeste. Les checks ignorés doivent rester",
        "justifiés par le périmètre du workflow. Une base empilée doit être",
        "fusionnée puis reciblée avant une nouvelle validation.",
        "",
        "| PR | HEAD | Base | Actions et autres checks | Codacy | Snyk | Reviews ouvertes | Décision |",
        "|---|---|---|---|---|---|---:|---|",
    ]
    merged = {pr["number"] for pr in prs if pr["state"] == "MERGED"}
    for pr in prs:
        checks = pr["checks"]
        other = [c for c in checks if "Codacy" not in c["name"] and "snyk" not in c["name"].lower()]
        pending = Counter(c["result"] for c in other if c["result"] not in {"SUCCESS", "SKIPPED"})
        actions = (
            ", ".join(f"{count} {state}" for state, count in sorted(pending.items()))
            if pending
            else "réussis ou ignorés"
        )
        codacy = ", ".join(c["result"] for c in checks if "Codacy" in c["name"]) or "absent"
        snyk = ", ".join(c["result"] for c in checks if "snyk" in c["name"].lower()) or "absent"
        deps = {1560: [1624], 1570: [1561], 1571: [1560], 1572: [1570], 1573: [1560], 1575: [1560, 1568, 1570, 1571]}
        remaining = [number for number in deps.get(pr["number"], []) if number not in merged]
        gate = "attendre " + ", ".join(f"#{number}" for number in remaining) if remaining else "contrôle final"
        names = {c["name"] for c in checks}
        required_ci = {
            "quality",
            "database-integration",
            "test (ubuntu-latest, 3.11)",
            "test (macos-latest, 3.11)",
            "test (windows-latest, 3.11)",
        }
        checks_ready = required_ci <= names and not pending and codacy == "SUCCESS" and snyk == "SUCCESS"
        reviews_ready = not pr["unresolved_threads"] and pr["reviewDecision"] != "CHANGES_REQUESTED"
        merge_ready = pr["mergeable"] == "MERGEABLE" and pr["mergeStateStatus"] == "CLEAN"
        if not (checks_ready and reviews_ready and merge_ready):
            gate = "bloquée par checks ou reviews" + (" et dépendances" if remaining else "")
        if pr["number"] == 1569:
            gate = "preuve native autorisée manquante"
        if pr["isDraft"]:
            gate = "brouillon, checks et dépendances à valider"
        if pr["state"] == "MERGED":
            gate = f"fusionnée `{pr['mergeCommit']['oid']}`"
            if pr["number"] == 1569:
                gate += " · fusion observée hors GO, Codacy et provenance à suivre"
        lines.append(
            f"| [#{pr['number']}](https://github.com/jejellyroll-fr/fpdb-3/pull/{pr['number']}) "
            f"| `{pr['headRefOid']}` | `{pr['baseRefName']}` | {actions} | {codacy} | {snyk} "
            f"| {pr['unresolved_threads']} | {gate} |"
        )
    lines.extend(
        [
            "",
            "Les détails des checks, la décision GitHub et la capacité de fusion",
            "figurent dans le [manifeste](wave10-execution-manifest.json).",
            "Aucune fusion ne doit utiliser un résultat obtenu sur un ancien SHA.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--initial", type=Path, required=True)
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--isolation", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--suite-summary", type=Path)
    parser.add_argument("--post-merge", type=Path)
    parser.add_argument("--changed-paths", type=Path, required=True)
    parser.add_argument("--upstream-paths", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--matrix", type=Path, required=True)
    args = parser.parse_args()
    initial = json.loads(args.initial.read_text())
    prs = json.loads(args.status.read_text())
    isolation = json.loads(args.isolation.read_text())
    changed = paths_from_git_diff(args.changed_paths)
    upstream = paths_from_git_diff(args.upstream_paths)
    protected = sorted(
        set(initial["protected_paths"])
        | {path for path in upstream if "pt4" in path.lower() or "pokertracker" in path.lower()}
    )
    manifest = {
        "snapshot_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "initial_development": initial["development"],
        "development_at_snapshot": isolation["development"],
        "cumulative_code_reference": read_head(Path.cwd()),
        "agents_launched": 10,
        "maximum_concurrent_children": 3,
        "maximum_concurrent_including_orchestrator": 4,
        "shared_file_ownership": {
            "fpdb_3_legacy/fixed_limit_eligibility.py": "fixedlimit, after pr1561",
            "fpdb_3_legacy/fixed_limit_profiles.py": "a5profile",
            "fpdb_3_legacy/PhenomToFpdb.py": "phenom, with orchestrator and native_review sequential reviews",
            "fpdb_3_legacy/Hand.py": "native_review",
            "fpdb_3_legacy/research_draw_advantage.py": "nonregression",
            "tools/wave10_draw_mutations.py": "orchestrator and statcert",
            "docs/wave10-*": "orchestrator, with scoped agent contributions",
        },
        "dependencies": {
            "1560": [1624],
            "1561": [],
            "1567": [],
            "1568": [],
            "1569": [],
            "1570": [1561],
            "1571": [1560],
            "1572": [1570],
            "1573": [1560],
            "1575": [1560, 1568, 1570, 1571],
            "1624": [],
            "statistical_certification": [1560, 1568, 1570, 1571],
        },
        "pull_requests": prs,
        "merges_observed_outside_orchestrator": {
            "1560": "bc5b11fb7878578a0f5f3cadc393b70efde4402b",
            "1569": "f383391a846e311ad5fddf16a2ba8eaf58cfba93",
        },
        "merge_gate_exceptions": {
            "1569": "Codacy ACTION_REQUIRED and independent native provenance and redistribution permission unverified at observed merge"
        },
        "post_merge_ci": json.loads(args.post_merge.read_text()) if args.post_merge else [],
        "merge_tree_validation": json.loads(args.validation.read_text()),
        "isolation": {
            **isolation,
            "protected_paths": protected,
            "changed_protected_paths": sorted(changed.intersection(protected)),
            "inherited_upstream_protected_paths": sorted(upstream.intersection(protected)),
            "pt4_initial_open_pr_heads": {str(pr["number"]): pr["head"]["sha"] for pr in initial["pt4_open_prs"]},
        },
        "tests": {
            "earlier_focused_cumulative_pytest": {"passed": 977, "skipped": 10},
            "stable_revision_focused_pytest": {"passed": 612, "skipped": 4},
            "earlier_cumulative_focused_pytest": {"passed": 479, "skipped": 0},
            "post_1575_focused_pytest": {"passed": 165, "skipped": 0},
            "post_1575_targeted_mutations": {"killed": 25, "survived": 0},
            "shared_hand_after_native_winamax": {"passed": 107, "skipped": 0},
            "stable_revision_focused_qt": {"passed": 242, "skipped": 1},
            "packaging": "24 tests passed, wheel built, shell syntax checked",
            "targeted_mutations": {"killed": 25, "survived": 0, "equivalent": 0, "blocked": 0},
            "ruff_ci_scope": "passed",
            "repository_format_check": "427 legacy files would be reformatted; new files formatted",
            "stats_guide_check": "passed",
            "type_checks": "mypy and pyright passed in the CI-like environment",
            "database_parity": ["SQLite", "PostgreSQL 16.16", "MariaDB 13.1.2"],
            "unverified_backends": ["Oracle MySQL"],
            "visual_audit": "global audit failed, targeted Research audit passed",
            "full_non_pt4_pytest": json.loads(args.suite_summary.read_text()) if args.suite_summary else "in progress",
        },
        "limitations": [
            "No L5 production certification or newly activated room profile",
            "No authorized redistributable Phenom native fixture",
            "Draw animation and positional replay of the native A-5 hands remain unverified",
            "No live HUD or physical display certification",
            "Historical inventories of exactly 118 and 214 paths were unavailable",
        ],
    }
    if manifest["isolation"]["changed_protected_paths"]:
        raise RuntimeError("The cumulative diff changes protected paths")
    args.output.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    args.matrix.write_text(review_matrix(prs))


if __name__ == "__main__":
    main()
