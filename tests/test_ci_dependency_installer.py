from __future__ import annotations

import hashlib

import pytest

from tools import install_ci_dependencies


@pytest.mark.parametrize(
    ("tag", "python", "system", "machine", "expected"),
    [
        (
            "v1.3.6",
            "3.11",
            "Linux",
            "x86_64",
            "pypoker_eval-1.3.6-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
        ),
        ("v1.3.6", "3.11", "Windows", "AMD64", "pypoker_eval-1.3.6-cp311-cp311-win_amd64.whl"),
        ("v1.3.6", "3.11", "Darwin", "arm64", "pypoker_eval-1.3.6-cp311-cp311-macosx_11_0_arm64.whl"),
        ("v1.3.6", "3.13", "Darwin", "x86_64", "pypoker_eval-1.3.6-cp313-cp313-macosx_10_13_x86_64.whl"),
    ],
)
def test_wheel_filename_covers_supported_ci_targets(tag, python, system, machine, expected) -> None:
    assert install_ci_dependencies.wheel_filename(tag, python, system, machine) == expected


def test_wheel_filename_fails_for_an_unpublished_target() -> None:
    with pytest.raises(ValueError, match="no released poker-eval wheel"):
        install_ci_dependencies.wheel_filename("v1.3.6", "3.11", "Linux", "aarch64")


def test_poker_eval_tag_comes_from_the_project_dependency() -> None:
    assert (
        install_ci_dependencies.poker_eval_tag(
            {"project": {"dependencies": ["requests>=2", "pypoker-eval @ git+https://example/poker-eval.git@v9.8.7"]}}
        )
        == "v9.8.7"
    )


def test_downloaded_wheel_is_checked_against_the_release_digest(monkeypatch, tmp_path) -> None:
    payload = b"versioned wheel bytes"
    expected = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(
        install_ci_dependencies,
        "release_asset",
        lambda tag, filename: (
            "https://github.com/jejellyroll-fr/poker-eval/releases/download/v1.3.6/wheel.whl",
            expected,
        ),
    )

    class Response:
        def __init__(self):
            self.read_once = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, _size):
            if self.read_once:
                return b""
            self.read_once = True
            return payload

    monkeypatch.setattr(install_ci_dependencies.urllib.request, "urlopen", lambda *_args, **_kwargs: Response())
    wheel = install_ci_dependencies.download_verified_wheel("v1.3.6", "wheel.whl", tmp_path / "wheel.whl")

    assert wheel.read_bytes() == payload


def test_release_asset_requires_github_digest(monkeypatch) -> None:
    release = {
        "assets": [
            {
                "name": "wheel.whl",
                "digest": None,
                "browser_download_url": "https://github.com/jejellyroll-fr/poker-eval/releases/download/v1.3.6/wheel.whl",
            }
        ]
    }

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def json(self):
            return release

    monkeypatch.setattr(install_ci_dependencies.urllib.request, "urlopen", lambda *_args, **_kwargs: Response())
    monkeypatch.setattr(install_ci_dependencies.json, "load", lambda _response: release)

    with pytest.raises(ValueError, match="no SHA-256 digest"):
        install_ci_dependencies.release_asset("v1.3.6", "wheel.whl")


def test_release_asset_rejects_an_unexpected_download_host(monkeypatch) -> None:
    release = {
        "assets": [
            {
                "name": "wheel.whl",
                "digest": "sha256:" + "a" * 64,
                "browser_download_url": "https://github.com.attacker.invalid/wheel",
            }
        ]
    }

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(install_ci_dependencies.urllib.request, "urlopen", lambda *_args, **_kwargs: Response())
    monkeypatch.setattr(install_ci_dependencies.json, "load", lambda _response: release)

    with pytest.raises(ValueError, match="unexpected download URL"):
        install_ci_dependencies.release_asset("v1.3.6", "wheel.whl")


def test_poker_eval_tag_rejects_unpinned_or_malformed_refs() -> None:
    for ref in ("main", "v1.2/evil", "v1.2;bad"):
        with pytest.raises(ValueError, match="version tag"):
            install_ci_dependencies.poker_eval_tag(
                {"project": {"dependencies": [f"pypoker-eval @ git+https://example/poker-eval.git@{ref}"]}}
            )


def test_poker_eval_ref_accepts_only_a_tag_or_full_commit() -> None:
    sha = "3824de2a2fb670a65bf29a560c20723cf24cb2bf"
    project = {"project": {"dependencies": [f"pypoker-eval @ git+https://github.com/jejellyroll-fr/poker-eval.git@{sha}"]}}
    assert install_ci_dependencies.poker_eval_ref(project) == sha
    with pytest.raises(ValueError, match="version tag"):
        install_ci_dependencies.poker_eval_tag(project)
    with pytest.raises(ValueError, match="full commit SHA"):
        install_ci_dependencies.build_pinned_wheel(sha[:12], install_ci_dependencies.ROOT)
    with pytest.raises(ValueError, match="official repository"):
        install_ci_dependencies.poker_eval_ref(
            {"project": {"dependencies": [f"pypoker-eval @ git+https://example/poker-eval.git@{sha}"]}}
        )


def test_pinned_wheel_rejects_a_mismatched_checkout(monkeypatch, tmp_path) -> None:
    sha = "a" * 40
    monkeypatch.setattr(install_ci_dependencies.shutil, "which", lambda name: name)
    monkeypatch.setattr(install_ci_dependencies.subprocess, "run", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(install_ci_dependencies.subprocess, "check_output", lambda *_args, **_kwargs: "b" * 40)
    with pytest.raises(ValueError, match="does not match"):
        install_ci_dependencies.build_pinned_wheel(sha, tmp_path)
    assert not list(tmp_path.glob("*.whl"))


def test_pyoxidizer_uses_the_prepared_local_wheel() -> None:
    config = (install_ci_dependencies.ROOT / "pyoxidizer.bzl").read_text(encoding="utf-8")
    assert '["--no-index", "--find-links", poker_eval_wheel_dir, "--no-deps", "pypoker-eval"]' in config


def test_ci_and_corpus_workflows_use_the_wheel_installer() -> None:
    root = install_ci_dependencies.ROOT
    workflows = [
        (root / ".github/workflows/ci.yml").read_text(),
        (root / ".github/workflows/corpus.yml").read_text(),
    ]

    assert all("tools/install_ci_dependencies.py --extra " in workflow for workflow in workflows)
    assert all('uv pip install --system -e ".[test]"' not in workflow for workflow in workflows)
    assert "tools/install_ci_dependencies.py --download-wheel-dir build/poker-eval-wheel" in workflows[0]
    pyoxidizer_job = workflows[0].split("  build-pyoxidizer:", 1)[1]
    assert "Install system dependencies (Linux)" in pyoxidizer_job
