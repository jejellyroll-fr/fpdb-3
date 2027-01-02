"""What a folder holds: a packaged fpdb, a source copy, or neither (#1358).

Everything is read from files. A path check that ran what it found would run whatever a
download holds, so the version comes from the provenance the packaging wrote (#1146),
the capabilities from the source the bundle carries beside its executable, and a
checkout's revision from git with the repository's own commands switched off.

What cannot be read is *unknown*. The name of a folder and the date of a file are not
evidence of a version, and are never used as such.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import tomllib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from fpdb_3_legacy.version_info import CHANNEL_SOURCE, UNKNOWN, BuildIdentity, identify_build

PACKAGED = "packaged"
SOURCE = "source"

OK = "ok"
PROBLEM = "problem"
UNSURE = "unknown"

PACKAGE = "fpdb_3_legacy"
#: The oldest Python fpdb runs on, as in ``pyproject.toml``.
MINIMUM_PYTHON = (3, 11, 5)

#: The settings a copy starts with, and where a Linux package may have put them.
_EXAMPLE = "HUD_config.xml.example"
_SYSTEM_SETTINGS = Path("/usr/share/python-fpdb")

_GIT_TIMEOUT_SECONDS = 5
#: A module larger than this is not one of ours; a folder with more entries is not searched whole.
_MAX_SOURCE_BYTES = 4_000_000
_MAX_ENTRIES = 300
_ENVIRONMENTS = (".venv", "venv")
_REVISION = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True)
class Check:
    """One thing looked at, what was found, and how to repair it."""

    state: str
    message: str
    repair: str = ""
    code: str = ""


@dataclass(frozen=True)
class Capabilities:
    """What a copy can do; None where its files do not say."""

    #: It takes ``FPDB_DATA_DIR``, so its data can be put somewhere else.
    data_dir: bool | None = None
    #: It takes ``FPDB_REPLAY_SKIN``, so a table skin can be previewed in it.
    replay_skin: bool | None = None


@dataclass(frozen=True)
class Installation:  # pylint: disable=too-many-instance-attributes  # a record of facts
    """One copy of fpdb, as far as its files can tell."""

    root: Path
    kind: str
    entry: Path
    package: Path | None = None
    interpreter: Path | None = None
    identity: BuildIdentity = BuildIdentity(version=UNKNOWN, channel=CHANNEL_SOURCE)
    #: The full revision of a git checkout, or "" when there is none to read.
    revision: str = ""
    git_checkout: bool = False
    capabilities: Capabilities = Capabilities()
    checks: tuple[Check, ...] = ()

    @property
    def launchable(self) -> bool:
        return not any(check.state == PROBLEM for check in self.checks)

    @property
    def problems(self) -> list[Check]:
        return [check for check in self.checks if check.state == PROBLEM]

    @property
    def label(self) -> str:
        """The build in a few words: version, channel, commit."""
        if self.kind == SOURCE and not self.git_checkout:
            return f"{self.identity.label}, commit unknown"
        return self.identity.label


def first_settings(found: Installation) -> Path | None:
    """The example a copy makes its first settings from, looked for as ``Configuration`` does.

    Its working folder comes before its own files: a source copy runs from its package.
    """
    folders = [_SYSTEM_SETTINGS, found.entry.parent]
    if found.package is not None:
        if found.kind == SOURCE:
            folders[1] = found.package
        folders += [found.package.parent, found.package]
    return next((folder / _EXAMPLE for folder in folders if (folder / _EXAMPLE).exists()), None)


# -- reading files ---------------------------------------------------------------------------------------------


def read_source(path: Path) -> str:
    """The text of a module, or "" when it cannot be read or is too large to be one of ours."""
    try:
        if path.stat().st_size > _MAX_SOURCE_BYTES:
            return ""
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def module_constant(path: Path, name: str) -> Any:
    """The literal a module assigns to ``name`` at its top level, or None.

    Parsed, never imported: importing a module runs it.
    """
    try:
        tree = ast.parse(read_source(path))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            try:
                return ast.literal_eval(value)
            except (ValueError, TypeError, SyntaxError, RecursionError, MemoryError):
                return None
    return None


def _capabilities(package: Path | None) -> Capabilities:
    if package is None:
        return Capabilities()
    data_dir = module_constant(package / "startup_paths.py", "DATA_DIR_ENV") == "FPDB_DATA_DIR"
    readers = ("replay_skin_preferences.py", "GuiReplayer.py")
    replay_skin = any("FPDB_REPLAY_SKIN" in read_source(package / reader) for reader in readers)
    return Capabilities(data_dir=data_dir, replay_skin=replay_skin)


def run_git(root: Path, *args: str) -> str | None:
    """What git says about ``root``, or None.

    A downloaded folder may bring its own ``.git/config``, which can name a program for
    git to run. The one read-only commands obey, ``core.fsmonitor``, is switched off.
    """
    git = shutil.which("git")
    if git is None:
        return None
    command = [git, "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=", *args]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        completed = subprocess.run(  # nosec B603 - fixed argv, no shell
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            cwd=root,
            # A partial clone would otherwise fetch what it lacks: reading is local.
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
            timeout=_GIT_TIMEOUT_SECONDS,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip()


def git_describe(root: Path) -> tuple[str, str] | None:
    """``(describe, full revision)`` of the checkout at ``root``, or None when it is not one.

    A source ZIP unpacked inside another repository is not a checkout of fpdb, so the
    ``.git`` must be its own.
    """
    if not (root / ".git").exists():
        return None
    revision = run_git(root, "rev-parse", "HEAD")
    if revision is None or not _REVISION.match(revision):
        return None
    described = run_git(root, "describe", "--tags", "--always", "--dirty", "--abbrev=7") or revision[:7]
    return described, revision


# -- a source copy ---------------------------------------------------------------------------------------------


def _interpreters(root: Path) -> Iterator[Path]:
    for environment in _ENVIRONMENTS:
        folder = root / environment
        # Without a console window on Windows, where fpdb has no use for one.
        yield from (folder / "Scripts" / "pythonw.exe", folder / "Scripts" / "python.exe", folder / "bin" / "python")


def _environment_of(interpreter: Path) -> Path | None:
    """The virtual environment an interpreter belongs to, when it is in one."""
    folder = interpreter.parent.parent
    return folder if (folder / "pyvenv.cfg").is_file() else None


def _python_version(environment: Path) -> tuple[int, ...] | None:
    for line in read_source(environment / "pyvenv.cfg").splitlines():
        key, _equals, value = line.partition("=")
        if key.strip().lower() in {"version", "version_info"}:
            numbers = re.findall(r"\d+", value)[:3]
            return tuple(int(number) for number in numbers) or None
    return None


def _environment_checks(environment: Path | None) -> list[Check]:
    if environment is None:
        return [Check(UNSURE, "This Python is not in a virtual environment: its packages were not checked.")]
    version = _python_version(environment)
    if version is not None and version < MINIMUM_PYTHON[: len(version)]:
        wanted = ".".join(map(str, MINIMUM_PYTHON))
        found = ".".join(map(str, version))
        return [
            Check(PROBLEM, f"Its Python is {found}; fpdb needs {wanted} or later.", "Create the environment again.")
        ]
    packages = [environment / "Lib" / "site-packages", *environment.glob("lib/python*/site-packages")]
    present = [folder for folder in packages if folder.is_dir()]
    if not any((folder / "PySide6").is_dir() for folder in present):
        return [
            Check(
                PROBLEM,
                "fpdb's packages are not installed in its environment (PySide6 is missing).",
                "Run “uv sync” in the folder.",
            )
        ]
    return [Check(OK, "fpdb's packages are installed.")]


def _interpreter_checks(root: Path, chosen: Path | None) -> tuple[Path | None, list[Check]]:
    candidates = [chosen] if chosen is not None else list(_interpreters(root))
    found = next((path for path in candidates if path.is_file()), None)
    if found is not None:
        return found, [Check(OK, "Python found."), *_environment_checks(_environment_of(found))]
    if any(path.is_symlink() for path in candidates):
        message, repair = "Its environment points to a Python that is gone.", "Run “uv sync” in the folder."
    else:
        message, repair = "No Python environment in the folder.", "Run “uv sync” there, or choose a Python."
    return None, [Check(PROBLEM, message, repair)]


def _declared_version(root: Path) -> str:
    """The version ``pyproject.toml`` declares: the release the source started from."""
    try:
        project = tomllib.loads(read_source(root / "pyproject.toml")).get("project")
    except tomllib.TOMLDecodeError:
        return UNKNOWN
    version = project.get("version") if isinstance(project, dict) else None
    return version if isinstance(version, str) and version else UNKNOWN


def _inspect_source(root: Path, interpreter: Path | None) -> Installation:
    package = root / PACKAGE
    described = git_describe(root)
    if described is not None:
        identity = identify_build(described[0])
        origin = Check(OK, f"Git checkout, revision {described[1][:9]}.")
    else:
        identity = BuildIdentity(version=_declared_version(root), channel=CHANNEL_SOURCE)
        origin = Check(UNSURE, "Source without git: the version it declares is known, its exact revision is not.")
    python, checks = _interpreter_checks(root, interpreter)
    return Installation(
        root=root,
        kind=SOURCE,
        entry=package / "fpdb.pyw",
        package=package,
        interpreter=python,
        identity=identity,
        revision=described[1] if described else "",
        git_checkout=described is not None,
        capabilities=_capabilities(package),
        checks=(Check(OK, "fpdb's source found."), origin, *checks),
    )


# -- a packaged build ------------------------------------------------------------------------------------------


def _packaged_entry(root: Path) -> tuple[Path, Path | None] | None:
    """``(executable, package folder)`` of a build unpacked at ``root``, or None.

    The package folder is evidence that the executable is fpdb's, and where its source is
    read. A lone executable with the right name proves nothing, and is not reported.
    """
    if root.suffix.casefold() == ".app":
        executable = root / "Contents" / "MacOS" / "fpdb"
        homes = [root / "Contents" / "Resources", root / "Contents" / "Frameworks"]
    else:
        windows = root / "fpdb.exe"
        executable = windows if windows.is_file() else root / "fpdb"
        homes = [root / "_internal", root]
    if not executable.is_file():
        return None
    package = next((home / PACKAGE for home in homes if (home / PACKAGE).is_dir()), None)
    if package is None and not any((home / "gfx").is_dir() for home in homes):
        return None
    return executable, package


def _platform_check(executable: Path) -> Check:
    """Whether this system can run the file, from its name, its place and its permissions."""
    windows = executable.suffix.lower() == ".exe"
    app_bundle = any(part.casefold().endswith(".app") for part in executable.parts)
    if windows != (sys.platform == "win32") or (app_bundle and sys.platform != "darwin"):
        return Check(
            PROBLEM, "This build is for another operating system.", "Download the build for this one from the releases.",
            code="unsupported_platform",
        )
    if not windows and not os.access(executable, os.X_OK):
        return Check(
            PROBLEM, "The program is not marked as executable.", "Unpack the archive again, with its permissions."
        )
    return Check(OK, "Program found.")


def _inspect_packaged(root: Path, executable: Path, package: Path | None) -> Installation:
    declared = module_constant(package / "__init__.py", "__version__") if package is not None else None
    provenance = module_constant(package / "build_provenance.py", "BUILD_PROVENANCE") if package is not None else None
    identity = identify_build(
        declared if isinstance(declared, str) else UNKNOWN,
        frozen=True,
        provenance=provenance if isinstance(provenance, dict) else {},
    )
    checks = [_platform_check(executable)]
    if identity.version == UNKNOWN:
        checks.append(Check(UNSURE, "This build does not say which version it is."))
    return Installation(
        root=root,
        kind=PACKAGED,
        entry=executable,
        package=package,
        identity=identity,
        capabilities=_capabilities(package),
        checks=tuple(checks),
    )


# -- any folder ------------------------------------------------------------------------------------------------


def layout_kind(root: Path) -> str | None:
    """Identify a layout from files alone, without invoking Git or a bundled program."""
    if (root / PACKAGE / "fpdb.pyw").is_file() and (root / "pyproject.toml").is_file():
        return SOURCE
    return PACKAGED if _packaged_entry(root) is not None else None


def _inspect_folder(root: Path, interpreter: Path | None = None) -> Installation | None:
    if layout_kind(root) == SOURCE:
        return _inspect_source(root, interpreter)
    packaged = _packaged_entry(root)
    return _inspect_packaged(root, *packaged) if packaged is not None else None


def _starting_folders(path: Path) -> Iterator[Path]:
    """The folders a choice may stand for: itself, its folder for a file, the ``.app`` around it."""
    for folder in (path, *path.parents):
        if folder.suffix == ".app":
            yield folder
            return
    if not path.is_file():
        yield path
        return
    yield path.parent
    if path.parent.name == PACKAGE:
        yield path.parent.parent


def _children(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as entries:
            found = [Path(entry.path) for _index, entry in zip(range(_MAX_ENTRIES), entries) if entry.is_dir()]
    except OSError:
        return []
    return sorted(child for child in found if not child.name.startswith("."))


def inspect(path: str | Path, interpreter: str | Path | None = None) -> Installation | None:
    """The fpdb at ``path``: a folder, a program, ``fpdb.pyw`` or a ``.app``. None when there is none.

    An archive is often unpacked into a folder that holds the real one, so one level
    below is looked at too.
    """
    chosen = Path(os.path.abspath(os.path.expanduser(path)))
    python = Path(os.path.abspath(os.path.expanduser(interpreter))) if interpreter else None
    for folder in _starting_folders(chosen):
        found = _inspect_folder(folder, python)
        if found is not None:
            return found
    if not chosen.is_dir():
        return None
    return next((found for child in _children(chosen) if (found := _inspect_folder(child, python))), None)


def discover(folders: Iterable[str | Path], *, cancelled: Callable[[], bool] | None = None) -> list[Installation]:
    """The copies of fpdb in ``folders`` and one level below each, once each."""
    seen: dict[str, Installation] = {}
    for folder in folders:
        if cancelled is not None and cancelled():
            break
        start = Path(os.path.abspath(os.path.expanduser(folder)))
        for candidate in (start, *_children(start)):
            if cancelled is not None and cancelled():
                return list(seen.values())
            found = inspect(candidate)
            if found is not None:
                seen.setdefault(os.path.normcase(os.path.realpath(found.root)), found)
    return list(seen.values())


def relink(
    missing: str | Path,
    kind: str,
    folders: Iterable[str | Path],
    *,
    cancelled: Callable[[], bool] | None = None,
) -> list[Installation]:
    """Copies that may be the one that used to be at ``missing``: offered, never chosen alone.

    The same folder name comes first, since a folder is usually moved rather than renamed.
    ``UNKNOWN`` as the kind accepts any: the registry may never have learnt what was there.
    """
    name = Path(missing).name
    candidates = [found for found in discover(folders, cancelled=cancelled) if kind in (UNKNOWN, found.kind)]
    return sorted(candidates, key=lambda found: found.root.name != name)


def short(path: Path) -> str:
    """A path with the user's folder as ``~``: shorter, and without their name in a screenshot."""
    try:
        return str(Path("~") / path.relative_to(Path.home()))
    except (ValueError, RuntimeError):
        return str(path)


def missing(path: str | Path) -> Installation:
    """What stands for a saved path where there is no fpdb any more."""
    root = Path(path)
    if not root.exists():
        gone = "The folder is not there any more."
    elif not root.is_dir() or not os.access(root, os.R_OK | os.X_OK):
        gone = "The folder is not available or cannot be read."
    else:
        gone = "There is no fpdb in this folder."
    check = Check(PROBLEM, gone, "Choose the folder again.")
    return Installation(root=root, kind=UNKNOWN, entry=root, checks=(check,))


def with_check(installation: Installation, check: Check) -> Installation:
    """The same copy with one more finding."""
    return replace(installation, checks=(*installation.checks, check))
