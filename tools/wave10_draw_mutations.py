"""Run isolated, exact-source mutations against named draw contract tests."""

import argparse
import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = "7ed33f719a2e4f07f02647799ce8aab7559d1f98"
# Source fingerprints allow replay after a temporary integration branch is removed.
# The fixed-limit fingerprint includes the reviewed SQL decimal serialization in be596e42e.
SOURCE_SHA256 = {
    "draw_advantage": "a1e76babeb50282c0fa173c2193f069e9178337429da438a253743a9329c94b4",
    "draw_advantage_matrix": "e49f78c4c996b5a38de0dca75d8be4d9d4a6ad0b11e77ebd111920e9bae303b6",
    "draw_choice_origin": "5f60256b20e849d40ab31743bfc8d798bea1e539ee5afa7ec253ed2e55c2b3d4",
    "draw_evidence": "3b689881d8fe901ebade24e662dc0e1b35659c5fd497c284843b5ba2f5a92554",
    "draw_response_advantage": "167d5faf2b9fc71354d7f25f2d19c661322e2eec3a4c83412bfa29c26e5e1d25",
    "fixed_limit_eligibility": "3e7905560d0635022af6e77a510e576a85d184d1f08db3578f3ee4ff65e1cfad",
    "fixed_limit_profiles": "3b96dedd041bcf57195b11cf3b43ccf57bab64bbd85563a7c5a6bca7c443dc4c",
    "research_draw_advantage": "288bdadacdbf86a3211438a8d8809aa2d4573d0a6adfb0aec17615ba59455870",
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
        'if not reopened:\n            return False, "action_not_reopened"',
        'if False:\n            return False, "action_not_reopened"',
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

BOOTSTRAP = """
import importlib, json, pathlib, sys
import fpdb_3_legacy
overlay, module, *args = sys.argv[1:]
fpdb_3_legacy.__path__.insert(0, overlay)
loaded = importlib.import_module("fpdb_3_legacy." + module)
assert pathlib.Path(loaded.__file__).resolve().is_relative_to(pathlib.Path(overlay).resolve())
import pytest

class Evidence:
    def __init__(self):
        self.events = []
        self.passed = 0
        self.skipped = 0

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        report = outcome.get_result()
        if call.when == "call" and report.passed:
            self.passed += 1
        if report.skipped:
            self.skipped += 1
        if report.failed:
            exc = call.excinfo
            is_test_assertion = False
            if exc is not None and exc.type is AssertionError and call.when == "call":
                path = pathlib.Path(str(exc.traceback[-1].path)).resolve()
                is_test_assertion = path.is_relative_to(pathlib.Path("tests").resolve())
            self.events.append({
                "phase": call.when, "assertion": is_test_assertion,
                "exception": exc.type.__name__ if exc is not None else "unknown",
                "node": item.nodeid,
            })

    def pytest_collectreport(self, report):
        if report.failed:
            self.events.append({"phase": "collection", "assertion": False, "exception": "collection error"})

evidence = Evidence()
code = pytest.main(args, plugins=[evidence])
(pathlib.Path(overlay).parent / "evidence.json").write_text(json.dumps({
    "events": evidence.events, "passed": evidence.passed, "skipped": evidence.skipped
}))
sys.exit(code)
"""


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


def executable_paths():
    """Validate executable paths without resolving the virtualenv Python symlink."""
    python = sys.executable
    git = shutil.which("git")
    for name, path in (("Python", python), ("Git", git)):
        if not path or not os.path.isabs(path) or not os.path.isfile(path) or not os.access(path, os.X_OK):
            raise RuntimeError(f"An absolute executable {name} installation is required")
    return python, str(Path(git).resolve())


def revision(git):
    result = subprocess.run(
        [git, "rev-parse", "HEAD"],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        shell=False,
        timeout=30,
    )
    return result.stdout.strip()


def execute_mutant(python, overlay, module, test):
    result = {}
    start = time.monotonic()
    evidence_path = overlay.parent / "evidence.json"
    evidence_path.unlink(missing_ok=True)
    try:
        proc = subprocess.run(
            [
                python,
                "-c",
                BOOTSTRAP,
                str(overlay),
                module,
                "-q",
                "--tb=short",
                "--disable-warnings",
                test,
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            shell=False,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            text=True,
            capture_output=True,
            timeout=120,
        )
        evidence = json.loads(evidence_path.read_text()) if evidence_path.is_file() else None
        events = evidence["events"] if evidence is not None else None
        status, reason = classify_execution(proc.returncode, events)
        result["passed_tests"] = evidence["passed"] if evidence is not None else 0
        result["skipped_tests"] = evidence["skipped"] if evidence is not None else 0
        failures = [event["node"] for event in events or [] if event["assertion"]]
        result.update(status=status, exit_code=proc.returncode, failing_tests=failures)
        if reason:
            result["reason"] = reason

    except subprocess.TimeoutExpired:
        result.update(status="BLOCKED", reason="timeout")
    result["duration_seconds"] = round(time.monotonic() - start, 3)
    return result


def run(ids):
    valid = {row[0] for row in MUTATIONS}
    if ids is not None and (not ids or set(ids) - valid):
        raise ValueError("Select known mutation IDs, got " + ", ".join(sorted(set(ids) - valid)))
    results = []
    python, git = executable_paths()
    head = revision(git)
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
        source = path.read_text()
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
            module_path.write_text(source)
            baseline = execute_mutant(python, overlay, module, test)
            result["baseline"] = baseline
            if baseline["status"] != "SURVIVED" or not baseline.get("passed_tests") or baseline.get("skipped_tests"):
                result.update(
                    status="BLOCKED", reason="unmutated baseline did not pass all selected tests", duration_seconds=0
                )
            else:
                module_path.write_text(changed)
                result.update(execute_mutant(python, overlay, module, test))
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
        f"Révision de départ de cette exécution `{head}`. Les empreintes attendues correspondent au cumul local `{REFERENCE}`. Les modules différents ou absents et les tests non disponibles sont marqués BLOCKED.",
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
        "uv run --no-sync python tools/wave10_draw_mutations.py --output /tmp/wave10-mutation-results.json --report /tmp/wave10-mutation-report.md",
        "~~~",
        "",
        "Un code de sortie non nul signale un mutant bloqué ou survivant.",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ids", nargs="*", default=None)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        results = run(args.ids)
    except ValueError as exc:
        parser.error(str(exc))
    if args.report:
        args.report.write_text(render_report(results))
    output = json.dumps(results, indent=2) + "\n"
    if args.output:
        args.output.write_text(output)
    else:
        print(output, end="")
    return int(any(row["status"] != "KILLED" for row in results))


if __name__ == "__main__":
    sys.exit(main())
