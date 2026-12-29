"""Transactions use disposable source folders and never change global Python (#1472)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from threading import Event, Timer

import pytest

from fpdb_3_legacy.tiramisu import env_setup as setup
from fpdb_3_legacy.tiramisu import installs, launch


def source(root: Path, version="0.12.7") -> Path:
    (root / "fpdb_3_legacy").mkdir(parents=True)
    (root / "fpdb_3_legacy/fpdb.pyw").write_text("raise RuntimeError('not executed')")
    (root / "fpdb_3_legacy/__init__.py").write_text("")
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "fpdb-3"\nversion = "1.0"\nrequires-python = ">=3.11.5,<4"\n'
        f'[tool.uv]\nrequired-version = "=={version}"\n'
    )
    (root / "uv.lock").write_text("locked")
    return root


def fake_environment(root):
    env = root / ".venv"
    python = setup._environment_python(env)
    python.parent.mkdir(parents=True)
    python.write_text("fake interpreter")
    (env / "pyvenv.cfg").write_text("version = 3.13.0")
    return env


@pytest.fixture
def plan(tmp_path):
    root = source(tmp_path / "source with spaces")
    uv = tmp_path / "uv"
    uv.write_text("fake")
    return setup.plan_setup(root, sys.executable, uv)


class Runner:
    def __init__(self, plan, failure=""):
        self.plan, self.failure, self.calls = plan, failure, []

    def __call__(self, command, env, root, cancelled):
        self.calls.append(command)
        assert root == self.plan.root
        assert env["UV_PROJECT_ENVIRONMENT"] == str(root / ".venv")
        assert "VIRTUAL_ENV" not in env and "PYTHONPATH" not in env
        if command[0] == str(self.plan.python):
            return 0, "3.13.1"
        if command[1:] == ("--version",):
            return 0, "uv 0.12.7"
        if command[-1] == "--check":
            return (0 if self.failure == "healthy" else 1), ""
        if command == self.plan.command:
            fake_environment(root)
            if self.failure == "cancel":
                raise setup.SetupCancelled("cancelled")
            return (1 if self.failure == "sync" else 0), ""
        if self.failure == "verify":
            return 1, ""
        return 0, str(root / ".venv")


def test_preview_is_read_only_and_requires_consent(plan):
    runner = Runner(plan)
    assert plan.state == "missing"
    assert "--locked" in plan.command and "--no-python-downloads" in plan.command
    with pytest.raises(setup.SetupError, match="confirmation"):
        setup.execute_setup(plan, confirmed=False, run=runner)
    assert not runner.calls
    assert not (plan.root / ".venv").exists()
    assert not setup.needs_recovery(plan.root)


def test_missing_environment_installs_and_verifies_final_location(plan):
    runner = Runner(plan)
    assert setup.execute_setup(plan, confirmed=True, running=lambda _: False, run=runner)
    assert setup._environment_python(plan.root / ".venv").exists()
    assert len(runner.calls) == 4
    assert not setup.needs_recovery(plan.root)
    assert (plan.root / "uv.lock").read_text() == "locked"


@pytest.mark.parametrize("failure", ["sync", "verify", "cancel"])
def test_failed_repair_restores_previous_environment(plan, failure):
    env = fake_environment(plan.root)
    (env / "original").write_text("preserve")
    plan = setup.plan_setup(plan.root, plan.python, plan.uv)
    with pytest.raises(setup.SetupError):
        setup.execute_setup(plan, confirmed=True, running=lambda _: False, run=Runner(plan, failure))
    assert (env / "original").read_text() == "preserve"
    assert not setup.needs_recovery(plan.root)
    assert not list(plan.root.glob(".tiramisu-venv-*"))


def test_healthy_environment_is_not_rewritten(plan):
    env = fake_environment(plan.root)
    (env / "original").write_text("preserve")
    plan = setup.plan_setup(plan.root, plan.python, plan.uv)
    runner = Runner(plan, "healthy")
    assert not setup.execute_setup(plan, confirmed=True, running=lambda _: False, run=runner)
    assert (env / "original").exists()
    assert plan.command not in runner.calls


def test_broken_interpreter_can_be_repaired(plan):
    env = fake_environment(plan.root)
    (env / "original").write_text("broken")
    plan = setup.plan_setup(plan.root, plan.python, plan.uv)
    runner = Runner(plan)

    def broken(command, environment, root, cancelled):
        if command[0] == str(setup._environment_python(env)) and command[1:] == (
            "-I", "-c", "import sys; print(sys.prefix)"
        ):
            raise OSError("broken interpreter")
        return runner(command, environment, root, cancelled)

    assert setup.execute_setup(plan, confirmed=True, running=lambda _: False, run=broken)
    assert not (env / "original").exists()


def test_command_cancellation_stops_process(tmp_path):
    cancel = Event()
    timer = Timer(0.2, cancel.set)
    timer.start()
    try:
        with pytest.raises(setup.SetupCancelled):
            setup.run_command((sys.executable, "-I", "-c", "import time; time.sleep(30)"),
                              setup._environment(tmp_path, tmp_path), tmp_path, cancel.is_set)
    finally:
        timer.cancel()


def test_running_source_is_detected(tmp_path):
    root = source(tmp_path / "source with spaces")
    with subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"], cwd=root) as process:  # nosec B603  # nosemgrep
        try:
            assert setup.target_running(root)
        finally:
            process.terminate()
            process.wait(timeout=5)


def test_relink_running_target_and_missing_tools_are_refused(plan, tmp_path):
    runner = Runner(plan)
    with pytest.raises(setup.SetupError, match="running"):
        setup.execute_setup(plan, confirmed=True, running=lambda _: True, run=runner)
    with pytest.raises(setup.SetupError, match="uv was not found"):
        setup.plan_setup(plan.root, plan.python, tmp_path / "missing")
    (plan.root / "uv.lock").write_text("changed")
    with pytest.raises(setup.SetupError, match="changed"):
        setup.execute_setup(plan, confirmed=True, running=lambda _: False, run=runner)
    assert runner.calls == []


def test_interrupted_repair_requires_consent_and_restores_backup(plan, monkeypatch):
    backup = plan.root / (setup._BACKUP + "a" * 32)
    backup.mkdir()
    (backup / "original").write_text("preserve")
    fake_environment(plan.root)
    (plan.root / setup._JOURNAL).write_text(json.dumps({
        "backup": backup.name, "had_environment": True, "phase": "syncing",
    }))
    (plan.root / setup._LOCK).write_text("123456789")
    monkeypatch.setattr(setup.psutil, "pid_exists", lambda _: False)
    with pytest.raises(setup.SetupError, match="confirmation"):
        setup.recover_setup(plan.root, confirmed=False)
    setup.recover_setup(plan.root, confirmed=True, running=lambda _: False)
    assert (plan.root / ".venv/original").read_text() == "preserve"
    assert not setup.needs_recovery(plan.root)


def test_recovery_rejects_live_lock_and_invalid_backup(plan, monkeypatch):
    (plan.root / setup._LOCK).write_text(str(os.getpid()))
    with pytest.raises(setup.SetupError, match="running"):
        setup.recover_setup(plan.root, confirmed=True, running=lambda _: False)
    monkeypatch.setattr(setup.psutil, "pid_exists", lambda _: False)
    (plan.root / setup._JOURNAL).write_text(json.dumps({
        "backup": "../outside", "had_environment": True, "phase": "syncing",
    }))
    with pytest.raises(setup.SetupError, match="Invalid"):
        setup.recover_setup(plan.root, confirmed=True, running=lambda _: False)
    assert (plan.root / setup._JOURNAL).exists()


def test_recovery_preserves_environment_while_setup_child_is_alive(plan):
    backup = plan.root / (setup._BACKUP + "b" * 32)
    backup.mkdir()
    (backup / "original").write_text("preserve")
    fake_environment(plan.root)
    (plan.root / setup._JOURNAL).write_text(json.dumps({
        "backup": backup.name, "had_environment": True, "phase": "syncing",
    }))
    (plan.root / setup._LOCK).write_text(json.dumps({"owner": 123456789, "child": os.getpid()}))
    with pytest.raises(setup.SetupError, match="running"):
        setup.recover_setup(plan.root, confirmed=True, running=lambda _: False)
    assert backup.exists()
    assert (plan.root / ".venv").exists()
    assert (plan.root / setup._LOCK).exists()


def test_real_uv_locked_sync_in_path_with_spaces(tmp_path):
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv is not installed")
    version = subprocess.check_output([uv, "--version"], text=True).split()[1]  # nosec B603  # nosemgrep
    root = source(tmp_path / "real source with spaces", version)
    (root / "fpdb_3_legacy/fpdb.pyw").write_text(
        "from pathlib import Path\nimport sys\nPath(sys.argv[1]).write_text(sys.prefix)\n"
    )
    (root / "PySide6.py").write_text("# synthetic dependency for the isolated check\n")
    (root / "uv.lock").unlink()
    env = setup._environment(root, tmp_path)
    subprocess.run([uv, "lock", "--offline", "--no-config", "--no-managed-python", "--python", sys.executable],  # nosec B603  # nosemgrep
                   cwd=root, env=env, check=True, capture_output=True)
    lock = (root / "uv.lock").read_bytes()
    plan = setup.plan_setup(root, sys.executable, uv)
    assert setup.execute_setup(plan, confirmed=True, running=lambda _: False)
    assert (root / "uv.lock").read_bytes() == lock
    assert not setup.needs_recovery(root)
    plan = setup.plan_setup(root, sys.executable, uv)
    assert not setup.execute_setup(plan, confirmed=True, running=lambda _: False)
    installation = installs.inspect(root)
    assert installation is not None
    command, cwd = launch.command_for(installation)
    marker = tmp_path / "launch-ok"
    subprocess.run([*command, str(marker)], cwd=cwd, check=True)  # nosec B603  # nosemgrep
    assert Path(marker.read_text()).resolve() == (root / ".venv").resolve()
    metadata = root / "pyproject.toml"
    metadata.write_text(metadata.read_text().replace('version = "1.0"', 'version = "2.0"'))
    stale = setup.plan_setup(root, sys.executable, uv)
    with pytest.raises(setup.SetupError):
        setup.execute_setup(stale, confirmed=True, running=lambda _: False)
    assert setup._environment_python(root / ".venv").is_file()
    assert (root / "uv.lock").read_bytes() == lock
    assert not setup.needs_recovery(root)
