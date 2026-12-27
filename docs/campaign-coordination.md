# Campaign coordination

Assign one writer to each active functional scope. Other campaigns may review it
without writing. An epic can contain several independent scopes. Record the
issue, precise objective, campaign owner, branch, base SHA, sensitive paths,
dependencies and expected evidence in the reservation. Use the existing issue
thread or PR description and update the same record as the work progresses.

## Before development, publication and merge

1. Search open PRs, drafts, issues, branches and recent commits for the objective
   and affected paths. A shared catalogue or template calls for coordination;
   it does not establish duplicate functionality. Keep unrelated infrastructure
   changes in a separate PR.
2. Before merging a parent, inventory every open PR whose base repository and
   branch match its head, including drafts and transitive children. Check automatic
   branch deletion and repeat the inventory before any deletion. Agree on a
   sequence with each campaign owner that preserves commits and reviews.
   Verify the new base, useful diff and CI after transfer. Prepare an isolated
   recovery on the integrated base if necessary. GitHub may close a child when
   its base disappears.
3. Before closing a duplicate, record requirement → integrated code → test →
   evidence, the reason, replacement PRs and integrated SHAs. An open replacement
   means recovery is pending. Record a documented withdrawal, product decision
   or moderation decision without inferring intent.
4. Check the target CI, reservations and dependencies before each merge. Serialize
   merges that would cancel a running development validation. A merged PR,
   delivered behavior and a fully certified issue are separate states.

## Local read-only check

    python tools/campaign_coordination.py --repo OWNER/REPO --pr 123
    python tools/campaign_coordination.py --repo OWNER/REPO --since 2026-12-01 --until 2026-12-27 --format json
    python tools/campaign_coordination.py --snapshot snapshot.json --pr 123 --format json
    python -m pytest -o addopts= tests/test_campaign_coordination.py

The GitHub mode uses the existing gh authentication and GET requests only.
Exit 0 means no action detected, 1 means coordination or review is needed, and
2 means collection or input is incomplete. Check the JSON even when using the
text summary. Search and file API limits, rate limits and missing data can
prevent a complete result. Shorten the audit period when search exceeds 1,000
results. A shared path is a potential conflict only. GitHub authors are reported
separately from declared campaign owners. This tool cannot establish actual
window behavior, test results or semantic equivalence by itself.

An offline snapshot contains complete (boolean), pulls (GitHub pull response
objects), and events, comments and files maps keyed by PR number as a string.
Files are lists of paths. The contains map keys are SHA:branch and values are
booleans recording verified ancestry. Supply all open PRs for pre-merge checks
and all closed unmerged PRs in the period for audits, plus referenced
replacements. Missing observations produce exit 2. Snapshots can contain
private information; keep real snapshots outside version control.

## Evidence records

A reservation can be placed in a PR description as a JSON record within a
campaign-coordination:v1 HTML comment. Use kind reservation and fields issue,
objective, owner, branch, base, paths, dependencies and evidence. The owner is
the campaign writer and can differ from the GitHub author.

For a functional verification, a reviewer posts a comment containing a record
with kind verification, complete true, verified_by matching the comment author,
replacements as PR numbers, integrated mapping each number to its actual merge
SHA, target (default development), and requirements as rows with requirement,
code, test, proof and replacement. The reviewer must verify the complete
functional mapping and test evidence. The tool checks the record and SHA
ancestry. It does not infer equivalence from a title, a mention, a simulated
merge SHA or a partial patch. A documented replacement without this evidence
remains for review, or pending while open. A closure record with kind closure,
reason withdrawn, product abandonment or moderation, and evidence documents
an available decision. Keep links to the decision in the record.

The offline tests use invented data. The check never changes GitHub, CI,
protections or the campaign dashboard.
