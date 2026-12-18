"""The provenance a packaged build carries about itself (#1146).

A frozen build has no repository to ask, so until now it could only say
"packaged" -- the one answer a bug report cannot use. The packaging embeds what
it knows as a module of constants, and ``version_info`` reads it at startup.

These cases pin both halves and the seam between them: the writer's output
imports and says the right thing, the reader refuses anything malformed, and a
build with no embedded provenance keeps the honest "packaged" answer it had
before, so an older bundle is never mislabelled as a release.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy import version_info
from tools.write_build_provenance import build_provenance, describe, render, short_commit, write

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / "tools" / "write_build_provenance.py"


def _load(path: Path, module_name: str = "build_provenance_probe") -> dict:
    """Import a generated module from ``path``, wherever the writer put it."""
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return dict(module.BUILD_PROVENANCE)


def test_the_writer_states_what_it_knows_and_nothing_it_guesses() -> None:
    provenance = build_provenance(
        described="v3.11.1-4-g574e7de",
        packaging="pyinstaller",
        built_at="2026-12-18T00:00:00Z",
    )

    assert provenance == {
        "describe": "v3.11.1-4-g574e7de",
        "commit": "574e7de",
        "packaging": "PyInstaller",
        "built_at": "2026-12-18T00:00:00Z",
    }


@pytest.mark.parametrize(
    ("described", "commit"),
    [
        ("v3.11.1-4-g574e7de", "574e7de"),
        ("v3.11.1-4-g574e7de-dirty", "574e7de"),
        ("v3.12.0-rc1-12-gabcdef0", "abcdef0"),
        ("574e7de", "574e7de"),  # no reachable tag: the commit is the version
        ("v3.11.1", ""),  # a tag names no commit, because the tag is what was built
    ],
)
def test_the_commit_is_read_from_the_describe_string(described: str, commit: str) -> None:
    assert short_commit(described) == commit


def test_the_generated_module_imports_and_reads_back(tmp_path: Path) -> None:
    path = write(
        tmp_path / "build_provenance.py",
        build_provenance(described="v3.11.1", packaging="pyoxidizer", built_at="2026-12-18T00:00:00Z"),
    )

    assert _load(path) == {
        "describe": "v3.11.1",
        "commit": "",
        "packaging": "PyOxidizer",
        "built_at": "2026-12-18T00:00:00Z",
    }


def test_the_command_line_writes_the_module_where_the_packaging_asks(tmp_path: Path) -> None:
    """The entry point CI runs, exercised as CI runs it."""
    output = tmp_path / "nested" / "build_provenance.py"

    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    completed = subprocess.run(  # nosec B603 - fixed argv, no shell
        [
            sys.executable,
            str(TOOL),
            "--packaging",
            "pyinstaller",
            "--describe",
            "v3.11.1-4-g574e7de",
            "--commit",
            "574e7de",
            "--built-at",
            "2026-12-18T00:00:00Z",
            f"--output={output}",
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        check=True,
    )

    assert output.is_file(), completed.stdout + completed.stderr
    assert _load(output)["describe"] == "v3.11.1-4-g574e7de"


def test_a_checkout_without_git_writes_nothing_rather_than_lying(tmp_path: Path) -> None:
    """A source archive still builds; it simply ships without provenance."""
    output = tmp_path / "build_provenance.py"

    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    completed = subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, str(TOOL), "--root", str(tmp_path), f"--output={output}"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        check=True,
    )

    assert not output.exists()
    assert "no embedded provenance" in completed.stderr


def test_a_directory_that_is_not_a_checkout_describes_nothing(tmp_path: Path) -> None:
    """The writer reads a describe string or nothing -- never an error to handle."""
    assert describe(tmp_path) == ""


def test_a_packaged_build_reads_the_tag_it_was_cut_from(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(version_info, "read_build_provenance", lambda: {"describe": "v3.11.1"})

    identity = version_info.identify_build("3.11.1", frozen=True)

    assert identity.channel == version_info.CHANNEL_RELEASE
    assert identity.label == "3.11.1"


def test_a_packaged_build_cut_from_a_branch_names_its_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        version_info,
        "read_build_provenance",
        lambda: {"describe": "v3.11.1-4-g574e7de", "packaging": "PyInstaller"},
    )

    identity = version_info.identify_build("3.11.1", frozen=True)

    assert identity.channel == version_info.CHANNEL_DEVELOPMENT
    assert identity.label == "3.11.1 DEV (574e7de)"


def test_a_packaged_build_without_provenance_still_says_packaged() -> None:
    """An older bundle, or one built where git could not answer, claims nothing more."""
    identity = version_info.identify_build("3.11.1", frozen=True, provenance={})

    assert identity.channel == version_info.CHANNEL_PACKAGED
    assert identity.label == "3.11.1 PACKAGED"


def test_provenance_naming_only_a_commit_falls_back_to_the_package_version() -> None:
    identity = version_info.identify_build("3.11.1", frozen=True, provenance={"describe": "574e7de"})

    assert identity.channel == version_info.CHANNEL_PACKAGED
    assert identity.version == "3.11.1"


def test_the_reader_refuses_a_module_it_cannot_trust(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A generated file edited by hand must not become a claim the build cannot back."""
    module = tmp_path / "build_provenance_probe_broken.py"
    module.write_text("BUILD_PROVENANCE = ['not', 'a', 'mapping']\n", encoding="utf-8")
    monkeypatch.setattr(version_info, "BUILD_PROVENANCE_MODULE", "build_provenance_probe_broken")

    assert not version_info.read_build_provenance()


def test_the_reader_answers_empty_when_the_module_is_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(version_info, "BUILD_PROVENANCE_MODULE", "no_such_generated_module")

    assert not version_info.read_build_provenance()


def test_the_rendered_module_states_that_it_is_generated() -> None:
    """The file is not tracked, so its own header must say where it came from."""
    source = render({"describe": "v3.11.1", "commit": "", "packaging": "PyInstaller", "built_at": ""})

    assert source.startswith('"""The provenance this build was packaged from (#1146).')
    assert "tools/write_build_provenance.py" in source
    assert source.endswith("}\n")


def test_the_collected_report_carries_what_the_packaging_embedded(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Version tab reads the same provenance the title does."""
    monkeypatch.setattr(
        version_info, "read_build_provenance", lambda: {"describe": "v3.11.1", "packaging": "PyOxidizer"}
    )

    report = version_info.collect_report("3.11.1")

    assert report.provenance["describe"] == "v3.11.1"
