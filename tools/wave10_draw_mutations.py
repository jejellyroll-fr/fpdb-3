"""Run isolated, exact-source mutations against named draw contract tests."""

import argparse
import ast
import hashlib
import json
import multiprocessing
import sys
import tempfile
import time
from pathlib import Path

if __package__:
    from tools.wave10_git_head import read_head, validate_sha
    from tools.wave10_mutation_worker import run_pytest
else:
    from wave10_git_head import read_head, validate_sha
    from wave10_mutation_worker import run_pytest

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = "2ea949ea6632d5b1dc7c1dbce702d9b188eefb59"
# Source fingerprints allow replay after a temporary integration branch is removed.
SOURCE_SHA256 = {
    "draw_advantage": "a1e76babeb50282c0fa173c2193f069e9178337429da438a253743a9329c94b4",
    "draw_advantage_matrix": "e49f78c4c996b5a38de0dca75d8be4d9d4a6ad0b11e77ebd111920e9bae303b6",
    "draw_choice_origin": "5f60256b20e849d40ab31743bfc8d798bea1e539ee5afa7ec253ed2e55c2b3d4",
    "draw_evidence": "3b689881d8fe901ebade24e662dc0e1b35659c5fd497c284843b5ba2f5a92554",
    "draw_response_advantage": "167d5faf2b9fc71354d7f25f2d19c661322e2eec3a4c83412bfa29c26e5e1d25",
    "fixed_limit_eligibility": "42887a735036413b096ec2001fd159abf80e8b745f8cfae79010869cb0e98944",
    "fixed_limit_profiles": "3b96dedd041bcf57195b11cf3b43ccf57bab64bbd85563a7c5a6bca7c443dc4c",
    "research_draw_advantage": "b5b9a4f79efbc9ba4a7a0e4db29c1efba12079d6034b12d27d71d92dcea3dff1",
}
S = "tests/test_wave10_statistical_contract.py::"
D = "tests/test_wave9_draw_evidence.py::"
F = "tests/test_wave10_fixed_limit_policies.py::"
R = "tests/test_wave9_fixed_limit_rights.py::"
C = "tests/test_draw_choice_origin.py::"
MUTATIONS = [
    (
        "01",
        "draw_advantage",
        "if own < opponent_count:",
        "if own > opponent_count:",
        S + "test_opening_populations_are_hand_counted",
    ),
    (
        "02",
        "draw_advantage",
        "if own < opponent_count:",
        "if own <= opponent_count:",
        S + "test_opening_populations_are_hand_counted",
    ),
    (
        "03",
        "draw_advantage_matrix",
        "if hero_count < opponent_count:",
        "if min(hero_count, 3) < min(opponent_count, 3):",
        S + "test_multiway_decisions_and_pairs_have_different_grains",
    ),
    (
        "04",
        "draw_advantage",
        "return DrawRateEstimate(state, None, numerator, denominator, unknown, unsupported)",
        "return DrawRateEstimate(state, 0.0, numerator, denominator, unknown, unsupported)",
        "tests/test_draw_advantage.py::test_unknown_unsupported_and_low_sample_rates_are_not_zero",
    ),
    (
        "05",
        "draw_evidence",
        "if explicit_pat:\n        valid_report",
        "if explicit_pat or count == 0:\n        valid_report",
        S + "test_zero_discard_without_pat_evidence_is_invalid",
    ),
    (
        "06",
        "draw_choice_origin",
        "if evidence.kind == ChoiceKind.AUTO_PAT:\n        if count == 0:\n            return ChoiceOrigin.AUTOMATIC, None",
        "if evidence.kind == ChoiceKind.AUTO_PAT:\n        if count == 0:\n            return ChoiceOrigin.VOLUNTARY, None",
        C + "test_explicit_cause_requires_a_matching_observed_exchange",
    ),
    (
        "07",
        "draw_evidence",
        'and (variant not in {"27_1draw", "a5_1draw", "fivedraw"} or value == 1)',
        "and True",
        "tests/test_wave10_native_a5.py::test_native_fold_rejects_mismatched_evidence",
    ),
    (
        "08",
        "draw_evidence",
        'if getattr(event, "player_id", None) == player',
        'if getattr(event, "player_id", None) != player',
        D + "test_source_events_are_selected_by_player_and_round_in_any_order",
    ),
    (
        "09",
        "draw_advantage_matrix",
        "counts[classify_multiway(decision.hero_count, decision.opponent_counts, decision.variant)] += 1",
        "counts[classify_multiway(decision.hero_count, decision.opponent_counts, decision.variant)] += max(1, len(decision.opponent_counts))",
        S + "test_multiway_decisions_and_pairs_have_different_grains",
    ),
    (
        "10",
        "fixed_limit_eligibility",
        "        state._count_cap_unit(rules.blind_counts_toward_cap)",
        "        state._count_cap_unit(rules.blind_counts_toward_cap)\n        state._count_cap_unit(rules.blind_counts_toward_cap)",
        F + "test_live_big_blind_is_counted_once_only_when_policy_requires",
    ),
    (
        "11",
        "fixed_limit_eligibility",
        "state._count_cap_unit(rules.blind_counts_toward_cap)",
        "state._count_cap_unit(False)",
        F + "test_live_big_blind_is_counted_once_only_when_policy_requires",
    ),
    (
        "12",
        "fixed_limit_eligibility",
        'count = self.round_start_count if population == "nonfolded" else self.round_start_with_chips',
        'count = len(self.stacks.keys() - self.folded) if population == "nonfolded" else self.round_start_with_chips',
        F + "test_heads_up_transition_uses_configured_population_instant",
    ),
    (
        "13",
        "fixed_limit_eligibility",
        "return count == 2",
        'return count == 2 or (timing == "decision" and len(self.stacks.keys() - self.folded - self.all_in) == 2)',
        F + "test_third_all_in_is_not_a_two_player_hand",
    ),
    (
        "14",
        "fixed_limit_eligibility",
        'if rules.max_full_bets is None or rules.max_full_bets <= 0:\n            return None, "fixed_limit_rule_unknown"',
        "if rules.max_full_bets is None or rules.max_full_bets <= 0:\n            return True, None",
        F + "test_invalid_profile_and_unknown_cap_are_conservative",
    ),
    (
        "15",
        "fixed_limit_eligibility",
        "fraction = rules.all_in_full_bet_fraction\n        if rules.bet_size <= 0 or fraction is None or fraction <= 0:",
        'fraction = rules.all_in_full_bet_fraction or Decimal("0.5")\n        if rules.bet_size <= 0 or fraction is None or fraction <= 0:',
        S + "test_unknown_short_all_in_threshold_cannot_grant_raise",
    ),
    (
        "16",
        "fixed_limit_eligibility",
        "return rules.cumulative_short_all_ins",
        "return True",
        F + "test_short_all_ins_do_not_reopen_without_explicit_cumulative_policy",
    ),
    (
        "17",
        "fixed_limit_eligibility",
        'if reopened is None:\n            return None, self.cap_accounting_reason or "reopening_rule_unknown"\n        if not reopened:',
        'if reopened is None:\n            return None, self.cap_accounting_reason or "reopening_rule_unknown"\n        if False:',
        F + "test_reopening_threshold_is_inclusive_and_independent_of_cap",
    ),
    (
        "18",
        "draw_evidence",
        "return _integer(source) and _integer(decision) and decision >= 0 and source >= decision",
        "return False",
        D + "test_future_source_cannot_change_a_past_decision",
    ),
    (
        "19",
        "fixed_limit_profiles",
        'gametype.get("category") == "27_3draw"',
        'gametype.get("category") in {"27_3draw", "a5_3draw"}',
        "tests/test_wave9_a5_rules.py::test_a5_never_inherits_pokerstars_27_rules",
    ),
    (
        "20",
        "draw_advantage",
        'action_type == "raises" and getattr(context, "can_raise", None) is False',
        'action_type == "raises" and getattr(context, "can_raise", None) is not True',
        "tests/test_wave9_fold_evidence.py::test_observed_responses_keep_unknown_raise_rights_in_denominator",
    ),
    (
        "21",
        "draw_advantage",
        '"draw_variant_unsupported": "variant_unsupported"',
        '"draw_variant_unsupported": "bettor_draw_missing"',
        "tests/test_wave9_fold_evidence.py::test_unsupported_variant_is_not_missing_bettor_evidence",
    ),
    (
        "22",
        "research_draw_advantage",
        "decision_key = (database_hand_id, *tuple(decision_key)[1:])",
        "decision_key = (site_hand_id, *tuple(decision_key)[1:])",
        "tests/test_wave9_native_draw_oracle.py::test_native_triple_draw_persisted_decisions",
    ),
    (
        "23",
        "fixed_limit_eligibility",
        'if not responders:\n            return "no_responsive_opponent"',
        'if False:\n            return "no_responsive_opponent"',
        "tests/test_fixed_limit_eligibility.py::test_call_is_legal_but_raise_is_not_when_only_opponent_is_all_in",
    ),
    (
        "24",
        "draw_response_advantage",
        'response_right = getattr(context, "can_call" if action_type == "calls" else "can_fold" if action_type == "folds" else "can_raise", None)',
        'response_right = getattr(context, "can_call" if action_type == "calls" else "can_fold" if action_type == "folds" else "can_raise", None)\n    if action_type == "raises" and can_raise is None:\n        can_raise = response_right = True',
        S + "test_observed_raise_does_not_prove_raise_eligibility",
    ),
    (
        "25",
        "draw_choice_origin",
        "identity, observation.source_action_no, count, origin, reason, source.source_version, source.rule_version",
        "identity, observation.source_action_no, None if origin == ChoiceOrigin.AUTOMATIC else count, origin, reason, source.source_version, source.rule_version",
        C + "test_observed_pat_is_unchanged_when_only_cause_changes",
    ),
]


def classify_execution(exit_code, events):
    """Only test assertion failures kill a mutant; infrastructure errors block it."""
    if events is None:
        return "BLOCKED", "overlay or pytest exited without evidence"
    if any(event["phase"] != "call" for event in events):
        phases = sorted({event["phase"] for event in events if event["phase"] != "call"})
        return "BLOCKED", "pytest failure in " + ", ".join(phases)
    if any(not event["assertion"] for event in events):
        errors = sorted({event["exception"] for event in events if not event["assertion"]})
        return "BLOCKED", "unexpected test exception: " + ", ".join(errors)
    if exit_code == 1 and events:
        return "KILLED", None
    if exit_code == 0 and not events:
        return "SURVIVED", None
    return "BLOCKED", f"unexpected pytest exit code {exit_code}"


def validate_revision(value):
    """Validate a caller-supplied full revision."""
    return validate_sha(value)


def _interpret_evidence(evidence):
    if "error" in evidence:
        return {"status": "BLOCKED", "reason": "worker error: " + evidence["error"]}
    if evidence["skipped"]:
        return {"status": "BLOCKED", "reason": "selected tests were skipped"}
    if evidence["code"] == 0 and not evidence["passed"]:
        return {"status": "BLOCKED", "reason": "no selected test passed"}
    status, reason = classify_execution(evidence["code"], evidence["events"])
    result = {
        "status": status,
        "exit_code": evidence["code"],
        "failing_tests": [event["node"] for event in evidence["events"] if event["assertion"]],
        "passed_tests": evidence["passed"],
        "skipped_tests": evidence["skipped"],
    }
    if reason:
        result["reason"] = reason
    return result


def _receive_worker_result(process, destination, deadline):
    process.join(max(0, deadline - time.monotonic()))
    if process.is_alive():
        return {"status": "BLOCKED", "reason": "timeout"}
    if process.exitcode != 0:
        return {"status": "BLOCKED", "reason": f"worker exited with code {process.exitcode}"}
    if not destination.is_file():
        return {"status": "BLOCKED", "reason": "worker exited without evidence"}
    with destination.open("rb") as stream:
        payload = stream.read(1_000_001)
    if len(payload) > 1_000_000:
        return {"status": "BLOCKED", "reason": "worker evidence exceeds size limit"}
    return _interpret_evidence(json.loads(payload.decode("utf-8")))


def _reap_worker(process):
    if process.pid is None:
        return
    if process.is_alive():
        process.terminate()
        process.join(5)
    if process.is_alive():
        process.kill()
    process.join()
    process.close()


def execute_mutant(overlay, module, test, timeout=120):
    """Run pytest in a fresh spawned interpreter and always reap the worker."""
    start = time.monotonic()
    context = multiprocessing.get_context("spawn")
    with tempfile.TemporaryDirectory(prefix="wave10-evidence-") as directory:
        destination = Path(directory) / "evidence.json"
        process = context.Process(target=run_pytest, args=(str(destination), str(ROOT), str(overlay), module, test))
        try:
            process.start()
            result = _receive_worker_result(process, destination, start + timeout)
        except (OSError, RuntimeError, ValueError, UnicodeError) as exc:
            result = {"status": "BLOCKED", "reason": "worker startup or transport error: " + type(exc).__name__}
        finally:
            _reap_worker(process)
    result["duration_seconds"] = round(time.monotonic() - start, 3)
    return result


def _validate_run(ids, execution_base_sha):
    valid = {row[0] for row in MUTATIONS}
    if ids is not None and (not ids or set(ids) - valid):
        raise ValueError("Select known mutation IDs, got " + ", ".join(sorted(set(ids) - valid)))
    head = validate_revision(execution_base_sha)
    if read_head(ROOT) != head:
        raise ValueError("execution base SHA differs from checkout HEAD")
    return head


def run(ids, execution_base_sha=None):
    head = _validate_run(ids, execution_base_sha)
    results = []
    for ident, module, old, new, test in MUTATIONS:
        if ids and ident not in ids:
            continue
        path = ROOT / "fpdb_3_legacy" / (module + ".py")
        result = {
            "id": ident,
            "file": "fpdb_3_legacy/" + module + ".py",
            "test": test,
            "reference_sha": REFERENCE,
            "execution_base_sha": head,
            "change_from": old,
            "change_to": new,
        }
        if not path.is_file():
            result.update(status="BLOCKED", reason="required production module is absent", duration_seconds=0)
            results.append(result)
            continue
        source = path.read_text(encoding="utf-8")
        source_hash = hashlib.sha256(source.encode()).hexdigest()
        result["source_sha256"] = source_hash
        if source_hash != SOURCE_SHA256[module]:
            result.update(
                status="BLOCKED",
                reason="production module differs from pinned cumulative fingerprint",
                duration_seconds=0,
            )
            results.append(result)
            continue
        if not (ROOT / test.split("::")[0]).is_file():
            result.update(status="BLOCKED", reason="target test requires an unmerged dependency", duration_seconds=0)
            results.append(result)
            continue
        if old in source:
            line = source[: source.index(old)].count("\n") + 1
            functions = [
                node
                for node in ast.walk(ast.parse(source))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= line <= node.end_lineno
            ]
            result["function"] = (
                min(functions, key=lambda node: node.end_lineno - node.lineno).name if functions else "<module>"
            )
        count = source.count(old)
        if count != 1:
            result.update(status="BLOCKED", reason=f"anchor count {count}", duration_seconds=0)
            results.append(result)
            continue
        changed = source.replace(old, new, 1)
        result["mutant_sha256"] = hashlib.sha256(changed.encode()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="wave10-mutant-") as tmp:
            overlay = Path(tmp) / "fpdb_3_legacy"
            overlay.mkdir()
            module_path = overlay / (module + ".py")
            module_path.write_text(source, encoding="utf-8", newline="\n")
            baseline = execute_mutant(overlay, module, test)
            result["baseline"] = baseline
            if baseline["status"] != "SURVIVED" or not baseline.get("passed_tests") or baseline.get("skipped_tests"):
                result.update(
                    status="BLOCKED", reason="unmutated baseline did not pass all selected tests", duration_seconds=0
                )
            else:
                module_path.write_text(changed, encoding="utf-8", newline="\n")
                result.update(execute_mutant(overlay, module, test))
        results.append(result)
        print(ident, result["status"], flush=True, file=sys.stderr)
    return results


def render_report(results):
    """Render the checked-in report from the same evidence as the JSON output."""
    from collections import Counter

    counts = Counter(row["status"] for row in results)
    head = results[0]["execution_base_sha"] if results else "unknown"
    lines = [
        "# Wave 10 — campagne ciblée de mutations",
        "",
        f"Révision de départ vérifiée sur HEAD `{head}`. Les empreintes attendues correspondent au cumul local `{REFERENCE}`. Les modules différents ou absents et les tests non disponibles sont marqués BLOCKED.",
        "",
        f"Résultat de cette exécution, {counts['KILLED']} KILLED, {counts['BLOCKED']} BLOCKED, {counts['SURVIVED']} SURVIVED et {counts['EQUIVALENT']} EQUIVALENT.",
        "",
        "Chaque test sélectionné doit réussir sans mutation, sans aucun skip. Seule une assertion échouant dans un test compte ensuite comme mutation tuée. Les erreurs de collecte, de préparation, de nettoyage et les exceptions inattendues bloquent le résultat. Cette campagne ciblée ne mesure pas une couverture exhaustive.",
        "",
        "Les changements et empreintes figurent dans les [résultats JSON](wave10-mutation-results.json).",
        "",
        "| ID | Test prévu | Résultat | Durée (s) | Motif du blocage |",
        "|---|---|---|---:|---|",
    ]
    for row in results:
        lines.append(
            f"| {row['id']} | {row['test'].split('::')[-1]} | {row['status']} | {row['duration_seconds']} | {row.get('reason', '')} |"
        )
    lines += [
        "",
        "## Dépendances et reproduction",
        "",
        "Les politiques de plafonds et de blindes dépendent de [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570). Les contrôles natifs dépendent de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571). Les mutations d’origine du PAT dépendent de [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568). Après intégration, vérifier les sources avant de renouveler les empreintes et les résultats.",
        "",
        "~~~sh",
        'uv run --no-sync python tools/wave10_draw_mutations.py --execution-base-sha "$(git rev-parse --verify HEAD)" --output /tmp/wave10-mutation-results.json --report /tmp/wave10-mutation-report.md',
        "~~~",
        "",
        "Un code de sortie non nul signale un mutant bloqué ou survivant.",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-base-sha", required=True, help="Full Git HEAD SHA supplied by the caller")
    parser.add_argument("--ids", nargs="*", default=None)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        results = run(args.ids, args.execution_base_sha)
    except ValueError as exc:
        parser.error(str(exc))
    if args.report:
        args.report.write_text(render_report(results), encoding="utf-8", newline="\n")
    output = json.dumps(results, indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8", newline="\n")
    else:
        print(output, end="")
    return int(any(row["status"] != "KILLED" for row in results))


if __name__ == "__main__":
    sys.exit(main())
