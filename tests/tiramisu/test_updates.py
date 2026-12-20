"""What the launcher says of newer versions, and what it must not claim (#1361)."""

from __future__ import annotations

import json
import shutil
import subprocess  # nosec B404 - fixed argv, a repository made by the test
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest

from fpdb_3_legacy.tiramisu import installs, profiles, updates
from fpdb_3_legacy.update_check import DEVELOPMENT_URL, LATEST_RELEASE_URL
from fpdb_3_legacy.version_info import BuildIdentity

FIXTURE_AUTHOR = ("-c", "user.name=alice", "-c", "user.email=alice@example.test", "-c", "commit.gpgsign=false")
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
NOON = datetime(2026, 5, 4, 12, tzinfo=UTC)
TIP = "a" * 40


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(profiles.HOME_ENV, str(tmp_path / "launcher"))


class GitHub:
    """Answers like GitHub, and keeps what it was asked."""

    def __init__(self, release: Any = None, development: Any = None) -> None:
        page = f"{updates.RELEASES_PAGE}/tag/v3.12.0"
        self.answers = {
            LATEST_RELEASE_URL: release or {"tag_name": "v3.12.0", "html_url": page},
            DEVELOPMENT_URL: development or {"sha": TIP},
        }
        self.asked: list[str] = []

    def __call__(self, url: str, _timeout: float) -> Any:
        self.asked.append(url)
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _copy(version: str = "3.11.1", **options: Any) -> installs.Installation:
    channel = options.pop("channel", "release")
    identity = BuildIdentity(version, channel, options.pop("commit", ""), dirty=options.pop("dirty", False))
    return installs.Installation(Path("x"), installs.PACKAGED, Path("x/fpdb"), identity=identity, **options)


# -- asking ---------------------------------------------------------------------------------------------------


def test_two_fixed_addresses_are_asked_and_nothing_is_told() -> None:
    github = GitHub()

    known = updates.ask(reader=github, now=NOON)

    assert github.asked == [LATEST_RELEASE_URL, DEVELOPMENT_URL]
    assert (known.release, known.development, known.stale) == ("v3.12.0", TIP, False)
    assert updates.load() == known


def test_a_recent_answer_is_used_again() -> None:
    updates.ask(reader=GitHub(), now=NOON)
    again = GitHub()

    updates.ask(reader=again, now=NOON + timedelta(minutes=9))
    updates.ask(reader=again, now=NOON + timedelta(hours=23), automatic=True)
    assert again.asked == []

    updates.ask(reader=again, now=NOON + timedelta(minutes=11))
    assert len(again.asked) == 2


@pytest.mark.parametrize(
    "failure",
    [OSError("offline"), TimeoutError(), HTTPError("u", 403, "rate limit exceeded", None, None), "<html>", {}, []],
    ids=["offline", "timeout", "rate-limit", "a page", "nothing", "a list"],
)
def test_without_an_answer_the_last_one_is_kept_and_called_old(failure: Any) -> None:
    updates.ask(reader=GitHub(), now=NOON)
    github = GitHub()
    github.answers = dict.fromkeys(github.answers, failure)

    known = updates.ask(reader=github, now=NOON + timedelta(days=2))

    assert (known.release, known.development, known.stale) == ("v3.12.0", TIP, True)
    assert updates.checked(known).startswith("GitHub did not answer. What it said on 2026-05-04")
    updates.ask(reader=(retry := GitHub()), now=NOON + timedelta(days=2, minutes=1))
    assert retry.asked, "a failure is not an answer to wait on"


def test_never_answered() -> None:
    known = updates.ask(reader=GitHub(release=OSError(), development=OSError()), now=NOON)

    assert updates.checked(known) == "GitHub has not answered yet."
    for kind in (installs.PACKAGED, installs.SOURCE):
        assert updates.compare(kind, _copy(), known).state == updates.NOT_KNOWN


def test_an_answer_cannot_send_the_user_elsewhere() -> None:
    release = {"tag_name": "v3.12.0", "html_url": "https://github.com.example.test/fpdb"}

    assert updates.ask(reader=GitHub(release=release), now=NOON).release_page == updates.RELEASES_PAGE


@pytest.mark.parametrize("text", ["", "[]", '{"release": 3}', '{"unknown": 1}', '{"release_at": null}'])
def test_a_damaged_cache_is_no_cache(text: str) -> None:
    updates.cache_file().parent.mkdir(parents=True)
    updates.cache_file().write_text(text, encoding="utf-8")

    assert updates.load() == updates.Upstream()


# -- releases -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("installed", "state"),
    [
        ("3.11.1", updates.BEHIND),
        ("3.12.0rc1", updates.BEHIND),
        ("3.12.0", updates.CURRENT),
        ("3.13.0", updates.AHEAD),
        ("unknown", updates.NOT_KNOWN),
    ],
)
def test_a_release_against_the_latest(installed: str, state: str) -> None:
    known = updates.Upstream(release="v3.12.0")

    finding = updates.compare(installs.PACKAGED, _copy(installed), known)

    assert finding.state == state
    assert "3.12.0" in finding.message


# -- development ----------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> str:
    command = ["git", *FIXTURE_AUTHOR, *args]
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    done = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True)  # nosec B603
    return done.stdout.strip()


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A repository with ``development`` two commits past ``base``, standing on ``base``."""
    root = tmp_path / "checkout"
    (root / "fpdb_3_legacy").mkdir(parents=True)
    (root / "fpdb_3_legacy" / "fpdb.pyw").write_text("", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nversion = "3.11.1"\n', encoding="utf-8")
    _git(root, "init", "-q", "-b", "development")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "mine")
    _git(root, "checkout", "-q", "development")
    for message in ("one", "two"):
        _git(root, "commit", "-q", "--allow-empty", "-m", message)
    _git(root, "checkout", "-q", "mine")
    return root


def _against(root: Path, tip: str) -> updates.Finding:
    found = installs.inspect(root)
    assert found is not None
    return updates.compare(installs.SOURCE, found, updates.Upstream(development=tip))


@needs_git
def test_a_checkout_against_the_tip(checkout: Path) -> None:
    tip = _git(checkout, "rev-parse", "development")

    assert _against(checkout, tip) == updates.Finding(
        updates.BEHIND, f"This copy is 2 commits behind development ({tip[:7]})."
    )
    _git(checkout, "commit", "-q", "--allow-empty", "-m", "mine")
    assert _against(checkout, tip).state == updates.DIVERGED
    _git(checkout, "checkout", "-q", "development")
    assert _against(checkout, tip).state == updates.CURRENT
    _git(checkout, "commit", "-q", "--allow-empty", "-m", "three")
    ahead = _against(checkout, tip)
    assert ahead.state == updates.AHEAD
    assert "1 commit ahead" in ahead.message


@needs_git
def test_a_tip_the_checkout_never_saw(checkout: Path) -> None:
    finding = _against(checkout, TIP)

    assert finding.state == updates.MISSING
    assert "git fetch" in finding.message
    assert "behind" not in finding.message, "it may also have commits of its own"


@needs_git
def test_a_checkout_with_cut_history_is_not_compared(checkout: Path, tmp_path: Path) -> None:
    _git(tmp_path, "clone", "-q", "--depth", "1", "-b", "mine", checkout.as_uri(), "shallow")

    assert _against(tmp_path / "shallow", TIP).state == updates.NOT_KNOWN


@needs_git
def test_uncommitted_changes_are_told(checkout: Path) -> None:
    (checkout / "pyproject.toml").write_text('[project]\nversion = "4"\n', encoding="utf-8")

    assert "not committed" in _against(checkout, _git(checkout, "rev-parse", "HEAD")).message


def test_a_zip_is_unknown_and_shows_the_tip() -> None:
    finding = updates.compare(installs.SOURCE, _copy(channel="source"), updates.Upstream(development=TIP))

    assert finding.state == updates.NOT_KNOWN
    assert TIP[:7] in finding.message


def test_a_packaged_development_build_knows_only_its_commit() -> None:
    at_tip, elsewhere = (
        updates.compare(installs.SOURCE, _copy(channel="development", commit=commit), updates.Upstream(development=TIP))
        for commit in (TIP[:7], "b" * 7)
    )

    assert at_tip.state == updates.CURRENT
    assert elsewhere.state == updates.NOT_KNOWN, "a different commit is not an older one"


def test_the_cache_holds_only_what_github_said() -> None:
    updates.ask(reader=GitHub(), now=NOON)

    saved = json.loads(updates.cache_file().read_text(encoding="utf-8"))

    assert set(saved) == {"release", "release_page", "release_at", "development", "development_at", "stale"}
