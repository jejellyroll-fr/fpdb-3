#!/usr/bin/env python3
"""Replay targeted source mutations in a disposable detached Git worktree."""

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tempfile
import time
from pathlib import Path

D = "fpdb_3_legacy/draw_evidence.py"
A = "fpdb_3_legacy/draw_advantage.py"
R = "fpdb_3_legacy/research_draw_advantage.py"
F = "fpdb_3_legacy/fixed_limit_profiles.py"
L = "fpdb_3_legacy/fixed_limit_eligibility.py"
S = "fpdb_3_legacy/draw_response_advantage.py"
B = "fpdb_3_legacy/research_draw_batch.py"
G = "fpdb_3_legacy/GuiResearchBrowser.py"
E = "tests/test_wave9_draw_evidence.py"
V = "tests/test_wave9_fold_evidence.py"
M = "tests/test_wave9_research_reconciliation.py"
H = "tests/test_wave8_opponent_identity.py"
P = "tests/test_wave8_persisted_identity.py"
FILTER_TEST = "tests/test_wave8_filter_identity.py"
T = "tests/test_draw_response_advantage.py"
Q = "tests/test_wave9_fixed_limit_rights.py"
Z = "tests/test_wave9_a5_rules.py"
U = "tests/qt/test_gui_research_browser.py"
Y = "tests/test_wave9_draw_batch.py"

# id, description, file, original, replacement, pytest selector
MATCH = "matching = [event for event in events if event.draw_number == round_no]"
SEL = "(context.player_id, context.action_no) in allowed"
SRC = 'source = getattr(hand, "_persisted_action_identities", None)'
KEY = (
    "database_hand_id if isinstance(database_hand_id, int) and not isinstance(database_hand_id, bool)"
    "\n            else site_hand_id"
)
CAT = [
    ("W9-01", "last round overwrites first", D, MATCH, "matching = events[-1:]", E),
    ("W9-02", "first round overwrites last", D, MATCH, "matching = events[:1]", E),
    ("W9-03", "accept previous draw round", D, MATCH, MATCH.replace("== round_no", "== round_no - 1"), E),
    ("W9-04", "accept future draw round", D, MATCH, MATCH.replace("== round_no", "== round_no + 1"), E),
    ("W9-05", "ignore ambiguous draw", D, "if len(matching) != 1:", "if len(matching) > 2:", E),
    (
        "W9-06",
        "unknown count becomes PAT",
        D,
        'if count is None:\n        return _unknown_fact(EvidenceState.MISSING, "draw_missing")',
        "if count is None:\n        return EvidenceState.KNOWN, None, 0, None",
        E + " " + H,
    ),
    (
        "W9-07",
        "zero discard becomes PAT",
        D,
        "_integer(count) and count > 0",
        "_integer(count) and count >= 0",
        E + " " + M,
    ),
    (
        "W9-08",
        "use folded opponent",
        D,
        'if not hero and (not player or tuple(getattr(context, "active_opponents", ()) or ()).count(player) != 1):',
        "if not hero and not player:",
        E,
    ),
    (
        "W9-09",
        "use wrong bettor",
        A,
        "resolve_opponent_draw(context, facing_player)",
        'resolve_opponent_draw(context, "Other")',
        V,
    ),
    (
        "W9-10",
        "only count winning check-raises",
        S,
        'return DrawResponseResult(True, action_type == "raises", rule_version=rule_version)\n\n\ndef summarize_draw_raise_responses',
        'return DrawResponseResult(True, action_type == "raises" and hero_count < opponent_count, rule_version=rule_version)\n\n\ndef summarize_draw_raise_responses',
        T,
    ),
    (
        "W9-11",
        "exclude observed raises with unknown rights",
        A,
        '(action_type == "raises" and getattr(context, "can_raise", None) is False, "raise_not_legal")',
        '(action_type == "raises" and getattr(context, "can_raise", None) is not True, "raise_not_legal")',
        V,
    ),
    (
        "W9-12",
        "A5 inherits 27 rules",
        F,
        'and gametype.get("category") == "27_3draw"',
        'and gametype.get("category") in {"27_3draw", "a5_3draw"}',
        Z + "::test_a5_never_inherits_pokerstars_27_rules",
    ),
    ("W9-13", "invent default cap", F, "max_full_bets=None,", "max_full_bets=4,", "tests/test_fixed_limit_profiles.py"),
    (
        "W9-14",
        "one responder means heads-up",
        L,
        "heads_up = len(responders) == 1 and len(self.stacks.keys() - self.folded) == 2",
        "heads_up = len(responders) == 1",
        Q,
    ),
    ("W9-15", "reverse advantage", A, "if own < opponent_count:", "if own > opponent_count:", H),
    ("W9-16", "compare D3+ buckets", A, "if own < opponent_count:", "if min(own, 3) < min(opponent_count, 3):", H),
    (
        "W9-17",
        "drop unknown opponent",
        R,
        'opponent: validated_counts.get(opponent) for opponent in evidence["active_opponents"]',
        'opponent: validated_counts.get(opponent) for opponent in evidence["active_opponents"] if validated_counts.get(opponent) is not None',
        M,
    ),
    (
        "W9-18",
        "duplicate multiway decision",
        R,
        "comparisons.append(comparison)",
        "comparisons.extend([comparison] * max(1, len(opponent_counts)))",
        M,
    ),
    (
        "W9-19",
        "use site hand number as database key",
        R,
        "database_hand_id if isinstance(database_hand_id, int) and not isinstance(database_hand_id, bool)\n            else site_hand_id",
        "site_hand_id",
        M,
    ),
    (
        "W9-20",
        "disable persisted identity checks",
        R,
        "if tuple(source) != reconstructed:",
        "if False and tuple(source) != reconstructed:",
        P,
    ),
    (
        "W9-21",
        "reuse previous street actions",
        R,
        "action_prefixes.get(validated.street, ((), ()))",
        "action_prefixes.get(validated.street - 1, ((), ()))",
        Y + "::test_reconstructed_prefix_contains_only_prior_actions_on_current_street",
    ),
    (
        "W9-22",
        "include future source actions in evidence selection",
        D,
        "return _integer(source) and _integer(decision) and decision >= 0 and source >= decision",
        "return False",
        E,
    ),
    (
        "W9-23",
        "pool rule versions",
        S,
        "totals.setdefault(variant, {}).setdefault(str(version), {})",
        'totals.setdefault(variant, {}).setdefault("UNKNOWN", {})',
        T,
    ),
    (
        "W9-24",
        "reuse selection cache for another player",
        R,
        SEL,
        "any(number == context.action_no for _, number in allowed)",
        FILTER_TEST,
    ),
    (
        "W9-25",
        "reverse batch action order",
        B,
        "grouped[int(row[0])].append(tuple(row[1:]))",
        "grouped[int(row[0])].insert(0, tuple(row[1:]))",
        Y + "::test_batch_preserves_persisted_action_order",
    ),
    (
        "W8-01",
        "open displayed hand id",
        G,
        'source.get("database_hand_id")',
        'source.get("hand_id")',
        U + "::test_draw_replay_loads_selected_database_hand_after_sort",
    ),
    (
        "W8-02",
        "open external hand id",
        G,
        'source.get("database_hand_id")',
        'source.get("site_hand_id")',
        U + "::test_draw_replay_loads_selected_database_hand_after_sort",
    ),
    (
        "W8-03",
        "accept invalid database key",
        G,
        "if isinstance(hand_id, bool) or not isinstance(hand_id, int) or hand_id <= 0:",
        "if hand_id is None:",
        U + "::test_draw_replay_rejects_missing_or_invalid_database_key",
    ),
    (
        "W8-04",
        "first observation wins",
        D,
        'if len(counts) > 1 or len(rounds) > 1:\n        return _unknown_fact(EvidenceState.AMBIGUOUS, "draw_ambiguous")\n    if not counts:',
        'if False and (len(counts) > 1 or len(rounds) > 1):\n        return _unknown_fact(EvidenceState.AMBIGUOUS, "draw_ambiguous")\n    if not counts:',
        H,
    ),
    ("W8-05", "last observation wins", D, "return counts, rounds", "return counts[-1:], rounds[-1:]", H),
    (
        "W8-06",
        "ignore opponent identity",
        D,
        'counts = [count for name, count in (getattr(context, "opponent_cards_drawn", ()) or ()) if name == player]',
        'counts = [count for name, count in (getattr(context, "opponent_cards_drawn", ()) or ())]',
        H,
    ),
    ("W8-07", "reverse advantage", A, "if own < opponent_count:", "if own > opponent_count:", H),
    ("W8-08", "equal becomes advantage", A, "if own < opponent_count:", "if own <= opponent_count:", H),
    ("W8-09", "ignore duplicate source draw", D, "if len(matching) != 1:", "if len(matching) > 2:", E),
    (
        "W8-10",
        "missing count becomes PAT",
        D,
        'if count is None:\n        return _unknown_fact(EvidenceState.MISSING, "draw_missing")',
        "if count is None:\n        return EvidenceState.KNOWN, None, 0, None",
        H,
    ),
    (
        "W8-11",
        "reject unknown raise rights",
        A,
        '(action_type == "raises" and getattr(context, "can_raise", None) is False, "raise_not_legal")',
        '(action_type == "raises" and getattr(context, "can_raise", None) is not True, "raise_not_legal")',
        V,
    ),
    (
        "W8-12",
        "accept explicitly illegal raise",
        A,
        '(action_type == "raises" and getattr(context, "can_raise", None) is False, "raise_not_legal")',
        '(False, "raise_not_legal")',
        V,
    ),
    (
        "W8-13",
        "disable sequence check",
        R,
        "if tuple(source) != reconstructed:",
        "if False and tuple(source) != reconstructed:",
        P,
    ),
    ("W8-14", "shift selection +1", R, SEL, "(context.player_id, context.action_no + 1) in allowed", FILTER_TEST),
    ("W8-15", "shift selection -1", R, SEL, "(context.player_id, context.action_no - 1) in allowed", FILTER_TEST),
    (
        "W8-16",
        "ignore persisted street",
        R,
        "if tuple(source) != reconstructed:",
        "if tuple(row[:2] + row[3:] for row in source) != tuple(row[:2] + row[3:] for row in reconstructed):",
        P,
    ),
    (
        "W8-17",
        "ignore player in selected key",
        R,
        SEL,
        "any(number == context.action_no for _, number in allowed)",
        FILTER_TEST,
    ),
    (
        "W8-18",
        "unknown rate becomes zero",
        A,
        "return DrawRateEstimate(state, None, numerator, denominator, unknown, unsupported)",
        "return DrawRateEstimate(state, 0.0, numerator, denominator, unknown, unsupported)",
        "tests/test_draw_advantage.py",
    ),
    (
        "W8-19",
        "count unavailable twice",
        R,
        'excluded["hand_unavailable"] += 1',
        'excluded["hand_unavailable"] += 2',
        "tests/test_research_draw_advantage.py",
    ),
    (
        "W8-20",
        "multiply hero decision by pair count",
        R,
        "comparisons.append(comparison)",
        "comparisons.extend([comparison] * max(1, len(opponent_counts)))",
        FILTER_TEST,
    ),
]


def _git_executable():
    executable = shutil.which("git")
    if not executable:
        raise RuntimeError("Git executable not found")
    return str(Path(executable).resolve())


def cmd(args, cwd, env=None):
    # Only the local Git executable and this Python interpreter are permitted.
    executable = _git_executable() if args[0] == "git" else sys.executable
    if args[0] not in ("git", sys.executable):
        raise ValueError("Unexpected executable")
    command = [executable, *args[1:]]
    return subprocess.run(  # nosec B603  # nosemgrep
        command, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False
    )


def _pytest(tree, env, tests):
    return cmd(
        [sys.executable, "-B", "-m", "pytest", "-q", "--tb=short", "-m", "", "-p", "no:cacheprovider", *tests],
        tree,
        env,
    )


def _apply_overlays(repo, tree, overlays):
    for patch in overlays:
        if not re.fullmatch(r"[0-9a-f]{40}", patch):
            raise ValueError("Overlay must be a full Git commit SHA")
        diff = subprocess.run(  # nosec B603  # nosemgrep
            [_git_executable(), "diff", patch + "^", patch, "--"], cwd=repo, stdout=subprocess.PIPE, check=True
        ).stdout
        applied = subprocess.run(  # nosec B603  # nosemgrep
            [_git_executable(), "apply", "-"],
            cwd=tree,
            input=diff,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        if applied.returncode:
            raise RuntimeError(applied.stdout.decode())


def _mutate(tree, env, spec):
    id_, description, file, old, new, selector = spec
    path = tree / file
    original = path.read_bytes()
    text = original.decode()
    start = time.monotonic()
    result = {"id": id_, "description": description, "file": file, "selector": selector}
    if text.count(old) != 1:
        result.update(status="INVALID", detail="anchor count " + str(text.count(old)))
    else:
        try:
            path.write_text(text.replace(old, new, 1))
            test = _pytest(tree, env, selector.split())
            out = test.stdout
            if test.returncode == 0:
                status = "SURVIVED"
            elif test.returncode == 1 and "FAILED " in out and "ERROR collecting" not in out:
                status = "KILLED"
            else:
                status = "INVALID"
            result.update(status=status, exit_code=test.returncode, detail=out[-3500:])
        finally:
            path.write_bytes(original)
    result["seconds"] = round(time.monotonic() - start, 2)
    return result


def _campaign(repo, tree, args, selected, env, revision):
    _apply_overlays(repo, tree, args.overlay)
    tests = sorted(set(test for spec in selected for test in spec[-1].split()))
    for test in tests:
        if not (tree / test.split("::")[0]).exists():
            raise RuntimeError("Missing test: " + test)
    baseline = _pytest(tree, env, tests)
    if baseline.returncode:
        raise RuntimeError("Baseline failed:\n" + baseline.stdout[-8000:])
    results = []
    for spec in selected:
        result = _mutate(tree, env, spec)
        results.append(result)
        print(result["id"], result["status"], result["seconds"], flush=True)
        Path(args.output).write_text(
            json.dumps(
                {
                    "revision": revision,
                    "overlays": args.overlay,
                    "baseline": baseline.stdout[-3500:],
                    "results": results,
                },
                indent=2,
            )
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--only", default="")
    parser.add_argument("--overlay", action="append", default=[])
    args = parser.parse_args()
    repo = Path(args.repo).resolve()
    revision = cmd(
        ["git", "rev-parse", "--verify", "--end-of-options", args.revision + "^{commit}"], repo
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid Git revision")
    selected = [s for s in CAT if not args.only or s[0] in args.only.split(",")]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1")
    with tempfile.TemporaryDirectory(prefix="fpdb-wave9-mutations-") as tmp:
        tree = Path(tmp) / "candidate"
        added = cmd(["git", "worktree", "add", "--detach", str(tree), revision], repo)
        if added.returncode:
            raise RuntimeError(added.stdout)
        try:
            _campaign(repo, tree, args, selected, env, revision)
        finally:
            removed = cmd(["git", "worktree", "remove", "--force", str(tree)], repo)
            if removed.returncode:
                raise RuntimeError(removed.stdout)


if __name__ == "__main__":
    main()
