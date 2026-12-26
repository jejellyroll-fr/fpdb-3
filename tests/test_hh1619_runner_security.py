"""Security and restoration contracts for the isolated mutation runner."""

import os

import pytest
from dulwich import porcelain
from dulwich.repo import Repo

from tools import certify_hh1619_mutations as runner


@pytest.fixture
def linked_tree(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "tools").mkdir()
    for name in ("certify_hh1619_mutations.py", "hh1619_mutation_oracle.py"):
        (source / "tools" / name).write_bytes(b"# fixture\n# second line\n")
    (source / "tools" / "pinned.py").write_bytes(b"# pinned\n")
    (source / "legacy.txt").write_bytes(b"caf\xe9\nna\xefve\n")
    (source / ".gitattributes").write_bytes(b"tools/pinned.py -text\n")
    (source / ".gitignore").write_bytes(b"*.ignored\n")
    with porcelain.init(source):
        pass
    porcelain.add(source)
    head = porcelain.commit(source, message=b"fixture", author=b"Test <test@example.invalid>", no_verify=True)
    target = tmp_path / "hh1619-mutation-fixture"
    porcelain.worktree_add(source, target, commit=head, detach=True)
    return source, target


def test_accepts_only_clean_detached_registered_worktrees(linked_tree):
    source, target = linked_tree
    assert runner.validate_worktree(target, source)
    with pytest.raises(ValueError, match="separate"):
        runner.validate_worktree(source, source)
    untracked = target / "unexpected.py"
    untracked.write_text("pass\n")
    with pytest.raises(ValueError, match="tracked, untracked, or ignored"):
        runner.validate_worktree(target, source)
    untracked.unlink()
    ignored = target / "unexpected.ignored"
    ignored.write_text("pass\n")
    with pytest.raises(ValueError, match="tracked, untracked, or ignored"):
        runner.validate_worktree(target, source)
    ignored.unlink()
    with Repo(target) as repo:
        repo.refs[b"refs/heads/attached"] = repo.head()
        repo.refs.set_symbolic_ref(b"HEAD", b"refs/heads/attached")
    with pytest.raises(ValueError, match="detached"):
        runner.validate_worktree(target, source)


def test_refuses_uncommitted_certification_code(linked_tree):
    source, target = linked_tree
    (source / "tools" / "hh1619_mutation_oracle.py").write_text("# changed\n")
    with pytest.raises(ValueError, match="recorded HEAD"):
        runner.validate_worktree(target, source)


def test_windows_checkout_accepts_only_uniform_text_conversion(linked_tree, monkeypatch):
    source, target = linked_tree
    monkeypatch.setattr(runner, "_windows_checkout", lambda: True)
    for root in (source, target):
        for path in (root / "tools").glob("*mutation*.py"):
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        legacy = root / "legacy.txt"
        legacy.write_bytes(legacy.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert runner.validate_worktree(target, source)
    path = target / "tools" / "hh1619_mutation_oracle.py"
    converted = path.read_bytes()
    path.write_bytes(converted.replace(b"\r\n", b"\n", 1))
    assert not runner.repository_clean(target)
    path.write_bytes(converted.replace(b"fixture", b"changed"))
    assert not runner.repository_clean(target)
    path.write_bytes(converted)
    pinned = target / "tools" / "pinned.py"
    pinned.write_bytes(b"# pinned\r\n")
    assert not runner.repository_clean(target)
    assert not runner._checkout_matches_blob(b"a\x00\r\n", b"a\x00\n")
    assert runner._checkout_matches_blob(b"\xff\r\n", b"\xff\n")
    assert not runner._checkout_matches_blob(b"a\x01\r\n", b"a\x01\n")
    assert not runner._checkout_matches_blob(b"a\r\nb\r\n", b"a\r\nb\n")
    monkeypatch.setattr(runner, "_windows_checkout", lambda: False)
    assert not runner._checkout_matches_blob(b"a\r\n", b"a\n")


def test_windows_mutation_preserves_exact_checkout_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "_windows_checkout", lambda: True)
    mutation = runner.MUTATIONS[0]
    source = tmp_path / "fpdb_3_legacy" / mutation.path
    source.parent.mkdir()
    original = ("# prefix\n" + mutation.before + "\n# suffix\n").replace("\n", "\r\n").encode()
    source.write_bytes(original)
    monkeypatch.setattr(runner, "repository_clean", lambda _root: True)
    monkeypatch.setattr(runner, "repository_head", lambda _root: "head")

    def test(_root, _selector, _expected, baseline, **_kwargs):
        if baseline:
            assert source.read_bytes() == original
            return {"status": "PASS", "items": [mutation.test]}
        assert mutation.after.replace("\n", "\r\n").encode() in source.read_bytes()
        return {"status": "KILLED", "cause": "business"}

    monkeypatch.setattr(runner, "run_test", test)
    result = runner.run_mutation(tmp_path, mutation, "head")
    assert result["status"] == "KILLED"
    assert result["replacement_before"] == mutation.before.replace("\n", "\r\n")
    assert result["replacement_after"] == mutation.after.replace("\n", "\r\n")
    assert result["before_sha256"] == result["restored_sha256"]
    assert source.read_bytes() == original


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

        def join(self, timeout=None):
            calls.append(("join", timeout))

        def is_alive(self):
            return True

        def close(self):
            calls.append("close")

        def kill(self):
            calls.append("kill")

    class TimedOutChannel:
        def poll(self, _timeout):
            return False

        def close(self):
            calls.append("channel closed")

    def launch(root, test, _report, _nonce):
        assert root == tmp_path
        assert test == runner.MUTATIONS[0].test
        calls.append("launch")
        return TimedOutProcess(), TimedOutChannel()

    monkeypatch.setattr(runner, "start_pytest_process", launch)
    monkeypatch.setattr(runner, "stop_process", lambda process: process.kill())
    result = runner.run_test(tmp_path, runner.MUTATIONS[0].test, "assert True", baseline=False)
    assert result["status"] == "UNKNOWN"
    assert result["phase"] == "process"
    assert calls[0] == "launch"
    assert "kill" in calls and "close" in calls and "channel closed" in calls


def test_spawn_environment_drops_and_restores_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "secret")
    with runner.isolated_spawn_environment(runner.execution_env(tmp_path)):
        assert "DATABASE_URL" not in os.environ
        assert os.environ["HOME"] == str(tmp_path)
    assert os.environ["DATABASE_URL"] == "secret"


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
    monkeypatch.setattr(runner, "repository_clean", lambda _root: True)
    monkeypatch.setattr(runner, "repository_head", lambda _root: "head")
    with pytest.raises(OSError):
        runner.run_mutation(tmp_path, mutation, "head")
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
    monkeypatch.setattr(runner, "repository_clean", lambda _root: True)
    monkeypatch.setattr(runner, "repository_head", lambda _root: "head")
    result = runner.run_mutation(tmp_path, mutation, "head")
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
    result = runner.run_mutation(tmp_path, mutation, "head")
    assert result["status"] == "INVALID"
    assert source.read_bytes() == original


def test_repository_guard_rejects_ignored_nested_files(linked_tree):
    _source, target = linked_tree
    nested = target / "ignored-dir"
    nested.mkdir()
    (nested / "secret.ignored").write_text("not a test input")
    assert not runner.repository_clean(target)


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
    result = runner.run_mutation(tmp_path, mutation, "head")
    assert result["status"] == "INVALID"
    assert source.read_bytes() == sentinel


def test_repository_guard_hashes_even_when_size_and_mtime_match(linked_tree):
    _source, target = linked_tree
    path = target / "tools" / "hh1619_mutation_oracle.py"
    previous = path.stat()
    original = path.read_bytes()
    path.write_bytes(b"X" * len(original))
    os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert not runner.repository_clean(target)


@pytest.mark.skipif(os.name != "posix", reason="process-group cleanup is POSIX-specific")
def test_success_stops_test_descendants(tmp_path):
    import time

    root = tmp_path / "synthetic"
    (root / "tools").mkdir(parents=True)
    (root / "tests").mkdir()
    oracle = runner.SOURCE_ROOT / "tools" / "hh1619_mutation_oracle.py"
    (root / "tools" / oracle.name).write_bytes(oracle.read_bytes())
    node = runner.MUTATIONS[0].test
    filename, _, function = node.partition("::")
    marker = tmp_path / "orphan-marker"
    (root / filename).write_text(
        "import os, time\nfrom pathlib import Path\n"
        f"def {function}():\n"
        "    if os.fork() == 0:\n"
        "        time.sleep(1)\n"
        f"        Path({str(marker)!r}).write_text('orphan')\n"
        "        os._exit(0)\n",
        encoding="utf-8",
    )
    result = runner.run_test(root, node, "assert True", baseline=True)
    assert result["status"] == "PASS", result
    time.sleep(1.2)
    assert not marker.exists()


def test_worker_preserves_active_venv_but_excludes_checkout(tmp_path, monkeypatch):
    import sys
    import sysconfig
    from types import SimpleNamespace

    source = tmp_path / "source"
    dependencies = source / ".venv" / "Lib" / "site-packages"
    external = tmp_path / "external"
    captured = []
    monkeypatch.setattr(runner, "SOURCE_ROOT", source)
    monkeypatch.setattr(sysconfig, "get_paths", lambda: {"purelib": str(dependencies), "platlib": str(dependencies)})
    monkeypatch.setattr(sys, "path", [str(source), str(source / "fpdb_3_legacy"), str(dependencies), str(external), ""])
    monkeypatch.setattr(os, "setsid", lambda: None, raising=False)
    monkeypatch.setattr(os, "chdir", lambda _: None)
    monkeypatch.setattr(pytest, "main", lambda _: captured.extend(sys.path) or 0)
    monkeypatch.setenv("HH1619_REPORT_PATH", "")
    monkeypatch.setenv("HH1619_RUN_NONCE", "")
    channel = SimpleNamespace(send=lambda _: None, recv=lambda: None)
    runner._pytest_worker(str(tmp_path / "worker"), "test", "report", "nonce", channel)
    assert captured == [str(tmp_path / "worker"), str(dependencies), str(external)]
