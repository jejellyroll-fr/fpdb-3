"""Runtime identity of the running fpdb: version, packaging and environment.

A bug report is only actionable when it says *which* build produced it. Until
now the GUI answered that with a modal ``QMessageBox`` holding a licence blurb
and the config path, so users had to be walked through ``python -c`` snippets to
report their PySide6 or SQLite version, and packaged builds -- where no
interpreter is reachable at all -- could not report them even then.

This module collects those facts as plain data so the widget in
``GuiVersionInfo`` only has to render them. Keeping the collection Qt-free is
what makes it testable in the headless suite, and it also lets the checks stay
defensive: every probe here answers with a placeholder instead of raising, since
a version tab that crashes on a missing optional dependency is strictly worse
than one that reports the dependency as unavailable.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess  # nosec B404 - subprocess is used with fixed arguments and no shell
import sys
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any

__all__ = [
    "CHANNEL_DEVELOPMENT",
    "CHANNEL_PACKAGED",
    "CHANNEL_PRERELEASE",
    "CHANNEL_RELEASE",
    "CHANNEL_SOURCE",
    "DOCUMENTATION_URL",
    "ISSUES_URL",
    "REPOSITORY_URL",
    "UNKNOWN",
    "BuildIdentity",
    "GitCheckout",
    "VersionReport",
    "collect_report",
    "database_status",
    "detect_packaging",
    "read_build_provenance",
    "git_checkout",
    "identify_build",
    "runtime_environment",
    "window_title",
]

# Placeholder for any fact this build cannot determine. A single spelling keeps
# the rendered table uniform and gives the tests one value to assert against.
UNKNOWN = "unknown"

REPOSITORY_URL = "https://github.com/jejellyroll-fr/fpdb-3"
ISSUES_URL = "https://github.com/jejellyroll-fr/fpdb-3/issues"
DOCUMENTATION_URL = "https://github.com/jejellyroll-fr/fpdb-3/wiki"

# How long to wait for git. A checkout on a slow or unreachable network mount can
# hang `git describe` indefinitely, and this runs while the user is opening a
# tab: report "unknown" rather than freeze the GUI thread.
_GIT_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class GitCheckout:
    """What the source checkout can say about itself, if it is one at all."""

    is_repository: bool | None
    commit: str = UNKNOWN
    branch: str = UNKNOWN
    dirty: bool | None = False


@dataclass(frozen=True)
class VersionReport:
    """Everything the Version tab shows, already resolved to display strings."""

    version: str
    packaging: str
    git: GitCheckout
    runtime: dict[str, str] = field(default_factory=dict)
    config_file: str = UNKNOWN
    database: str = UNKNOWN
    #: What the packaging embedded about the build it produced (#1146): empty in
    #: a source checkout, which is described by ``git`` instead.
    provenance: dict[str, str] = field(default_factory=dict)


def detect_packaging() -> str:
    """Name the mechanism that produced the running build.

    PyInstaller and PyOxidizer both set ``sys.frozen`` but are told apart by the
    marker each leaves behind: PyInstaller unpacks to ``sys._MEIPASS``, while
    ``pyoxidizer.bzl`` assigns ``sys.frozen = 'pyoxidizer'`` outright. Anything
    else frozen is reported as such rather than guessed at, and an unfrozen
    process is running from source.
    """
    if not getattr(sys, "frozen", False):
        return "Source"
    if hasattr(sys, "_MEIPASS"):
        return "PyInstaller"
    marker = getattr(sys, "frozen", "")
    if isinstance(marker, str) and marker.lower() == "pyoxidizer":
        return "PyOxidizer"
    if "APPDIR" in os.environ:
        return "AppImage"
    return "Frozen"


#: The module ``tools/write_build_provenance.py`` generates at packaging time.
#: It is not in the repository -- a source checkout asks git instead -- so the
#: import is optional by design.
BUILD_PROVENANCE_MODULE = "fpdb_3_legacy.build_provenance"

#: The one key the reader insists on: without it there is nothing to name.
PROVENANCE_DESCRIBE = "describe"


def read_build_provenance() -> dict[str, Any]:
    """The provenance a packaged build carries about itself, or an empty dict.

    PyInstaller and PyOxidizer both bundle a Python module, and neither bundles
    an arbitrary data file without being told to, so the packaging writes its
    provenance as a module of constants. A source checkout has no such module
    and asks git; an older bundle has none either and reports itself as packaged.
    Every failure here is that same answer, because a title bar that raises on a
    missing optional module is worse than one that admits it does not know.
    """
    try:
        module = import_module(BUILD_PROVENANCE_MODULE)
    except Exception:  # noqa: BLE001 - any import problem means "not embedded"
        return {}
    embedded = getattr(module, "BUILD_PROVENANCE", None)
    if not isinstance(embedded, dict):
        return {}
    describe = embedded.get(PROVENANCE_DESCRIBE)
    if not isinstance(describe, str) or not describe:
        return {}
    return dict(embedded)


#: What a build is, as far as its own provenance can prove. The title names it so
#: a reader -- and a screenshot in a bug report -- says which build they are on,
#: without opening Help > Version.
CHANNEL_RELEASE = "release"
CHANNEL_PRERELEASE = "pre-release"
CHANNEL_DEVELOPMENT = "development"
CHANNEL_PACKAGED = "packaged"
CHANNEL_SOURCE = "source"

#: ``git describe --tags --dirty`` when the checkout is ahead of its tag:
#: ``3.11.1-4-g574e7de``, with or without a pre-release suffix before the count.
_AHEAD_OF_TAG = re.compile(
    r"^(?P<version>\d+(?:\.\d+)*)(?P<prerelease>-[0-9A-Za-z][0-9A-Za-z.\-]*?)?"
    r"-(?P<ahead>\d+)-g(?P<commit>[0-9a-f]{7,40})$",
)

#: A version and nothing else: ``3.11.1`` or a candidate, ``3.12.0-rc1``.
_VERSIONED = re.compile(r"^(?P<version>\d+(?:\.\d+)*)(?P<prerelease>-[0-9A-Za-z][0-9A-Za-z.\-]*)?$")

#: ``git describe --always`` in a repository with no reachable tag.
_COMMIT_ONLY = re.compile(r"^(?P<commit>[0-9a-f]{7,40})$")

#: Suffixes that make a version a candidate rather than a release.
_PRERELEASE_MARKERS = ("rc", "alpha", "beta", "pre", "dev")

#: What separates the application's name from the build in a window title.
TITLE_SEPARATOR = "\u2014"


@dataclass(frozen=True)
class BuildIdentity:
    """Which build this is, in the words a window title can show.

    Honest about what it cannot prove: a frozen build has no repository to ask,
    so it is named as packaged rather than as the release it may well be, until
    the packaging embeds its provenance (#1146's last slice).
    """

    version: str
    channel: str = CHANNEL_SOURCE
    commit: str = ""
    dirty: bool = False

    @property
    def label(self) -> str:
        """The compact form the title bar shows."""
        named = {CHANNEL_DEVELOPMENT: "DEV", CHANNEL_PACKAGED: "PACKAGED", CHANNEL_SOURCE: "SOURCE"}
        parts = [] if self.version == UNKNOWN else [self.version]
        channel = named.get(self.channel)
        if channel:
            parts.append(channel)
        if self.commit:
            parts.append(f"({self.commit})")
        label = " ".join(parts) or UNKNOWN
        return f"{label} (modified)" if self.dirty else label

    @property
    def detail(self) -> str:
        """The longer form a tooltip carries: what the label rests on."""
        described = {
            CHANNEL_DEVELOPMENT: "development build, ahead of its tag",
            CHANNEL_PRERELEASE: "pre-release",
            CHANNEL_PACKAGED: "packaged build, provenance not embedded",
            CHANNEL_SOURCE: "source tree without a resolved tag",
        }
        facts = [f"version {self.version}", described.get(self.channel, self.channel)]
        if self.commit:
            facts.append(f"commit {self.commit}")
        if self.dirty:
            facts.append("working tree modified")
        return ", ".join(facts)


def identify_build(
    displayed_version: str,
    *,
    frozen: bool = False,
    provenance: dict[str, Any] | None = None,
) -> BuildIdentity:
    """Read the provenance a version string already carries, and name the build.

    ``fpdb.pyw`` resolves that string with ``git describe --tags --always
    --dirty``, which is where the commits-since-tag count, the commit and the
    ``-dirty`` marker come from: reading them here avoids a second git process
    on the startup path.

    A frozen build has no repository to ask, so it answers from the provenance
    the packaging embedded at build time (#1146). ``provenance`` lets a caller
    pass it explicitly; otherwise it is read from the generated module, and when
    that module is absent -- an older bundle, or a build that could not describe
    its source -- the build is named packaged and claims nothing more.
    """
    if frozen:
        embedded = read_build_provenance() if provenance is None else provenance
        described = str(embedded.get("describe") or "") if embedded else ""
        if not described:
            return BuildIdentity(version=displayed_version, channel=CHANNEL_PACKAGED)
        identity = _identity_from_description(described)
        if identity.version == UNKNOWN:
            # The embedded string names only a commit, so the packaging has no
            # tag to report: fall back to what the package metadata declares.
            return BuildIdentity(version=displayed_version, channel=CHANNEL_PACKAGED)
        # The tag is the build's own name, so a packaged release reports the tag
        # it was cut from even when the package metadata lags behind it.
        return identity
    return _identity_from_description(displayed_version)


def _identity_from_description(displayed_version: str) -> BuildIdentity:
    """Name the build a ``git describe`` string proves, without asking git."""
    described = displayed_version[1:] if displayed_version.startswith("v") else displayed_version
    dirty = described.endswith("-dirty")
    if dirty:
        described = described[: -len("-dirty")]
    ahead = _AHEAD_OF_TAG.match(described)
    if ahead:
        return BuildIdentity(
            version=f"{ahead.group('version')}{ahead.group('prerelease') or ''}",
            channel=CHANNEL_DEVELOPMENT,
            commit=ahead.group("commit"),
            dirty=dirty,
        )
    versioned = _VERSIONED.match(described)
    if versioned:
        prerelease = versioned.group("prerelease") or ""
        candidate = any(marker in prerelease.lower() for marker in _PRERELEASE_MARKERS)
        return BuildIdentity(
            version=f"{versioned.group('version')}{prerelease}",
            channel=CHANNEL_PRERELEASE if candidate else CHANNEL_RELEASE,
            dirty=dirty,
        )
    commit_only = _COMMIT_ONLY.match(described)
    if commit_only:
        return BuildIdentity(
            version=UNKNOWN, channel=CHANNEL_DEVELOPMENT, commit=commit_only.group("commit"), dirty=dirty
        )
    return BuildIdentity(version=displayed_version, channel=CHANNEL_SOURCE)


def window_title(app_name: str, identity: BuildIdentity, separator: str = TITLE_SEPARATOR) -> str:
    """The title both the window and the drawn title bar show (#1146).

    One formatting point, so the two cannot disagree: they disagreeing is how a
    screenshot ends up matching neither the Help > Version report nor the
    running build.
    """
    return f"{app_name} {separator} {identity.label}"


def _run_git(args: list[str], cwd: Path) -> str | None:
    """Return stripped stdout of ``git args``, or None when git cannot answer.

    Failures are indistinguishable to the caller on purpose: a missing git, a
    directory that is not a checkout and a repository with no commits all mean
    the same thing here -- there is nothing to display.
    """
    try:
        git = shutil.which("git")
        if git is None:
            return None
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=True,
            cwd=cwd,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip()


def git_checkout(root: Path | None = None) -> GitCheckout:
    """Describe the checkout fpdb runs from, if any.

    ``root`` defaults to this module's directory so that launching fpdb from
    inside an unrelated repository reports fpdb's own commit, matching how
    ``fpdb.pyw`` anchors its ``git describe``. A frozen build ships no
    repository, so git is not even attempted -- spawning a subprocess that can
    only fail would cost startup time and, on Windows, flash a console window.
    """
    if getattr(sys, "frozen", False):
        return GitCheckout(is_repository=False)

    cwd = root if root is not None else Path(__file__).resolve().parent
    commit = _run_git(["rev-parse", "--short", "HEAD"], cwd)
    if not commit:
        return GitCheckout(is_repository=False)

    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd) or UNKNOWN
    # A detached HEAD answers "HEAD", which is not a branch name a reader can
    # use; say so explicitly instead of showing the placeholder.
    if branch == "HEAD":
        branch = "detached HEAD"
    # --porcelain prints one line per modified path and nothing at all on a
    # clean tree, so emptiness is the test. `git describe --dirty` was not used:
    # it ignores untracked files, which is exactly what a user "just editing one
    # file" tends to have.
    status = _run_git(["status", "--porcelain"], cwd)
    dirty = None if status is None else bool(status)
    return GitCheckout(is_repository=True, commit=commit, branch=branch, dirty=dirty)


def _module_version(module_name: str, attribute: str = "__version__") -> str:
    """Report ``module.attribute``, or why it is not available.

    Optional and platform-specific dependencies must not be able to break the
    tab, so an import failure becomes a displayed value rather than a traceback.
    """
    try:
        module = import_module(module_name)
    except Exception:  # noqa: BLE001 - any import problem is "not available" here
        return "not installed"
    value = getattr(module, attribute, None)
    return str(value) if value else UNKNOWN


def _qt_versions() -> dict[str, str]:
    """Both Qt numbers: the PySide6 binding and the Qt runtime underneath it.

    They are reported separately because they drift apart -- a wheel pinning
    PySide6 6.8.1 can still load a different Qt at runtime, and widget bugs
    usually belong to the Qt side.
    """
    try:
        from PySide6 import __version__ as pyside_version
        from PySide6.QtCore import qVersion
    except Exception:  # noqa: BLE001 - a headless/misbuilt install must still render
        return {"PySide6": "not installed", "Qt": "not installed"}
    try:
        qt_runtime = qVersion()
    except Exception:  # noqa: BLE001
        qt_runtime = UNKNOWN
    return {"PySide6": str(pyside_version), "Qt": str(qt_runtime)}


def runtime_environment() -> dict[str, str]:
    """The interpreter, libraries and OS the session is actually running on."""
    import sqlite3

    environment = {
        "Python": platform.python_version(),
        "Python implementation": platform.python_implementation(),
        "Python executable": sys.executable or UNKNOWN,
    }
    environment.update(_qt_versions())
    environment["SQLite"] = sqlite3.sqlite_version
    environment["NumPy"] = _module_version("numpy")
    environment["pandas"] = _module_version("pandas")
    environment["OS"] = f"{platform.system()} {platform.release()}".strip() or UNKNOWN
    environment["Platform"] = platform.platform()
    environment["Architecture"] = platform.machine() or UNKNOWN
    return environment


def database_status(db: object | None) -> str:
    """Summarise the live database connection as "<backend> — <state>".

    Takes the database object rather than reaching for a global so the failure
    modes stay explicit: no object at all (the tab opened before
    ``load_profile``), an object whose backend cannot be named, and a connected
    or disconnected one are four distinct answers, and each is more useful to a
    bug report than a bare "unknown".
    """
    if db is None:
        return "not connected"

    backend = UNKNOWN
    getter = getattr(db, "get_backend_name", None)
    if callable(getter):
        try:
            backend = str(getter())
        except Exception:  # noqa: BLE001 - an unrecognised backend must not break the tab
            backend = UNKNOWN

    connected = getattr(db, "is_connected", None)
    if callable(connected):
        try:
            state = "connected" if connected() else "disconnected"
        except Exception:  # noqa: BLE001
            state = UNKNOWN
    else:
        state = UNKNOWN

    return f"{backend} — {state}"


def collect_report(version: str, config_file: str | None = None, db: object | None = None) -> VersionReport:
    """Assemble the whole report the Version tab renders.

    ``version`` is passed in rather than recomputed: ``fpdb.pyw`` already
    resolves it at import time (``git describe`` in a checkout, the packaged
    version when frozen), and duplicating that logic is how the two displays
    would drift apart.
    """
    return collect_report_from_snapshot(version, config_file, database_status(db))


def collect_report_from_snapshot(version: str, config_file: str | None, database: str) -> VersionReport:
    """Collect slow facts using only immutable values from the connection owner."""
    return VersionReport(
        version=version,
        packaging=detect_packaging(),
        git=git_checkout(),
        runtime=runtime_environment(),
        config_file=config_file or UNKNOWN,
        database=database,
        provenance=read_build_provenance(),
    )
