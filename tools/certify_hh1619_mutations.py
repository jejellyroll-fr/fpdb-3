"""Run bounded semantic mutations in a disposable, clean Git worktree.

Usage: python tools/certify_hh1619_mutations.py --worktree /path/to/disposable
The worktree must contain the integrated controls. Its source is restored after
each test, including on failure. No database outside pytest's fixtures is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from tools.hh1619_mutation_oracle import classify_report
else:
    from hh1619_mutation_oracle import classify_report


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


# Exact statements at which each historical business assertion must fail.
# The oracle rejects failures from any other statement or test.
EXPECTED_FAILURES = {
    "M01": 'assert [(d.player, d.completed) for d in first] == [("A", False), ("B", True)]',
    "M02": 'assert short[-1].kind == "short_increase"',
    "M03": "assert decisions[0].opportunity is None",
    "M04": "assert (folded.highest_remaining, folded.higher, folded.tied, folded.dead_doors) == (",
    "M05": "assert original.exposed_upcards == changed.exposed_upcards",
    "M06": "assert analytics_definitions.run_definition(fresh_db, definition).rows == []",
    "M08": "assert result.outcomes == outcomes",
    "M09": "assert result.quarters == quarters",
    "M10": (
        "assert result.status == status",
        "assert (amounts.gross, amounts.returned, amounts.paid, amounts.residual) == (80000, 20000, 59775, 0)",
    ),
    "M11": 'assert reconcile_ledger(contributions, [], awards, charges=0, pots=pots).reason == "seat_award_mismatch"',
    "M12": "assert context.cards_drawn is None",
    "M13": "assert [r.origin for r in (manual, automatic, unknown)] == [",
    "M14": 'assert (result.eligible, result.numerator, result.reason) == (False, False, "unsupported_missing_initial_check")',
    "M15": 'assert no_check.reason == "unsupported_missing_initial_check"',
    "M16": 'assert compare_pair(3, 4, "27_td") is PairOutcome.HERO_FEWER',
    "M17": "assert summarize_decisions(decisions) == {",
    "M19": 'assert profile.rules_for_street(1).heads_up_timing == "round_start"',
    "M20": 'with pytest.raises(ValueError, match="one variant"):',
    "M21": "assert result.origin == ChoiceOrigin.UNKNOWN",
    "M22": 'with pytest.raises(ValueError, match="same alias"):',
}

SOURCE_ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_SECONDS = 180


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def execution_env(home: Path) -> dict[str, str]:
    """Pass only the environment required by the isolated test process."""
    executable_dir = str(Path(sys.executable).absolute().parent)
    return {
        "PATH": os.pathsep.join((executable_dir, os.defpath)),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "TMPDIR": str(home),
        "TEMP": str(home),
        "TMP": str(home),
        "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_CONFIG_HOME": str(home / "config"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONHASHSEED": "0",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "QT_QPA_PLATFORM": "offscreen",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }


def trusted_executable(path: str | None) -> str:
    if not path:
        raise ValueError("required executable not found")
    # Keep the Python virtual environment's symlink rather than resolving it.
    executable = Path(path).absolute()
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("required executable is not executable")
    return str(executable)


GIT_READ_COMMANDS = frozenset(
    {
        ("worktree", "list", "--porcelain", "-z"),
        ("rev-parse", "--show-toplevel"),
        ("rev-parse", "--path-format=absolute", "--git-common-dir"),
        ("rev-parse", "--abbrev-ref", "HEAD"),
        ("rev-parse", "HEAD"),
        ("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching"),
        ("show", "HEAD:tools/certify_hh1619_mutations.py"),
        ("show", "HEAD:tools/hh1619_mutation_oracle.py"),
    }
)


def git_command(root: Path, git: str, *args: str) -> bytes:
    """Run only the read-only Git operations needed by certification."""
    expected_git = trusted_executable(shutil.which("git", path=os.defpath))
    if Path(git).resolve() != Path(expected_git).resolve() or args not in GIT_READ_COMMANDS:
        raise ValueError("Git executable or operation is not allowlisted")
    with tempfile.TemporaryDirectory(prefix="hh1619-git-") as home:
        result = subprocess.run(
            [git, "-c", "core.fsmonitor=false", "-C", str(root), *args],
            env=execution_env(Path(home)),
            capture_output=True,
            timeout=30,
            check=True,
        )
    return result.stdout


def registered_worktrees(source: Path, git: str) -> set[Path]:
    listing = git_command(source, git, "worktree", "list", "--porcelain", "-z")
    return {Path(os.fsdecode(field[9:])).resolve() for field in listing.split(b"\0") if field.startswith(b"worktree ")}


def validate_certification_source(source: Path, git: str) -> None:
    for relative in ("tools/certify_hh1619_mutations.py", "tools/hh1619_mutation_oracle.py"):
        committed = git_command(source, git, "show", f"HEAD:{relative}")
        if (source / relative).read_bytes() != committed:
            raise ValueError("certification code must match the recorded HEAD")


def validate_worktree(root: Path, git: str, source: Path = SOURCE_ROOT) -> str:
    """Accept only a clean detached linked worktree of the same repository."""
    root, source = root.resolve(strict=True), source.resolve(strict=True)
    if root == source or root in source.parents or source in root.parents:
        raise ValueError("worktree must be separate from the source checkout")
    if "pt4" in str(root).lower():
        raise ValueError("PT4 worktrees are protected")
    if not root.name.startswith("hh1619-mutation-"):
        raise ValueError("target must be explicitly named hh1619-mutation-*")
    if not (root / ".git").is_file():
        raise ValueError("target must be a linked worktree")
    top = Path(git_command(root, git, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    common = git_command(root, git, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    source_common = git_command(source, git, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    if top != root or common != source_common:
        raise ValueError("target must belong to the source repository")
    registered = registered_worktrees(source, git)
    if root not in registered:
        raise ValueError("target is not a registered worktree")
    if git_command(root, git, "rev-parse", "--abbrev-ref", "HEAD").strip() != b"HEAD":
        raise ValueError("target must be a detached disposable worktree")
    if git_command(root, git, "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching"):
        raise ValueError("target contains tracked, untracked, or ignored changes")
    head = git_command(root, git, "rev-parse", "HEAD").decode().strip()
    source_head = git_command(source, git, "rev-parse", "HEAD").decode().strip()
    if head != source_head:
        raise ValueError("target HEAD must match the certification source HEAD")
    validate_certification_source(source, git)
    return head


def mutation_path(root: Path, relative: str) -> Path:
    allowed = {mutation.path for mutation in MUTATIONS}
    if relative not in allowed:
        raise ValueError("mutation path is not allowlisted")
    base = (root / "fpdb_3_legacy").resolve(strict=True)
    path = root / "fpdb_3_legacy" / relative
    if (
        base.parent != root.resolve()
        or path.is_symlink()
        or path.resolve(strict=True).parent != (base / relative).parent
    ):
        raise ValueError("mutation path must remain inside the worktree")
    return path


def stop_process(process: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:
        pass
    process.wait()


def run_test(
    root: Path,
    test: str,
    expected_failure: str | tuple[str, ...],
    baseline: bool,
    expected_items: list[str] | None = None,
) -> dict:
    """Run one allowlisted test with a fresh report and a secret-free environment."""
    allowed = {mutation.test for mutation in MUTATIONS}
    if test not in allowed:
        raise ValueError("test selector is not allowlisted")
    python = trusted_executable(sys.executable)
    with tempfile.TemporaryDirectory(prefix="hh1619-test-") as tmp:
        home = Path(tmp)
        report = home / "report.json"
        nonce = uuid.uuid4().hex
        env = execution_env(home)
        env.update(HH1619_REPORT_PATH=str(report), HH1619_RUN_NONCE=nonce)
        argv = [
            python,
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "-p",
            "tools.hh1619_mutation_oracle",
            "-p",
            "no:cacheprovider",
            test,
        ]
        # A separate process group allows a timeout to stop test descendants too.
        try:
            with subprocess.Popen(
                argv,
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=os.name == "posix",
            ) as process:
                try:
                    exit_code = process.wait(timeout=TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    stop_process(process)
                    return {"status": "UNKNOWN", "cause": "pytest timed out", "phase": "process"}
                except BaseException:
                    stop_process(process)
                    raise
        except OSError as exc:
            return {"status": "INVALID", "cause": f"pytest process failed: {type(exc).__name__}", "phase": "process"}
        return classify_report(
            report, nonce, test, expected_failure, exit_code, baseline=baseline, expected_items=expected_items
        )


def replace_bytes(path: Path, data: bytes) -> None:
    """Replace atomically so interruption cannot leave a truncated source file."""
    mode = stat.S_IMODE(path.stat().st_mode)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_bytes(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def run_mutation(root: Path, mutation: Mutation, git: str, head: str) -> dict:
    path = mutation_path(root, mutation.path)
    original = path.read_bytes()
    before, after = mutation.before.encode(), mutation.after.encode()
    result = {
        "code": mutation.code,
        "description": mutation.description,
        "test": mutation.test,
        "revision": head,
        "path": str(path.relative_to(root)),
        "before_sha256": digest(original),
        "replacement_before": mutation.before,
        "replacement_after": mutation.after,
        "expected_failure": EXPECTED_FAILURES[mutation.code],
    }
    started = time.monotonic()
    if original.count(before) != 1 or before == after:
        return dict(result, status="INVALID", cause="mutation anchor missing, repeated, or unchanged")
    changed = original.replace(before, after)
    result["mutated_sha256"] = digest(changed)
    baseline = run_test(root, mutation.test, EXPECTED_FAILURES[mutation.code], baseline=True)
    result["baseline"] = baseline
    if baseline["status"] != "PASS":
        return dict(
            result, status="UNKNOWN", cause="baseline did not pass", duration_seconds=time.monotonic() - started
        )
    # A baseline test must never overwrite edits made while it was running.
    if (
        path.read_bytes() != original
        or git_command(root, git, "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching")
        or git_command(root, git, "rev-parse", "HEAD").decode().strip() != head
    ):
        return dict(result, status="INVALID", cause="worktree changed during baseline")
    try:
        replace_bytes(path, changed)
        if path.read_bytes() != changed:
            raise OSError("mutation write verification failed")
        result["mutant"] = run_test(
            root, mutation.test, EXPECTED_FAILURES[mutation.code], baseline=False, expected_items=baseline["items"]
        )
    finally:
        # Never overwrite an unexpected concurrent change in the disposable tree.
        current = path.read_bytes()
        if current == changed:
            replace_bytes(path, original)
        elif current != original:
            raise RuntimeError("mutation file changed unexpectedly; manual recovery required")
        if digest(path.read_bytes()) != result["before_sha256"]:
            raise RuntimeError("restoration verification failed")
    result["restored_sha256"] = digest(path.read_bytes())
    clean = not git_command(root, git, "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching")
    current_head = git_command(root, git, "rev-parse", "HEAD").decode().strip()
    if not clean or current_head != head:
        return dict(result, status="INVALID", cause="worktree integrity or HEAD changed")
    result.update(status=result["mutant"]["status"], cause=result["mutant"]["cause"])
    result["duration_seconds"] = time.monotonic() - started
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worktree", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.worktree.resolve(strict=True)
    output = args.output.resolve()
    if (
        output.exists()
        or output == SOURCE_ROOT
        or SOURCE_ROOT in output.parents
        or output == root
        or root in output.parents
    ):
        parser.error("output must be a new file outside both worktrees")
    try:
        git = trusted_executable(shutil.which("git", path=os.defpath))
        head = validate_worktree(root, git)
        if "pt4" in str(output).lower() or any(
            tree == output or tree in output.parents for tree in registered_worktrees(SOURCE_ROOT, git)
        ):
            parser.error("output must be outside all registered worktrees and protected paths")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))

    # Termination requests run the same restoration path as an interrupt.
    def terminate(_signum, _frame):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        results = []
        for mutation in MUTATIONS:
            try:
                result = run_mutation(root, mutation, git, head)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                result = {
                    "code": mutation.code,
                    "revision": head,
                    "status": "INVALID",
                    "cause": f"runner error: {type(exc).__name__}",
                }
            results.append(result)
            if result["status"] == "INVALID":
                break
        results.extend(
            {"code": code, "revision": head, "status": "NOT_APPLICABLE", "cause": reason}
            for code, reason in UNIMPLEMENTED.items()
        )
        results.sort(key=lambda result: result["code"])
        with output.open("x", encoding="utf-8") as handle:
            json.dump({"revision": head, "results": results}, handle, indent=2)
            handle.write("\n")
        print("\n".join(f"{r['code']} {r['status']}" for r in results))
        return int(any(r["status"] not in {"KILLED", "NOT_APPLICABLE"} for r in results))
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    raise SystemExit(main())
