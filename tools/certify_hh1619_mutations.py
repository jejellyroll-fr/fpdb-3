"""Run bounded semantic mutations in a disposable, clean Git worktree.

Usage: python tools/certify_hh1619_mutations.py --worktree /path/to/disposable
The worktree must contain the integrated controls. Its source is restored after
each test, including on failure. No database outside pytest's fixtures is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing
import os
import signal
import stat
import sys
import sysconfig
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from dulwich import porcelain
from dulwich.attrs import GitAttributes, Pattern, parse_git_attributes
from dulwich.objects import Blob
from dulwich.repo import Repo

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
        "M07",
        "prior all-in player assigned a later voluntary decision",
        "player_situations.py",
        "if player in all_in and word in DECISION_ACTIONS:",
        "if False:",
        "tests/test_stud_all_in_eligibility.py::test_m07_ante_all_in_never_emits_a_seventh_street_call",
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
        "M18",
        "bet misclassified as raise pressure for a PAT transition",
        "draw_transitions.py",
        "if pressure is not None and pressure.kind in RAISE_PRESSURES:",
        'if pressure is not None and pressure.kind in RAISE_PRESSURES | {"bet"}:',
        "tests/test_hh1619_draw_transitions.py::test_m18_only_real_raise_exposes_pat_to_raise",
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

UNIMPLEMENTED = {}


# Exact statements at which each historical business assertion must fail.
# The oracle rejects failures from any other statement or test.
EXPECTED_FAILURES = {
    "M01": 'assert [(d.player, d.completed) for d in first] == [("A", False), ("B", True)]',
    "M02": 'assert short[-1].kind == "short_increase"',
    "M03": "assert decisions[0].opportunity is None",
    "M04": "assert (folded.highest_remaining, folded.higher, folded.tied, folded.dead_doors) == (",
    "M05": "assert original.exposed_upcards == changed.exposed_upcards",
    "M06": "assert analytics_definitions.run_definition(fresh_db, definition).rows == []",
    "M07": 'assert [(s.player, s.response) for s in enumerate_situations(_hand(), PLAYERS, rows)] == [("B", "bet")]',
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
    "M18": 'assert (pat.outcome, pat.next_count, pat.pressure_exposures) == ("break", 4, ())',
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


def repository_head(root: Path) -> str:
    with Repo(root) as repo:
        return repo.head().decode("ascii")


def registered_worktrees(source: Path) -> set[Path]:
    with Repo(source) as repo:
        common = Path(repo.commondir()).resolve()
    return {Path(info.path).resolve() for info in porcelain.worktree_list(common)}


def _windows_checkout() -> bool:
    return os.name == "nt"


def _checkout_matches_blob(actual: bytes, expected: bytes) -> bool:
    """Accept only exact bytes or a Windows uniform text newline conversion.

    Hashes and mutation restoration still use the original checkout bytes.
    Reject binary and mixed-ending blobs. Text may use a legacy encoding.
    """
    if actual == expected:
        return True
    if not _windows_checkout() or b"\x00" in expected or b"\r" in expected or b"\n" not in expected:
        return False
    # Git's text heuristic treats high bytes as printable and limits other
    # control bytes. This also covers legacy encodings without decoding them.
    controls = sum(byte < 32 and byte not in b"\b\t\n\f\x1b" or byte == 127 for byte in expected)
    printable = len(expected) - controls - expected.count(b"\n")
    if controls > (printable >> 7):
        return False
    return actual == expected.replace(b"\n", b"\r\n")


def _blob_matches(
    path: Path, entry, repo: Repo, attributes: GitAttributes, name: bytes, allow_conversion: bool
) -> bool:
    """Compare actual bytes to the stored Git blob, even with unchanged timestamps."""
    before = path.lstat()
    stored = repo[entry.sha]
    if not isinstance(stored, Blob):
        return False
    expected = stored.data
    kind = stat.S_IFMT(entry.mode)
    matches = False
    if kind == stat.S_IFLNK and stat.S_ISLNK(before.st_mode):
        matches = os.readlink(os.fsencode(path)) == expected
    elif kind == stat.S_IFREG and stat.S_ISREG(before.st_mode):
        executable_matches = os.name != "posix" or bool(before.st_mode & stat.S_IXUSR) == bool(
            entry.mode & stat.S_IXUSR
        )
        possible_sizes = {len(expected)}
        if _windows_checkout():
            possible_sizes.add(len(expected) + expected.count(b"\n"))
        if executable_matches and before.st_size in possible_sizes:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(path, flags), "rb") as handle:
                opened = os.fstat(handle.fileno())
                if (opened.st_dev, opened.st_ino) == (before.st_dev, before.st_ino):
                    actual = handle.read()
                    if actual == expected:
                        matches = True
                    elif _windows_checkout() and allow_conversion:
                        attrs = attributes.match_path(name)
                        no_conversion = (
                            attrs.get(b"text") is False or attrs.get(b"binary") is True or attrs.get(b"eol") == b"lf"
                        )
                        matches = not no_conversion and _checkout_matches_blob(actual, expected)
    after = path.lstat()
    unchanged = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    )
    return matches and unchanged


def repository_clean(root: Path) -> bool:
    """Verify tracked checkout bytes and reject every untracked or ignored file."""
    root = root.resolve()
    with Repo(root) as repo:
        index = repo.open_index()
        if any(porcelain.get_tree_changes(repo, index).values()):
            return False
        entries = dict(index.items())
    actual = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        relative = Path(directory).relative_to(root)
        if relative == Path("."):
            dirs[:] = [name for name in dirs if name != ".git"]
            files = [name for name in files if name != ".git"]
        for name in list(dirs):
            if (Path(directory) / name).is_symlink():
                dirs.remove(name)
                files.append(name)
        for name in files:
            path = Path(directory) / name
            key = os.fsencode((relative / name).as_posix())
            if key not in entries:
                return False
            actual[key] = path
    if actual.keys() != entries.keys():
        return False
    with Repo(root) as repo:
        attributes = GitAttributes()
        if b".gitattributes" in entries:
            data = repo[entries[b".gitattributes"].sha].data
            attributes = GitAttributes(
                [(Pattern(pattern), attrs) for pattern, attrs in parse_git_attributes(BytesIO(data))]
            )
        # Nested attribute files can override the root rules. Fail closed for
        # newline conversion below them until their precedence is supported.
        nested = [name.removesuffix(b".gitattributes") for name in entries if name.endswith(b"/.gitattributes")]
        return all(
            _blob_matches(actual[name], entry, repo, attributes, name, not any(name.startswith(p) for p in nested))
            for name, entry in entries.items()
        )


def validate_certification_source(source: Path) -> None:
    with Repo(source) as repo:
        commit = repo[repo.head()]
        tree = repo[commit.tree]
        for relative in ("tools/certify_hh1619_mutations.py", "tools/hh1619_mutation_oracle.py"):
            _, blob_id = tree.lookup_path(repo.object_store.__getitem__, relative.encode())
            if not _checkout_matches_blob((source / relative).read_bytes(), repo[blob_id].data):
                raise ValueError("certification code must match the recorded HEAD")


def validate_worktree(root: Path, source: Path = SOURCE_ROOT) -> str:
    """Accept only a clean detached linked worktree of the same repository."""
    root, source = root.resolve(strict=True), source.resolve(strict=True)
    if root == source or root in source.parents or source in root.parents:
        raise ValueError("worktree must be separate from the source checkout")
    if "pt4" in str(root).lower() or not root.name.startswith("hh1619-mutation-"):
        raise ValueError("target must be an explicitly named non-PT4 disposable worktree")
    if not (root / ".git").is_file() or root not in registered_worktrees(source):
        raise ValueError("target must be a registered linked worktree")
    with Repo(root) as target, Repo(source) as origin:
        if (
            Path(target.path).resolve() != root
            or Path(target.commondir()).resolve() != Path(origin.commondir()).resolve()
        ):
            raise ValueError("target must belong to the source repository")
        if target.refs.read_ref(b"HEAD") != target.head():
            raise ValueError("target must be a detached disposable worktree")
        head, source_head = target.head().decode("ascii"), origin.head().decode("ascii")
    if not repository_clean(root):
        raise ValueError("target contains tracked, untracked, or ignored changes")
    if head != source_head:
        raise ValueError("target HEAD must match the certification source HEAD")
    validate_certification_source(source)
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


@contextmanager
def isolated_spawn_environment(environment: dict[str, str]):
    """Spawn from the single-threaded CLI with no inherited secrets."""
    if threading.current_thread() is not threading.main_thread() or threading.active_count() != 1:
        raise RuntimeError("certification subprocesses require a single-threaded parent")
    previous = os.environ.copy()
    try:
        os.environ.clear()
        os.environ.update(environment)
        yield
    finally:
        os.environ.clear()
        os.environ.update(previous)


def _pytest_worker(root: str, test: str, report: str, nonce: str, channel) -> None:
    if os.name == "posix":
        os.setsid()
    os.chdir(root)
    source = SOURCE_ROOT.resolve()
    # A repository-local virtual environment is inside the source tree too.
    # Preserve only the active interpreter's installed dependency directories.
    install_paths = sysconfig.get_paths()
    dependencies = {Path(install_paths[key]).resolve() for key in ("purelib", "platlib") if install_paths.get(key)}
    sys.path[:] = [root] + [
        entry
        for entry in sys.path
        if entry
        and ((path := Path(entry).resolve()) in dependencies or (path != source and source not in path.parents))
    ]
    os.environ.update(HH1619_REPORT_PATH=report, HH1619_RUN_NONCE=nonce)
    with open(os.devnull, "w", encoding="utf-8") as sink:
        import contextlib

        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            import pytest

            code = pytest.main(
                ["-q", "-o", "addopts=", "-p", "tools.hh1619_mutation_oracle", "-p", "no:cacheprovider", test]
            )
    # Stay alive until the parent terminates this process group, including any
    # test descendants. The result is sent separately from the pytest report.
    channel.send(int(code))
    channel.recv()


def start_pytest_process(root: Path, test: str, report: Path, nonce: str):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=True)
    process = context.Process(target=_pytest_worker, args=(str(root), test, str(report), nonce, child))
    try:
        with isolated_spawn_environment(execution_env(report.parent)):
            process.start()
    except BaseException:
        parent.close()
        raise
    finally:
        child.close()
    return process, parent


def stop_process(process) -> None:
    # The worker waits for the parent after reporting, so its process ID remains
    # reserved while the group is stopped. On Windows only the worker is stopped.
    if os.name == "posix":
        try:
            if os.getpgid(process.pid) == process.pid:
                os.killpg(process.pid, signal.SIGKILL)
                process.join()
                return
        except ProcessLookupError:
            pass
    if process.is_alive():
        process.kill()
    process.join()


def run_test(
    root: Path,
    test: str,
    expected_failure: str | tuple[str, ...],
    baseline: bool,
    expected_items: list[str] | None = None,
) -> dict:
    """Run one allowlisted test in a fresh Python process with a minimal environment."""
    if test not in {mutation.test for mutation in MUTATIONS}:
        raise ValueError("test selector is not allowlisted")
    with tempfile.TemporaryDirectory(prefix="hh1619-test-") as tmp:
        report = Path(tmp) / "report.json"
        nonce = uuid.uuid4().hex
        try:
            process, channel = start_pytest_process(root, test, report, nonce)
        except (OSError, RuntimeError) as exc:
            return {"status": "INVALID", "cause": f"pytest launch failed: {type(exc).__name__}", "phase": "process"}
        try:
            if not channel.poll(TIMEOUT_SECONDS):
                return {"status": "UNKNOWN", "cause": "pytest timed out", "phase": "process"}
            try:
                exit_code = channel.recv()
            except (EOFError, OSError):
                return {"status": "INVALID", "cause": "pytest worker exited without a result", "phase": "process"}
        finally:
            stop_process(process)
            channel.close()
            process.close()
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


def run_mutation(root: Path, mutation: Mutation, head: str) -> dict:
    path = mutation_path(root, mutation.path)
    original = path.read_bytes()
    before, after = mutation.before.encode(), mutation.after.encode()
    # Match the checkout's uniform CRLF representation without rewriting any
    # other bytes. Restore the exact original bytes after the mutation.
    if _windows_checkout() and b"\r\n" in original and original.count(b"\r\n") == original.count(b"\n"):
        before, after = before.replace(b"\n", b"\r\n"), after.replace(b"\n", b"\r\n")
    result = {
        "code": mutation.code,
        "description": mutation.description,
        "test": mutation.test,
        "revision": head,
        "path": str(path.relative_to(root)),
        "before_sha256": digest(original),
        "replacement_before": before.decode("utf-8"),
        "replacement_after": after.decode("utf-8"),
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
    if path.read_bytes() != original or not repository_clean(root) or repository_head(root) != head:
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
    clean = repository_clean(root)
    current_head = repository_head(root)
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
        head = validate_worktree(root)
        if "pt4" in str(output).lower() or any(
            tree == output or tree in output.parents for tree in registered_worktrees(SOURCE_ROOT)
        ):
            parser.error("output must be outside all registered worktrees and protected paths")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))

    # Termination requests run the same restoration path as an interrupt.
    def terminate(_signum, _frame):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        results = []
        for mutation in MUTATIONS:
            try:
                result = run_mutation(root, mutation, head)
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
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
