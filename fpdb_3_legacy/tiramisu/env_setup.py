"""Explicit, scoped uv environment setup for a selected FPDB source (#1472).

Planning is read-only. Running a plan requires a separate trust confirmation.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess  # nosec B404 - explicit argument lists only
import tempfile
import time
import tomllib
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import psutil

from fpdb_3_legacy.tiramisu import installs

_LOCK = ".tiramisu-setup.lock"
_JOURNAL = ".tiramisu-setup.json"
_BACKUP = ".tiramisu-venv-"
_PYTHON_VERSION_CODE = "import sys; print('.'.join(map(str, sys.version_info[:3])))"
_EXISTING_CODE = "import sys; print(sys.prefix)"
_VERIFY_CODE = "import sys; sys.path.insert(0, sys.argv[1]); import PySide6, fpdb_3_legacy; print(sys.prefix)"


def needs_recovery(root: Path) -> bool:
    return any((root / name).exists() or (root / name).is_symlink() for name in (_LOCK, _JOURNAL))


class SetupError(ValueError):
    """Setup could not safely continue."""


class SetupCancelled(SetupError):
    """The operation was cancelled and its changes were rolled back."""


@dataclass(frozen=True)
class SetupPlan:
    root: Path
    python: Path
    uv: Path
    fingerprint: str
    uv_version: str
    state: str
    command: tuple[str, ...]


def preview_commands(plan: SetupPlan) -> tuple[tuple[str, ...], ...]:
    """Commands that may run after consent, including checks and final verification."""
    executable = str(_environment_python(plan.root / ".venv"))
    commands = [(str(plan.python), "-I", "-S", "-c", _PYTHON_VERSION_CODE), (str(plan.uv), "--version")]
    if plan.state == "present":
        commands.extend(((executable, "-I", "-c", _EXISTING_CODE), (*plan.command, "--check")))
    commands.extend((plan.command, (executable, "-I", "-c", _VERIFY_CODE, str(plan.root))))
    return tuple(commands)


def _fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    identity = root.stat()
    digest.update(f"{identity.st_dev}:{identity.st_ino}".encode())
    if (root / "fpdb_3_legacy").is_symlink():
        raise SetupError("The source package must not be a symbolic link.")
    for relative in ("pyproject.toml", "uv.lock", "fpdb_3_legacy/fpdb.pyw"):
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise SetupError(f"Missing or linked project file: {relative}")
        digest.update(relative.encode())
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    return digest.hexdigest()


def _environment_python(environment: Path) -> Path:
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _state(root: Path) -> str:
    environment = root / ".venv"
    if environment.is_symlink() or (environment.exists() and not environment.is_dir()):
        raise SetupError("The .venv path is linked or is not a directory.")
    if not environment.exists():
        return "missing"
    python = _environment_python(environment)
    if not python.is_file() or not (environment / "pyvenv.cfg").is_file():
        return "incomplete"
    return "present"


def _check_workspace(root: Path) -> None:
    for parent in root.parents:
        metadata = parent / "pyproject.toml"
        if not metadata.is_file():
            continue
        try:
            data = tomllib.loads(metadata.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "workspace" in data.get("tool", {}).get("uv", {}):
            raise SetupError("Nested uv workspaces require setup from their workspace root.")


def plan_setup(root: str | Path, python: str | Path, uv: str | Path | None = None) -> SetupPlan:
    """Inspect files only. No interpreter, uv or project code is run."""
    root = Path(root).absolute()
    if root.is_symlink() or installs.layout_kind(root) != installs.SOURCE:
        raise SetupError("Choose a source installation with pyproject.toml and fpdb_3_legacy/fpdb.pyw.")
    root = root.resolve(strict=True)
    _check_workspace(root)
    if not os.access(root, os.W_OK):
        raise SetupError("The source folder is not writable.")
    fingerprint = _fingerprint(root)
    try:
        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SetupError("Project metadata could not be read.") from exc
    if project.get("project", {}).get("name") != "fpdb-3":
        raise SetupError("This is not an FPDB source project.")
    uv_config = project.get("tool", {}).get("uv", {})
    version = uv_config.get("required-version", "")
    if set(uv_config) - {"required-version"} or not version.startswith("==") or not version[2:].replace(".", "").isdigit():
        raise SetupError("This project's uv configuration is not supported by the scoped setup.")
    python = Path(python).absolute()
    if not python.is_file() or python.parent.resolve().is_relative_to(root / ".venv"):
        raise SetupError("Choose an existing Python outside the environment being repaired.")
    uv_path = Path(uv or shutil.which("uv") or "")
    if not uv_path.is_file():
        raise SetupError("uv was not found. Install the project's required uv version first.")
    uv_path = uv_path.absolute()
    state = _state(root)
    command = (str(uv_path), "sync", "--locked", "--no-config", "--no-managed-python", "--no-python-downloads",
               "--no-cache", "--no-install-project", "--python", str(python), "--project", str(root))
    return SetupPlan(root, python, uv_path, fingerprint, version[2:], state, command)


def _environment(root: Path, scratch: Path) -> dict[str, str]:
    # Do not inherit UV_*, Python, virtualenv or launcher data settings.
    allowed = ("PATH", "SystemRoot", "WINDIR", "LANG", "LC_ALL", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
               "SSL_CERT_FILE", "SSL_CERT_DIR")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.update(HOME=str(scratch), USERPROFILE=str(scratch), TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
               UV_PROJECT_ENVIRONMENT=str(root / ".venv"), UV_PYTHON_DOWNLOADS="never",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return env


def _stop(process: subprocess.Popen) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=3)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        return
    try:
        parent = psutil.Process(process.pid)
        children = parent.children(recursive=True)
        for child in reversed(children):
            child.terminate()
        parent.terminate()
        _, alive = psutil.wait_procs([*children, parent], timeout=3)
        for child in alive:
            child.kill()
    except psutil.NoSuchProcess:
        pass
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def run_command(command: tuple[str, ...], env: Mapping[str, str], root: Path,
                cancelled: Callable[[], bool]) -> tuple[int, str]:
    """Run without a shell and keep output local and bounded on return."""
    with tempfile.TemporaryFile(dir=env["TMPDIR"]) as output:
        if cancelled():
            raise SetupCancelled("Setup cancelled.")
        # Commands are constructed from the confirmed setup plan as argument lists.
        with subprocess.Popen(command, cwd=root, env=dict(env), stdin=subprocess.DEVNULL,  # nosec B603  # nosemgrep
                                   stdout=output, stderr=subprocess.STDOUT,
                                   start_new_session=os.name == "posix") as process:
            try:
                _track_child(root, process.pid)
                while process.poll() is None:
                    if cancelled():
                        raise SetupCancelled("Setup cancelled.")
                    time.sleep(0.1)
            finally:
                if os.name == "posix" or process.poll() is None:
                    _stop(process)
                _track_child(root, None)
        output.seek(0)
        return process.returncode, output.read(16 * 1024).decode("utf-8", errors="replace")


def target_running(root: Path) -> bool:
    """Detect processes using the checkout or its environment, including external launches."""
    env = root / ".venv"
    for process in psutil.process_iter(("pid", "exe", "cwd", "cmdline"), ad_value=None):
        info = process.info
        exe, cwd = info.get("exe"), info.get("cwd")
        args = info.get("cmdline") or []
        if any(str(arg).startswith(str(env) + os.sep) for arg in [exe or "", *args]):
            return True
        if exe and Path(exe).name.casefold() in {"uv", "uv.exe"}:
            if cwd and Path(cwd).absolute() == root:
                return True
            if any(arg == "--project" and index + 1 < len(args) and Path(args[index + 1]).absolute() == root
                   for index, arg in enumerate(args)):
                return True
        if exe and "python" in Path(exe).name.lower():
            if cwd and Path(cwd).absolute().is_relative_to(root):
                return True
            if any(Path(arg).is_absolute() and Path(arg).is_relative_to(root) for arg in args):
                return True
    return False


def _check_plan(plan: SetupPlan, running: Callable[[Path], bool]) -> None:
    fresh = plan_setup(plan.root, plan.python, plan.uv)
    if fresh != plan:
        raise SetupError("The selected source or environment changed. Review it again.")
    if running(plan.root):
        raise SetupError("The selected source is running. Close it before setup.")


def _require_success(result: tuple[int, str], message: str) -> str:
    code, output = result
    if code:
        raise SetupError(message)
    return output.strip()


def _write_journal(root: Path, data: dict) -> None:
    temporary = root / f"{_JOURNAL}.{uuid.uuid4().hex}"
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, root / _JOURNAL)
    finally:
        temporary.unlink(missing_ok=True)


def _lock(root: Path) -> None:
    try:
        descriptor = os.open(root / _LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise SetupError("Another setup or interrupted repair holds the lock. Review recovery first.") from exc
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        json.dump({"owner": os.getpid(), "child": None}, stream)
        stream.flush()
        os.fsync(stream.fileno())


def _lock_data(lock: Path) -> dict:
    value = json.loads(lock.read_text(encoding="ascii"))
    if isinstance(value, int) and not isinstance(value, bool):  # Older locks contained only the launcher PID.
        return {"owner": value, "child": None}
    if not isinstance(value, dict) or not isinstance(value.get("owner"), int) or isinstance(value.get("owner"), bool):
        raise SetupError("The setup lock cannot be verified. Preserve it for manual recovery.")
    if value.get("child") is not None and (not isinstance(value["child"], int) or isinstance(value["child"], bool)):
        raise SetupError("The setup child cannot be verified. Preserve the lock.")
    return value


def _track_child(root: Path, child: int | None) -> None:
    lock = root / _LOCK
    if not lock.exists():
        return  # run_command can also be used independently of a setup transaction.
    data = _lock_data(lock)
    if data["owner"] != os.getpid():
        raise SetupError("The setup lock changed unexpectedly.")
    data["child"] = child
    temporary = root / f"{_LOCK}.{uuid.uuid4().hex}"
    try:
        with temporary.open("x", encoding="ascii") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, lock)
    finally:
        temporary.unlink(missing_ok=True)


def _child_running(pid: int) -> bool:
    if pid <= 0:
        return True
    if psutil.pid_exists(pid):
        return True
    if os.name == "posix":
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    return False


def _backup_path(root: Path, data: dict) -> Path:
    name = data.get("backup", "")
    if not isinstance(name, str) or not name.startswith(_BACKUP):
        raise SetupError("Invalid recovery journal. Preserve the environment and inspect it manually.")
    token = name[len(_BACKUP):]
    if len(token) != 32 or any(char not in "0123456789abcdef" for char in token):
        raise SetupError("Invalid recovery journal. Preserve the environment and inspect it manually.")
    backup = root / name
    if backup.is_symlink() or (backup.exists() and not backup.is_dir()):
        raise SetupError("The recovery backup is not a regular directory.")
    return backup


def _rollback(root: Path, data: dict) -> None:
    backup = _backup_path(root, data)
    environment = root / ".venv"
    if environment.is_symlink() or (environment.exists() and not environment.is_dir()):
        raise SetupError("The environment changed unexpectedly. The backup was preserved.")
    if data.get("had_environment"):
        if backup.exists():
            if environment.exists():
                shutil.rmtree(environment)
            backup.rename(environment)
        elif data.get("phase") == "syncing":
            raise SetupError("The recovery backup is missing. The environment was preserved.")
        # A prepared journal may precede the rename. Leave the original alone.
    elif data.get("phase") == "syncing" and environment.exists():
        shutil.rmtree(environment)
    (root / _JOURNAL).unlink(missing_ok=True)


def _clear_stale_lock(root: Path) -> None:
    lock = root / _LOCK
    if lock.is_symlink():
        raise SetupError("The setup lock is linked. Inspect it manually.")
    if lock.exists():
        try:
            data = _lock_data(lock)
            pid = data["owner"]
        except (OSError, ValueError) as exc:
            raise SetupError("The setup lock cannot be verified. Preserve it for manual recovery.") from exc
        if pid <= 0 or psutil.pid_exists(pid) or (
            data.get("child") is not None and _child_running(data["child"])
        ):
            raise SetupError("A setup process may still be running.")
        lock.unlink()


def recover_setup(root: str | Path, *, confirmed: bool, running: Callable[[Path], bool] = target_running) -> None:
    """Restore an interrupted transaction only after explicit user approval."""
    root = Path(root).resolve(strict=True)
    if not confirmed:
        raise SetupError("Recovery requires confirmation.")
    if installs.layout_kind(root) != installs.SOURCE:
        raise SetupError("Choose the original FPDB source folder for recovery.")
    _clear_stale_lock(root)
    _lock(root)
    try:
        if running(root):
            raise SetupError("Close the selected source before recovery.")
        journal = root / _JOURNAL
        if not journal.exists():
            return
        data = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("had_environment"), bool):
            raise SetupError("Invalid recovery journal.")
        backup = _backup_path(root, data)
        if data.get("phase") == "committed":
            # The new environment passed verification before the interruption.
            if not _environment_python(root / ".venv").is_file():
                raise SetupError("The verified environment is missing. The backup was preserved.")
            if backup.exists():
                shutil.rmtree(backup)
            journal.unlink()
        elif data.get("phase") in {"prepared", "syncing"}:
            _rollback(root, data)
        else:
            raise SetupError("Invalid recovery phase.")
    finally:
        (root / _LOCK).unlink(missing_ok=True)


def _check_tools(plan: SetupPlan, env: Mapping[str, str], run: Callable, cancelled: Callable[[], bool]) -> None:
    python_version = _require_success(
        run((str(plan.python), "-I", "-S", "-c", _PYTHON_VERSION_CODE), env, plan.root, cancelled),
        "The selected Python could not be checked.",
    )
    try:
        version = tuple(map(int, python_version.split(".")))
    except ValueError as exc:
        raise SetupError("The selected Python returned an invalid version.") from exc
    if not (3, 11, 5) <= version < (4,):
        raise SetupError("FPDB requires Python 3.11.5 or later, below 4.")
    uv_version = _require_success(run((str(plan.uv), "--version"), env, plan.root, cancelled),
                                  "uv could not be checked.")
    if uv_version.split()[:2] != ["uv", plan.uv_version]:
        raise SetupError(f"This project requires uv {plan.uv_version}.")


def _verify_environment(plan: SetupPlan, env: Mapping[str, str], run: Callable, cancelled: Callable[[], bool]) -> None:
    executable = _environment_python(plan.root / ".venv")
    if not executable.is_file():
        raise SetupError("uv did not create the expected interpreter.")
    prefix = _require_success(run((str(executable), "-I", "-c", _VERIFY_CODE, str(plan.root)), env, plan.root, cancelled),
                              "The new interpreter could not load FPDB dependencies.")
    if Path(prefix).resolve() != (plan.root / ".venv").resolve() or _fingerprint(plan.root) != plan.fingerprint:
        raise SetupError("The final environment or project files failed verification.")


def _existing_interpreter_works(plan: SetupPlan, env: Mapping[str, str], run: Callable,
                                cancelled: Callable[[], bool]) -> bool:
    python = _environment_python(plan.root / ".venv")
    try:
        code, prefix = run((str(python), "-I", "-c", _EXISTING_CODE), env, plan.root, cancelled)
    except OSError:
        return False
    return code == 0 and Path(prefix.strip()).resolve() == (plan.root / ".venv").resolve()


def _sync_environment(plan, env, run, cancelled, progress) -> None:
    root = plan.root
    transaction = {"backup": _BACKUP + uuid.uuid4().hex, "had_environment": plan.state != "missing",
                   "phase": "prepared"}
    _write_journal(root, transaction)
    try:
        backup = _backup_path(root, transaction)
        if transaction["had_environment"]:
            (root / ".venv").rename(backup)
        transaction["phase"] = "syncing"
        _write_journal(root, transaction)
        progress("Synchronizing the locked environment. Packages may be downloaded…")
        _require_success(run(plan.command, env, root, cancelled),
                         "uv sync failed. Check the lockfile, network and package availability.")
        if cancelled():
            raise SetupCancelled("Setup cancelled.")
        progress("Verifying the interpreter at its final location…")
        _verify_environment(plan, env, run, cancelled)
        committed = {**transaction, "phase": "committed"}
        _write_journal(root, committed)
    except BaseException:
        _rollback(root, transaction)
        raise
    if backup.exists():
        shutil.rmtree(backup)
    (root / _JOURNAL).unlink()


def execute_setup(
    plan: SetupPlan,
    *,
    confirmed: bool,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[str], None] = lambda _message: None,
    running: Callable[[Path], bool] = target_running,
    run: Callable = run_command,
) -> bool:
    """Install or repair at the final path. Return False for an already synced environment."""
    if not confirmed:
        raise SetupError("Trust confirmation is required before running setup.")
    if cancelled():
        raise SetupCancelled("Setup cancelled.")
    _check_plan(plan, running)
    root = plan.root
    _lock(root)
    try:
        if (root / _JOURNAL).exists():
            raise SetupError("An interrupted setup needs recovery first.")
        with tempfile.TemporaryDirectory(prefix="fpdb-uv-") as directory:
            env = _environment(root, Path(directory))
            progress("Checking Python and uv…")
            _check_tools(plan, env, run, cancelled)
            _check_plan(plan, running)
            if plan.state == "present" and _existing_interpreter_works(plan, env, run, cancelled):
                progress("Checking the existing environment…")
                code, _output = run((*plan.command, "--check"), env, root, cancelled)
                if code == 0:
                    return False
                if code != 1:
                    raise SetupError("The existing environment could not be checked. No changes were made.")
            _check_plan(plan, running)
            if cancelled():
                raise SetupCancelled("Setup cancelled.")
            _sync_environment(plan, env, run, cancelled, progress)
            return True
    finally:
        (root / _LOCK).unlink(missing_ok=True)
