"""A report a user can paste in public (#1364).

Built from a list of what may be in it, not by cleaning a text of what may not: a path, a
name or a password has no field to sit in. What a copy's files claim (a version, a commit)
is let through only when it looks like one. The logs are never in it: of what fpdb printed,
only the name of a Python error, and only one Python itself defines.
"""

from __future__ import annotations

import builtins
import platform
import re
from collections.abc import Mapping
from pathlib import Path

from fpdb_3_legacy import __version__
from fpdb_3_legacy.tiramisu import launch, profiles
from fpdb_3_legacy.tiramisu.installs import OK, PACKAGED, PROBLEM, SOURCE, Installation, first_settings
from fpdb_3_legacy.version_info import (
    CHANNEL_DEVELOPMENT,
    CHANNEL_PACKAGED,
    CHANNEL_PRERELEASE,
    CHANNEL_RELEASE,
    CHANNEL_SOURCE,
)

_VERSION = re.compile(r"\d{1,4}(\.\d{1,4}){1,3}([-.]?(a|alpha|b|beta|rc|dev)[-.]?\d{0,4})?")
_COMMIT = re.compile(r"[0-9a-f]{7,40}")
_CHANNELS = frozenset({CHANNEL_RELEASE, CHANNEL_PRERELEASE, CHANNEL_DEVELOPMENT, CHANNEL_PACKAGED, CHANNEL_SOURCE})
_KINDS = {PACKAGED: "packaged build", SOURCE: "source copy"}
_ERROR_LINE = re.compile(r"^([A-Za-z_]\w*)(?::|$)", re.MULTILINE)
_LOG_TAIL_BYTES = 64_000

YES_NO = {True: "yes", False: "no", None: "unknown"}


def _pick(value: str, pattern: re.Pattern[str]) -> str:
    return value if pattern.fullmatch(value) else "unknown"


def error_name(log: Path) -> str:
    """The last Python error a log names, when it is one of Python's own; else ""."""
    try:
        with open(log, "rb") as printed:
            printed.seek(0, 2)
            printed.seek(max(0, printed.tell() - _LOG_TAIL_BYTES))
            text = printed.read().decode("utf-8", "replace")
    except OSError:
        return ""
    for name in reversed(_ERROR_LINE.findall(text)):
        known = getattr(builtins, name, None)
        if isinstance(known, type) and issubclass(known, Exception):
            return name
    return ""


def _copy_lines(found: Installation) -> list[str]:
    identity = found.identity
    lines = [
        f"kind: {_KINDS.get(found.kind, 'not found')}",
        f"version: {_pick(identity.version, _VERSION)}",
        f"channel: {identity.channel if identity.channel in _CHANNELS else 'unknown'}",
        f"commit: {_pick(identity.commit or '', _COMMIT)}{', with uncommitted changes' if identity.dirty else ''}",
        f"can use a test profile: {YES_NO[found.capabilities.data_dir]}",
        f"can draw table skins: {YES_NO[found.capabilities.replay_skin]}",
    ]
    if found.kind == SOURCE:
        lines.append(f"Python: {'found' if found.interpreter is not None else 'not found'}")
    # These sentences are the launcher's own, written in ``installs``; they quote no file.
    lines += [
        f"{'problem' if check.state == PROBLEM else 'unknown'}: {check.message} {check.repair}".rstrip()
        for check in found.checks
        if check.state != OK
    ]
    return lines


def _launch_lines(instance: launch.Instance | None, now: float) -> list[str]:
    if instance is None:
        return ["last start: none since the launcher opened"]
    state, code = instance.state(now), instance.exit_code
    own = instance.plan.profile
    lines = [
        f"last start: {state}" + (f", exit code {code}" if code is not None else ""),
        f"data: {'normal fpdb data' if own is None else 'test profile'}",
    ]
    if own is not None:
        example = first_settings(instance.plan.installation)
        lines.append(f"profile isolated: {'no' if profiles.escapes(own, example) else 'yes'}")
    if state == launch.FAILED:
        lines.append(f"Python error: {error_name(instance.plan.log) or 'none recognised'}")
    return lines


def build(copies: Mapping[str, Installation | None], starter: launch.Starter) -> str:
    """The report, as text. It reads nothing but the folders already checked, and sends nothing."""
    lines = [
        "fpdb Tiramisu launcher report",
        "It holds no path, name, hand, setting or log.",
        "",
        f"launcher: fpdb {_pick(__version__, _VERSION)}",
        f"system: {platform.system()} {platform.release()}, {platform.machine()}",
        f"Python: {platform.python_version()}",
    ]
    for slot, found in copies.items():
        about = ["not chosen"] if found is None else _copy_lines(found)
        lines += ["", f"[{slot}]", *about, *_launch_lines(starter.instances.get(slot), starter.now())]
    return "\n".join(lines) + "\n"
