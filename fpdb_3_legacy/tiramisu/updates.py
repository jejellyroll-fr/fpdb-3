"""Is there something newer than these two copies? Said, never installed (#1361).

Two anonymous requests go to GitHub, the ones fpdb's own check knows: the latest release,
and the revision at the tip of ``development``. Nothing about the copies is in them. What
the answers mean for a checkout is worked out here, from the history git already has.

Two different revisions say nothing about which is newer, and a date says less. When the
history does not settle it the answer is *unknown*.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fpdb_3_legacy.tiramisu.installs import PACKAGED, SOURCE, Installation, run_git
from fpdb_3_legacy.tiramisu.profiles import launcher_home

PROJECT_URL = "https://github.com/jejellyroll-fr/fpdb-3"
RELEASES_PAGE = f"{PROJECT_URL}/releases"
DEVELOPMENT_PAGE = f"{PROJECT_URL}/commits/development"

CURRENT = "current"
BEHIND = "behind"
AHEAD = "ahead"
DIVERGED = "diverged"
#: GitHub has commits the copy has not; whether the copy has its own is not known.
MISSING = "missing"
NOT_KNOWN = "unknown"

#: A second click within this time gets the answer of the first.
MANUAL_INTERVAL = timedelta(minutes=10)


@dataclass(frozen=True)
class Upstream:
    """What GitHub last said, and when. Empty until it has answered once."""

    release: str = ""
    release_page: str = RELEASES_PAGE
    release_at: str = ""
    development: str = ""
    development_at: str = ""
    #: Whether the last request went unanswered, so that what is here is older than it.
    stale: bool = False


@dataclass(frozen=True)
class Finding:
    """One copy against GitHub."""

    state: str
    message: str


def cache_file() -> Path:
    return launcher_home() / "updates.json"


def load() -> Upstream:
    """The last answers; none when the file is missing or damaged."""
    try:
        saved = json.loads(cache_file().read_text(encoding="utf-8"))
        known = Upstream(**saved)
    except (OSError, ValueError, TypeError):
        return Upstream()
    texts = (known.release, known.release_page, known.release_at, known.development, known.development_at)
    return known if all(isinstance(text, str) for text in texts) and isinstance(known.stale, bool) else Upstream()


def _save(known: Upstream) -> None:
    target = cache_file()
    draft = target.with_name(f"{target.name}.{uuid.uuid4().hex}")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        draft.write_text(json.dumps(asdict(known)), encoding="utf-8")
        os.replace(draft, target)
    except OSError:
        draft.unlink(missing_ok=True)  # the next check asks again: nothing is lost


def _recent(moment: str, now: datetime, within: timedelta) -> bool:
    try:
        then = datetime.fromisoformat(moment)
        return now - within < then <= now
    except (ValueError, TypeError):
        return False


def _official(page: Any) -> str:
    """A page of the project, or its list of releases: an answer cannot send the user elsewhere."""
    return page if isinstance(page, str) and page.startswith(f"{PROJECT_URL}/") else RELEASES_PAGE


def ask(
    *, automatic: bool = False, reader: Callable[[str, float], Any] | None = None, now: datetime | None = None
) -> Upstream:
    """Ask GitHub, or answer from the last time when that was recent. Blocks: for a worker thread.

    A question that goes unanswered keeps what was known, and says it is old.
    """
    # Imported when asked: it opens fpdb's log, which a launcher that stays offline never needs.
    from fpdb_3_legacy import update_check

    now = now or datetime.now(tz=UTC)
    known = load()
    within = update_check.CHECK_INTERVAL if automatic else MANUAL_INTERVAL
    if not known.stale and _recent(known.release_at, now, within) and _recent(known.development_at, now, within):
        return known
    options: dict[str, Any] = {} if reader is None else {"reader": reader}
    release = update_check.fetch_release(**options)
    development = update_check.fetch_development_revision(**options)
    changes: dict[str, Any] = {"stale": release is None or development is None}
    if release is not None:
        page = _official(release.get("html_url"))
        changes |= {"release": str(release["tag_name"]), "release_page": page, "release_at": now.isoformat()}
    if development is not None:
        changes |= {"development": development, "development_at": now.isoformat()}
    answer = Upstream(**{**asdict(known), **changes})
    _save(answer)
    return answer


# -- what it means for a copy ----------------------------------------------------------------------------------


def compare_release(found: Installation, known: Upstream) -> Finding:
    """A copy against the latest release, with the ordering of fpdb's own check."""
    from fpdb_3_legacy.update_check import is_newer, parse_version

    if not known.release:
        return Finding(NOT_KNOWN, "The latest release is not known: GitHub has not answered yet.")
    available, installed = known.release.removeprefix("v"), found.identity.version
    if parse_version(available) is None or parse_version(installed) is None:
        return Finding(NOT_KNOWN, f"The latest release is {available}. This copy does not say which one it is.")
    if is_newer(available, installed):
        return Finding(BEHIND, f"Release {available} is out. This copy is {installed}.")
    if is_newer(installed, available):
        return Finding(AHEAD, f"This copy, {installed}, is later than the latest release, {available}.")
    return Finding(CURRENT, f"This copy is at the latest release, {available}.")


def _commits(number: int) -> str:
    return f"{number} commit" if number == 1 else f"{number} commits"


def _compare_history(root: Path, tip: str) -> Finding:
    """A checkout against the tip, from the commits it already has."""
    short = tip[:7]
    if run_git(root, "rev-parse", "--is-shallow-repository") != "false":
        return Finding(NOT_KNOWN, f"development is at {short}. This checkout has too little history to compare.")
    if run_git(root, "cat-file", "-e", f"{tip}^{{commit}}") is None:
        return Finding(
            MISSING, f"development is at {short}, which this copy does not have. “git fetch” there tells how far it is."
        )
    counted = run_git(root, "rev-list", "--left-right", "--count", f"HEAD...{tip}", "--")
    try:
        own, upstream = (int(number) for number in (counted or "").split())
    except ValueError:
        return Finding(NOT_KNOWN, f"development is at {short}. git could not compare this copy with it.")
    if own and upstream:
        return Finding(
            DIVERGED,
            f"This copy and development ({short}) have parted: {_commits(own)} here, {_commits(upstream)} there.",
        )
    if upstream:
        return Finding(BEHIND, f"This copy is {_commits(upstream)} behind development ({short}).")
    return Finding(AHEAD, f"This copy is {_commits(own)} ahead of development ({short}).")


def compare_development(found: Installation, known: Upstream) -> Finding:
    """A copy against the tip of ``development``."""
    if not known.development:
        return Finding(NOT_KNOWN, "The development branch is not known: GitHub has not answered yet.")
    short = known.development[:7]
    commit = found.revision or found.identity.commit
    if commit and known.development.startswith(commit):
        finding = Finding(CURRENT, f"This copy is at the tip of development ({short}).")
    elif found.git_checkout:
        finding = _compare_history(found.root, known.development)
    elif commit:
        finding = Finding(
            NOT_KNOWN, f"development is at {short}, this copy at {commit[:7]}: only git could order them."
        )
    else:
        finding = Finding(NOT_KNOWN, f"development is at {short}. This copy does not say which commit it is.")
    if found.identity.dirty:
        return Finding(finding.state, f"{finding.message} It also has changes that are not committed.")
    return finding


def compare(slot_kind: str, found: Installation, known: Upstream) -> Finding:
    """A release against releases, a development copy against ``development``."""
    if slot_kind == PACKAGED and found.kind != SOURCE:
        return compare_release(found, known)
    return compare_development(found, known)


def checked(known: Upstream) -> str:
    """When GitHub last answered, in the user's time."""
    moments = [moment for moment in (known.release_at, known.development_at) if moment]
    if not moments:
        return "GitHub has not answered yet."
    try:
        when = datetime.fromisoformat(min(moments)).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return "GitHub has not answered yet."
    return f"GitHub did not answer. What it said on {when}:" if known.stale else f"GitHub, on {when}:"
