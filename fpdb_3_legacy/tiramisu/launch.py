"""Starting one fpdb, or two that cannot touch each other's data (#1360).

A plan is made and checked before anything starts, so that a comparison is refused as a
whole rather than left half running. Commands are argument lists, each child has its own
working folder and environment, and the launcher's own are never changed.

The launcher never ends an fpdb it started. A hand may be importing or a note half
written, and no signal asks about either on every system; fpdb's own window does. A
child is detached from the launcher for the same reason: closing one leaves the other.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess  # nosec B404 - argument lists, no shell
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fpdb_3_legacy.tiramisu.installs import PACKAGE, PACKAGED, Installation, first_settings
from fpdb_3_legacy.tiramisu.profiles import (
    Profile,
    ProfileError,
    Targets,
    effective_targets,
    escapes,
    launcher_home,
    meets_user_data,
    normal_data_dir,
    shared,
)

#: The folder of a table skin, for one fpdb and without changing its settings.
SKIN_ENV = "FPDB_REPLAY_SKIN"

STARTING = "starting"
RUNNING = "running"
CLOSED = "closed"
FAILED = "failed"

#: How long fpdb may take to show its window; only what the launcher says depends on it.
OPENING_SECONDS = 5


class LaunchRefusedError(RuntimeError):
    """Nothing was started; ``reasons`` says why, each a sentence for the user."""

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__(" ".join(reasons))
        self.reasons = list(reasons)


@dataclass(frozen=True)
class Plan:
    """One copy, the data it will use, and exactly how it is started."""

    slot: str
    installation: Installation
    profile: Profile | None
    command: tuple[str, ...]
    folder: Path
    environment: Mapping[str, str] = field(repr=False)
    log: Path = field(repr=False)

    @property
    def data_dir(self) -> Path:
        if self.profile is not None:
            return self.profile.data
        return normal_data_dir(self.installation.capabilities.data_dir, self.environment)

    @property
    def data_label(self) -> str:
        """The sentence the window shows before a start."""
        if self.profile is not None:
            return f"Test profile “{self.profile.name}”: {self.data_dir}"
        return f"Your normal fpdb data: {self.data_dir}"

    def targets(self) -> Targets:
        home = self.profile.home if self.profile is not None else self.data_dir.parent
        return effective_targets(self.data_dir, home, first_settings(self.installation))


def command_for(installation: Installation) -> tuple[tuple[str, ...], Path]:
    """The argument list and the working folder that start a copy."""
    if installation.kind == PACKAGED:
        return (str(installation.entry),), installation.entry.parent
    launcher = installation.root / PACKAGE / "legacy_launcher.py"
    python = str(installation.interpreter)
    if launcher.is_file():
        return (python, "-m", f"{PACKAGE}.legacy_launcher"), installation.root
    return (python, str(installation.entry)), installation.entry.parent


def _unpackaged(child: dict[str, str]) -> None:
    """Take out what PyInstaller put in a packaged launcher's environment.

    It is meant for the launcher's own libraries: another program that inherits it looks
    for its own in the launcher's folder.
    """
    for name in [name for name in child if name.startswith(("_PYI_", "_MEIPASS"))]:
        del child[name]
    for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        original = child.pop(f"{name}_ORIG", None)
        if original is not None:
            child[name] = original
        elif getattr(sys, "frozen", False):
            child.pop(name, None)


def child_environment(installation: Installation, own: Profile | None) -> dict[str, str]:
    """The environment of a copy, and of the tools in its source; the launcher's own is not touched."""
    child = dict(os.environ) if own is None else own.environment()
    _unpackaged(child)
    if child.get("FPDB_DATA_DIR", "").strip():
        # A relative one starts from this process's folder, and the child has another.
        child["FPDB_DATA_DIR"] = str(normal_data_dir(True, child))
    # What this process was itself started with must not reach another copy's Python.
    for name in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__"):
        child.pop(name, None)
    if installation.kind != PACKAGED:
        # A copied environment still names the folder it was made in, and would run the
        # source there: the chosen folder comes first, for fpdb and for its helpers.
        child["PYTHONPATH"] = str(installation.root)
    return child


def plan(slot: str, installation: Installation, own: Profile | None = None, *, skin: Path | None = None) -> Plan:
    """How ``installation`` will start, checked; raises :class:`LaunchRefusedError` when it must not.

    ``skin`` is the folder of a table skin to show, in a test profile only.
    """
    reasons = [f"{check.message} {check.repair}".strip() for check in installation.problems]
    capabilities = installation.capabilities
    if own is not None and capabilities.data_dir is not True:
        known = "cannot" if capabilities.data_dir is False else "is not known to"
        reasons.append(
            f"This build ({installation.label}) {known} keep its data in a test profile. "
            "Start it alone with your normal data, or choose a build made after 3.11.1."
        )
    reasons += _skin_reasons(installation, own, skin)
    if not reasons and own is not None:
        reasons = prepare(own, first_settings(installation))
    if reasons:
        raise LaunchRefusedError(reasons)
    command, folder = command_for(installation)
    log = launcher_home() / "logs" / f"{slot}.log"
    environment = child_environment(installation, own)
    if skin is not None:
        environment[SKIN_ENV] = os.path.abspath(skin)
    return Plan(slot, installation, own, command, folder, environment, log)


def _skin_reasons(installation: Installation, own: Profile | None, skin: Path | None) -> list[str]:
    """Why a skin cannot safely be shown in this copy's test profile."""
    if skin is None:
        return []
    reasons = []
    if own is None:
        reasons.append("A skin is shown in a test profile, never on your normal data.")
    if installation.capabilities.replay_skin is not True:
        reasons.append(f"This build ({installation.label}) is not known to draw table skins. Choose a later build.")
    if not skin.is_dir():
        reasons.append("The skin's folder is not there any more. Choose it again.")
    return reasons


def prepare(own: Profile, example: Path | None = None) -> list[str]:
    """Make the profile and look at where it leads; the reasons to refuse it."""
    if meets_user_data(own, [normal_data_dir(False), normal_data_dir(True)]):
        return [f"Test profile “{own.name}” is inside your normal fpdb data. Choose another launcher folder."]
    try:
        own.create()
    except ProfileError as exc:
        return [str(exc)]
    return escapes(own, example)


def check_pair(first: Plan, second: Plan) -> None:
    """Refuse two copies that would write to the same place, before either starts."""
    if first.profile is None or second.profile is None:
        raise LaunchRefusedError(["Two copies are compared in two test profiles, never on your normal data."])
    reasons = [
        *escapes(first.profile, first_settings(first.installation)),
        *escapes(second.profile, first_settings(second.installation)),
    ]
    if reasons:
        raise LaunchRefusedError(reasons)
    meeting = shared(first.targets(), second.targets())
    if meeting or first.profile.root == second.profile.root:
        raise LaunchRefusedError([f"Both copies would write to the same {', '.join(meeting) or 'profile'}."])
    busy = [own.name for own in (first.profile, second.profile) if own.holder() is not None]
    if busy:
        raise LaunchRefusedError([f"Test profile “{name}” is already used by a running fpdb." for name in busy])


# -- processes -------------------------------------------------------------------------------------------------


class Instance:
    """One started fpdb: watched, never ended."""

    def __init__(self, started: Plan, process: subprocess.Popen[bytes], clock: float, claim: str = "") -> None:
        self.plan = started
        self._claim = claim
        self.process = process
        self.started_at = clock
        self._ended = False

    def state(self, now: float) -> str:
        """Opening, open, closed, or ended with an error. The end frees its test profile."""
        code = self.process.poll()
        age = now - self.started_at
        if code is None:
            return STARTING if age < OPENING_SECONDS else RUNNING
        if not self._ended:
            self._ended = True
            if self.plan.profile is not None:
                self.plan.profile.unlock(self._claim)
        return CLOSED if code == 0 else FAILED

    @property
    def exit_code(self) -> int | None:
        return self.process.poll()


def _detached() -> dict[str, object]:
    """What makes a child outlive the launcher, and get none of its signals."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
    return {"start_new_session": True}


class Starter:
    """Starts plans, one fpdb per slot at a time."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self.instances: dict[str, Instance] = {}

    def now(self) -> float:
        return self._clock()

    def running(self, slot: str) -> bool:
        instance = self.instances.get(slot)
        return instance is not None and instance.state(self.now()) in {STARTING, RUNNING}

    def start(self, wanted: Plan) -> Instance:
        """Start one fpdb; :class:`LaunchRefusedError` when it did not start, and nothing is left behind."""
        with self._lock:  # a double click asks twice
            if self.running(wanted.slot):
                raise LaunchRefusedError(["This copy is already running."])
            self._refuse_shared_data(wanted)
            own, claim = wanted.profile, ""
            if own is not None:
                try:
                    claim = own.lock()
                except ProfileError as exc:
                    raise LaunchRefusedError([str(exc)]) from exc
            try:
                # Settings may have changed since the preview was approved.
                # Recheck while holding the profile reservation, before spawn.
                process = self._spawn_checked(wanted)
            except LaunchRefusedError:
                if own is not None:
                    own.unlock(claim)
                raise
            except (OSError, ValueError) as exc:
                if own is not None:
                    own.unlock(claim)
                reason = getattr(exc, "strerror", None) or type(exc).__name__
                raise LaunchRefusedError([f"fpdb could not be started: {reason}."]) from exc
            if own is not None:
                with contextlib.suppress(OSError):  # fpdb runs; the lock stays this process's
                    own.hand_over(process.pid, claim)
            instance = Instance(wanted, process, self.now(), claim)
            self.instances[wanted.slot] = instance
            return instance

    def _spawn_checked(self, wanted: Plan) -> subprocess.Popen[bytes]:
        if wanted.profile is not None:
            reasons = escapes(wanted.profile, first_settings(wanted.installation))
            if reasons:
                raise LaunchRefusedError(reasons)
        self._refuse_shared_data(wanted)
        return self._spawn(wanted)

    def _refuse_shared_data(self, wanted: Plan) -> None:
        """Two copies on one set of files, the normal one included, is what the launcher exists to prevent."""
        targets = wanted.targets()
        for slot, other in self.instances.items():
            meeting = shared(targets, other.plan.targets()) if self.running(slot) else []
            if meeting:
                reason = (
                    f"The {slot} copy is running on the same {', '.join(meeting)}. Close it, or use a test profile."
                )
                raise LaunchRefusedError([reason])

    @staticmethod
    def _spawn(wanted: Plan) -> subprocess.Popen[bytes]:
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            # A packaged launcher's library folder is handed to its children too, by Windows.
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        wanted.log.parent.mkdir(parents=True, exist_ok=True)
        with open(wanted.log, "wb") as output:
            # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
            return subprocess.Popen(  # type: ignore[call-overload,no-any-return]  # nosec B603 - an argument list of a path the user chose
                list(wanted.command),
                cwd=wanted.folder,
                env=dict(wanted.environment),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **_detached(),
            )

    def start_pair(self, first: Plan, second: Plan) -> tuple[list[Instance], LaunchRefusedError | None]:
        """Start two checked copies: those that started, and what stopped the second.

        A second start that fails does not end the first: it is running, it may be in
        use, and the second can be tried again on its own.
        """
        check_pair(first, second)
        started = [self.start(first)]
        try:
            started.append(self.start(second))
        except LaunchRefusedError as exc:
            return started, exc
        return started, None
