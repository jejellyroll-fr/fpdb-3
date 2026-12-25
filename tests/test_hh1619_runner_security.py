"""Security and restoration contracts for the isolated mutation runner."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tools import certify_hh1619_mutations as runner


@pytest.fixture
def linked_tree(tmp_path):
    git = shutil.which("git", path=os.defpath)
    if git is None:
        pytest.skip("Git is unavailable")
    source = tmp_path / "source"
    source.mkdir()
    (source / "tools").mkdir()
    for name in ("certify_hh1619_mutations.py", "hh1619_mutation_oracle.py"):
        (source / "tools" / name).write_text("# fixture\n")
    (source / ".gitignore").write_text("*.ignored\n")

    # Fixture setup writes only to a newly created temporary repository.
    def setup_git(*args):
        subprocess.run(
            [git, "-C", str(source), *args],
            env=runner.execution_env(tmp_path),
            capture_output=True,
            check=True,
        )

    setup_git("init", "-q")
    setup_git("add", ".")
    setup_git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    target = tmp_path / "hh1619-mutation-fixture"
    setup_git("worktree", "add", "--detach", str(target), "HEAD")
    return source, target, git


def test_accepts_only_clean_detached_registered_worktrees(linked_tree):
    source, target, git = linked_tree
    assert runner.validate_worktree(target, git, source)
    with pytest.raises(ValueError, match="separate"):
        runner.validate_worktree(source, git, source)
    untracked = target / "unexpected.py"
    untracked.write_text("pass\n")
    with pytest.raises(ValueError, match="tracked, untracked, or ignored"):
        runner.validate_worktree(target, git, source)
    untracked.unlink()
    ignored = target / "unexpected.ignored"
    ignored.write_text("pass\n")
    with pytest.raises(ValueError, match="tracked, untracked, or ignored"):
        runner.validate_worktree(target, git, source)
    ignored.unlink()
    subprocess.run(
        [git, "-C", str(target), "switch", "-c", "attached"],
        env=runner.execution_env(target.parent),
        capture_output=True,
        check=True,
    )
    with pytest.raises(ValueError, match="detached"):
        runner.validate_worktree(target, git, source)


def test_refuses_uncommitted_certification_code(linked_tree):
    source, target, git = linked_tree
    (source / "tools" / "hh1619_mutation_oracle.py").write_text("# changed\n")
    with pytest.raises(ValueError, match="recorded HEAD"):
        runner.validate_worktree(target, git, source)


def test_environment_drops_secrets_and_uses_private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "secret")
    monkeypatch.setenv("PYTHONPATH", "/untrusted")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--unexpected")
    env = runner.execution_env(tmp_path)
    assert "DATABASE_URL" not in env
    assert "PYTHONPATH" not in env
    assert "PYTEST_ADDOPTS" not in env
    assert env["HOME"] == str(tmp_path)
    assert env["TMPDIR"] == str(tmp_path)
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"


def test_rejects_unlisted_selectors_and_paths(tmp_path):
    with pytest.raises(ValueError, match="selector"):
        runner.run_test(tmp_path, "tests/test_unlisted.py", "assert True", True)
    with pytest.raises(ValueError, match="allowlisted"):
        runner.mutation_path(tmp_path, "../outside.py")


def test_mutation_path_rejects_symlink_outside_tree(tmp_path):
    base = tmp_path / "tree" / "fpdb_3_legacy"
    base.mkdir(parents=True)
    outside = tmp_path / "outside.py"
    outside.write_text("pass\n")
    try:
        (base / "stud_cfi.py").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are unavailable")
    with pytest.raises(ValueError, match="inside"):
        runner.mutation_path(base.parent, "stud_cfi.py")


def test_timeout_stops_process_and_is_never_a_kill(tmp_path, monkeypatch):
    calls = []

    class TimedOutProcess:
        pid = 12345

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def wait(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired("pytest", timeout)
            return -9

        def kill(self):
            calls.append("kill")

    def launch(argv, **kwargs):
        assert argv[0] == runner.trusted_executable(runner.sys.executable)
        assert kwargs["env"]["HOME"] != str(Path.home())
        assert "DATABASE_URL" not in kwargs["env"]
        calls.append("launch")
        return TimedOutProcess()

    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    if os.name == "posix":
        monkeypatch.setattr(runner.os, "killpg", lambda pid, sig: calls.append((pid, sig)))
    result = runner.run_test(tmp_path, runner.MUTATIONS[0].test, "assert True", baseline=False)
    assert result["status"] == "UNKNOWN"
    assert result["phase"] == "process"
    assert calls[0] == "launch"
    assert len(calls) == 2


def test_restores_source_after_unexpected_test_failure(tmp_path, monkeypatch):
    mutation = runner.MUTATIONS[0]
    source = tmp_path / "fpdb_3_legacy" / mutation.path
    source.parent.mkdir()
    original = ("prefix\n" + mutation.before + "\nsuffix").encode()
    source.write_bytes(original)

    def test(_root, _selector, _expected, baseline, **_kwargs):
        if baseline:
            return {"status": "PASS", "cause": "passed", "items": [mutation.test]}
        assert source.read_bytes() != original
        raise OSError("test launch failed")

    monkeypatch.setattr(runner, "run_test", test)
    monkeypatch.setattr(runner, "git_command", lambda _root, _git, *args: b"" if args[0] == "status" else b"head")
    with pytest.raises(OSError):
        runner.run_mutation(tmp_path, mutation, "unused", "head")
    assert source.read_bytes() == original


def test_restores_and_verifies_hash_before_recording_kill(tmp_path, monkeypatch):
    mutation = runner.MUTATIONS[0]
    source = tmp_path / "fpdb_3_legacy" / mutation.path
    source.parent.mkdir()
    original = mutation.before.encode()
    source.write_bytes(original)
    monkeypatch.setattr(
        runner,
        "run_test",
        lambda *args, baseline, **kwargs: {
            "status": "PASS" if baseline else "KILLED",
            "cause": "business",
            "phase": "call",
            "items": [mutation.test],
        },
    )
    monkeypatch.setattr(runner, "git_command", lambda _root, _git, *args: b"" if args[0] == "status" else b"head")
    result = runner.run_mutation(tmp_path, mutation, "unused", "head")
    assert result["status"] == "KILLED"
    assert result["before_sha256"] == result["restored_sha256"]
    assert result["before_sha256"] != result["mutated_sha256"]
    assert source.read_bytes() == original


def test_nonunique_anchor_is_invalid_without_changing_source(tmp_path, monkeypatch):
    mutation = runner.MUTATIONS[0]
    source = tmp_path / "fpdb_3_legacy" / mutation.path
    source.parent.mkdir()
    original = (mutation.before * 2).encode()
    source.write_bytes(original)
    monkeypatch.setattr(runner, "run_test", lambda *args, **kwargs: pytest.fail("must not run"))
    result = runner.run_mutation(tmp_path, mutation, "unused", "head")
    assert result["status"] == "INVALID"
    assert source.read_bytes() == original


def test_git_operations_are_read_only_and_executable_is_fixed(linked_tree, tmp_path):
    source, _target, git = linked_tree
    with pytest.raises(ValueError, match="allowlisted"):
        runner.git_command(source, git, "reset", "--hard")
    with pytest.raises(ValueError, match="allowlisted"):
        runner.git_command(source, str(tmp_path / "other-git"), "rev-parse", "HEAD")


def test_preserves_concurrent_edit_during_baseline(tmp_path, monkeypatch):
    mutation = runner.MUTATIONS[0]
    source = tmp_path / "fpdb_3_legacy" / mutation.path
    source.parent.mkdir()
    source.write_text(mutation.before)
    sentinel = b"concurrent edit"

    def baseline(*_args, **_kwargs):
        source.write_bytes(sentinel)
        return {"status": "PASS", "items": [mutation.test]}

    monkeypatch.setattr(runner, "run_test", baseline)
    result = runner.run_mutation(tmp_path, mutation, "unused", "head")
    assert result["status"] == "INVALID"
    assert source.read_bytes() == sentinel
