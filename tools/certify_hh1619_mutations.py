"""Run bounded semantic mutations in a disposable, clean Git worktree.

Usage: python tools/certify_hh1619_mutations.py --worktree /path/to/disposable
The worktree must contain the integrated controls. Its source is restored after
each test, including on failure. No database outside pytest's fixtures is used.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Mutation:
    code: str
    description: str
    path: str
    before: str
    after: str
    test: str


def m(code, description, path, before, after, test):
    return Mutation(code, description, path, before, after, test)


MUTATIONS = (
    m(
        "M01",
        "forced bring-in treated as a voluntary completion",
        "stud_cfi.py",
        'if action == "bringin":\n            bring_in_player = player\n            continue',
        'if action == "bringin":\n            bring_in_player = "__other__"\n            action = "completes"',
        "tests/test_stud_bring_in_rights.py::test_s01_s03_first_in_limp_and_poster_open_are_separate",
    ),
    m(
        "M02",
        "short increase treated as full completion",
        "stud_cfi.py",
        'reaches_full = small_bet is not None and (\n        target == small_bet or (target is None and action in {"complete", "completes"})',
        'reaches_full = small_bet is not None and (\n        target is not None or (target is None and action in {"complete", "completes"})',
        "tests/test_stud_bring_in_rights.py::test_wager_ledger_distinguishes_poster_limp_completion_short_and_raise",
    ),
    m(
        "M03",
        "legality inferred from observed completion",
        "stud_cfi.py",
        "can_complete = (full_completion_legal or {}).get(key) if key is not None else None",
        "can_complete = True if completion else ((full_completion_legal or {}).get(key) if key is not None else None)",
        "tests/test_stud_bring_in_rights.py::test_observed_completion_does_not_prove_legal_opportunity",
    ),
    m(
        "M04",
        "folded card treated as live",
        "stud_cfi.py",
        "live = set(remaining) - set(folded) - {player}",
        "live = (set(remaining) | set(folded)) - {player}",
        "tests/test_stud_bring_in_rights.py::test_s05_s06_live_ties_folded_cards_and_unknown_doors",
    ),
    m(
        "M05",
        "future Razz public cards used at an earlier decision",
        "player_situations.py",
        "name not in never_upcards and index <= street + 1",
        "name not in never_upcards and index <= street + 2",
        "tests/test_razz_visible_decisions.py::test_fourth_street_prefix_ignores_later_upcards_private_cards_and_payouts",
    ),
    m(
        "M06",
        "sixth street substituted for seventh",
        "analytics_definitions.d/core.json",
        '"street_index": [4, 4],\n        "action_taken": ["calls"],\n        "showdown_seen": true',
        '"street_index": [3, 3],\n        "action_taken": ["calls"],\n        "showdown_seen": true',
        "tests/test_final_street_call_analytics.py::test_sixth_street_call_with_known_showdown_is_not_final_call",
    ),
    m(
        "M08",
        "multiple payments treated as separate scoops",
        "pot_settlement_evidence.py",
        "if share == 1:",
        "if share == 1 and sum(p.seat == seat for p in pot.payments) == 1:",
        "tests/test_pot_settlement_evidence.py::test_scoops_ties_and_true_quarters",
    ),
    m(
        "M09",
        "quarter entitlement omitted",
        "pot_settlement_evidence.py",
        "if share == Fraction(1, 4):",
        "if share == Fraction(1, 2):",
        "tests/test_pot_settlement_evidence.py::test_scoops_ties_and_true_quarters",
    ),
    m(
        "M10",
        "refund subtracted twice",
        "pot_settlement_evidence.py",
        "gross + external - returned - paid - charges",
        "gross + external - 2 * returned - paid - charges",
        "tests/test_pot_settlement_evidence.py::test_gross_net_summary_and_returns",
    ),
    m(
        "M11",
        "wrong seat award accepted",
        "pot_settlement_evidence.py",
        "if expected_seats != actual_seats:",
        "if False and expected_seats != actual_seats:",
        "tests/test_pot_settlement_evidence.py::test_equal_total_swapped_seats_fails_and_missing_mapping_is_insufficient",
    ),
    m(
        "M12",
        "missing draw treated as PAT",
        "player_situations.py",
        'explicit_pat = word == "stands pat"',
        'explicit_pat = word == "stands pat" or value is None',
        "tests/test_hh1619_boundary_controls.py::test_missing_discard_amount_is_not_a_pat",
    ),
    m(
        "M13",
        "unknown PAT origin treated as voluntary",
        "draw_choice_origin.py",
        "return _unknown_choice(identity, error, observation.source_action_no, count)",
        "return DrawChoice(identity, observation.source_action_no, count, ChoiceOrigin.VOLUNTARY, None)",
        "tests/test_draw_choice_origin.py::test_observed_pat_is_unchanged_when_only_cause_changes",
    ),
    m(
        "M14",
        "checked-through counted as check-raise opportunity",
        "draw_response_advantage.py",
        "len(bets) == 1\n        and bets[0].player_id == bettor",
        "len(bets) <= 1\n        and (not bets or bets[0].player_id == bettor)",
        "tests/test_hh1619_boundary_controls.py::test_check_through_cannot_be_a_check_raise_even_with_inconsistent_facing_label",
    ),
    m(
        "M15",
        "direct raise treated as check-raise",
        "draw_response_advantage.py",
        "    if not hero_checks or any(",
        "    if not hero_checks:\n        return True\n    if any(",
        "tests/test_draw_response_advantage.py::test_check_raise_rejects_missing_prefix_wrong_bettor_or_no_reopening",
    ),
    m(
        "M16",
        "D3 and D4 collapsed before comparison",
        "draw_advantage_matrix.py",
        "if hero_count < opponent_count:",
        "if min(hero_count, 3) < min(opponent_count, 3):",
        "tests/test_draw_advantage_matrix.py::test_exact_d3_vs_d4_is_advantage_even_when_both_display_as_d3_plus",
    ),
    m(
        "M17",
        "one decision counted per opponent",
        "draw_advantage_matrix.py",
        "counts[classify_multiway(decision.hero_count, decision.opponent_counts, decision.variant)] += 1",
        "counts[classify_multiway(decision.hero_count, decision.opponent_counts, decision.variant)] += len(decision.opponent_counts)",
        "tests/test_draw_advantage_matrix.py::test_global_summary_counts_one_category_per_decision_not_per_pair",
    ),
    m(
        "M19",
        "cash heads-up exception inferred from tournament field",
        "fixed_limit_profiles.py",
        "heads_up_timing=candidate.policy.heads_up.cash_heads_up_timing,",
        "heads_up_timing=candidate.policy.heads_up.tournament_heads_up_timing,",
        "tests/test_hh1619_boundary_controls.py::test_cash_profile_uses_cash_timing_even_when_tournament_timing_is_known",
    ),
    m(
        "M20",
        "draw variants pooled",
        "draw_choice_origin.py",
        "current_scope = (choice.identity.variant, choice.identity.draw_number)",
        'current_scope = ("all", choice.identity.draw_number)',
        "tests/test_hh1619_boundary_controls.py::test_voluntary_choices_do_not_pool_different_variants",
    ),
    m(
        "M21",
        "timeout assigned to another actor or round",
        "draw_choice_origin.py",
        "if (row.hand_id, row.player_id, row.draw_number) == (hand_id, player_id, draw_number)",
        "if row.hand_id == hand_id",
        "tests/test_draw_choice_origin.py::test_unrelated_or_unversioned_timeout_never_proves_automatic_pat",
    ),
    m(
        "M22",
        "distinct players merged under one alias",
        "anonymize_hh.py",
        "if len(set(mapping.names.values())) != len(mapping.names):",
        "if False:",
        "tests/test_mixed_intake_synthetic.py::test_mapping_rejects_colliding_aliases_without_writing",
    ),
)

UNIMPLEMENTED = {
    "M07": "No actionless all-in call classifier is exercised by these controls.",
    "M18": "Break pressure is exposed as context; no dedicated persisted break metric is implemented.",
}


def run_test(root: Path, test: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(root / ".cert-test-home")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider", "--disable-warnings", test],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        timeout=180,
        check=False,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worktree", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.worktree.resolve()
    if root == Path(__file__).resolve().parents[1]:
        parser.error("use a separate disposable worktree")
    git_path = shutil.which("git")
    if git_path is None:
        parser.error("Git executable is required")
    git = str(Path(git_path).resolve())
    status = subprocess.run(
        [git, "status", "--porcelain", "--untracked-files=no"], cwd=root, capture_output=True, text=True, check=True
    )
    if status.stdout:
        parser.error("tracked files must be clean")
    head = subprocess.run(
        [git, "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()
    results = []
    for mutation in MUTATIONS:
        path = root / "fpdb_3_legacy" / mutation.path
        original = path.read_bytes()
        before, after = mutation.before.encode(), mutation.after.encode()
        if original.count(before) != 1:
            results.append({"code": mutation.code, "status": "UNKNOWN", "reason": "mutation anchor not unique"})
            continue
        baseline = run_test(root, mutation.test)
        if baseline.returncode != 0:
            results.append(
                {
                    "code": mutation.code,
                    "status": "UNKNOWN",
                    "reason": "baseline failed",
                    "output": baseline.stdout[-2000:],
                }
            )
            continue
        try:
            path.write_bytes(original.replace(before, after))
            changed = run_test(root, mutation.test)
        finally:
            path.write_bytes(original)
        assertion_failure = changed.returncode == 1 and "FAILED " in changed.stdout and "ERROR " not in changed.stdout
        outcome = "KILLED" if assertion_failure else "SURVIVED" if changed.returncode == 0 else "UNKNOWN"
        results.append(
            {
                "code": mutation.code,
                "description": mutation.description,
                "test": mutation.test,
                "baseline_exit": baseline.returncode,
                "mutant_exit": changed.returncode,
                "status": outcome,
                "output": changed.stdout[-3000:],
            }
        )
    results.extend({"code": code, "status": "N/A", "reason": reason} for code, reason in UNIMPLEMENTED.items())
    results.sort(key=lambda result: result["code"])
    args.output.write_text(json.dumps({"revision": head, "results": results}, indent=2) + "\n", encoding="utf-8")
    print("\n".join(f"{r['code']} {r['status']}" for r in results))
    return int(any(r["status"] in {"UNKNOWN", "SURVIVED"} for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
