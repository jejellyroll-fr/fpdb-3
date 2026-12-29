"""Install a project's locked CI dependencies and its released poker-eval wheel.

CI should use the versioned wheel built by poker-eval's release workflow. The
project itself keeps its Git dependency for developer installs; excluding that
one package from uv export avoids cloning the repository in every CI job.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess  # nosec B404 - fixed argument lists below; no shell is used
import sys
import tempfile
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "jejellyroll-fr/poker-eval"
VERSION_TAG = re.compile(r"^v[0-9]+(?:\.[0-9]+){1,2}(?:[-+][A-Za-z0-9.]+)?$")
COMMIT_SHA = re.compile(r"^[0-9a-f]{40}$")
EXTRA_GROUPS = {"build", "test", "test-no-gui"}


def poker_eval_tag(pyproject: dict[str, Any]) -> str:
    ref = poker_eval_ref(pyproject)
    if not VERSION_TAG.fullmatch(ref):
        raise ValueError(f"pypoker-eval must use a version tag, got {ref!r}")
    return ref


def poker_eval_ref(pyproject: dict[str, Any]) -> str:
    specs = [spec for spec in pyproject["project"]["dependencies"] if spec.lower().startswith("pypoker-eval @ ")]
    if len(specs) != 1:
        raise ValueError("expected one direct pypoker-eval dependency in pyproject.toml")
    ref = specs[0].rsplit("@", 1)[1]
    if not (VERSION_TAG.fullmatch(ref) or COMMIT_SHA.fullmatch(ref)):
        raise ValueError(f"pypoker-eval must use a version tag or full commit SHA, got {ref!r}")
    if COMMIT_SHA.fullmatch(ref) and specs[0] != f"pypoker-eval @ git+https://github.com/{REPOSITORY}.git@{ref}":
        raise ValueError("pinned poker-eval must use the official repository")
    return ref


def build_pinned_wheel(ref: str, directory: Path) -> Path:
    """Build the exact pinned revision when no release wheel exists for it."""
    if not COMMIT_SHA.fullmatch(ref):
        raise ValueError("a full commit SHA is required to build poker-eval")
    git, uv = shutil.which("git"), shutil.which("uv")
    if not git or not uv:
        raise FileNotFoundError("git and uv are required to build the pinned poker-eval wheel")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fpdb-poker-eval-") as temporary:
        source = Path(temporary) / "source"
        wheels = Path(temporary) / "wheels"
        source.mkdir()
        # Fixed commands and repository URL, with a validated full SHA.
        commands = (
            [git, "init", "--quiet", str(source)],
            [git, "-C", str(source), "fetch", "--quiet", "--depth", "1",
             f"https://github.com/{REPOSITORY}.git", ref],
            [git, "-C", str(source), "checkout", "--quiet", "--detach", "FETCH_HEAD"],
        )
        for command in commands:
            subprocess.run(command, check=True)  # noqa: S603  # nosec B603  # nosemgrep
        actual = subprocess.check_output(  # noqa: S603  # nosec B603  # nosemgrep
            [git, "-C", str(source), "rev-parse", "HEAD"], text=True
        ).strip()
        if actual != ref:
            raise ValueError("poker-eval checkout does not match the pinned commit")
        # Avoid linking a wheel to the build host's OpenMP installation or CPU.
        build_env = os.environ.copy()
        build_env["CMAKE_ARGS"] = (
            build_env.get("CMAKE_ARGS", "") + " -DENABLE_OPENMP=OFF -DENABLE_NATIVE_ARCH=OFF"
        ).strip()
        if sys.platform == "darwin":
            build_env.setdefault("MACOSX_DEPLOYMENT_TARGET", "11.0")
        subprocess.run(  # noqa: S603  # nosec B603  # nosemgrep
            [uv, "build", "--wheel", "--python", sys.executable, "--out-dir", str(wheels), str(source)],
            check=True, env=build_env,
        )
        built = list(wheels.glob("pypoker_eval-*.whl"))
        if len(built) != 1:
            raise ValueError("expected exactly one wheel from the pinned poker-eval source")
        destination = directory / built[0].name
        if any(path != destination for path in directory.glob("pypoker_eval-*.whl")):
            raise ValueError("wheel directory contains another poker-eval wheel")
        shutil.copyfile(built[0], destination)
        return destination


def wheel_filename(tag: str, python_version: str, system: str, machine: str) -> str:
    version = tag.removeprefix("v")
    py_tag = "cp" + python_version.replace(".", "")
    arch = machine.lower()
    system = system.lower()

    if system == "linux" and arch in {"x86_64", "amd64"}:
        platform_tag = "manylinux_2_17_x86_64.manylinux2014_x86_64"
    elif system == "windows" and arch in {"x86_64", "amd64"}:
        platform_tag = "win_amd64"
    elif system == "darwin" and arch in {"arm64", "aarch64"}:
        platform_tag = "macosx_11_0_arm64"
    elif system == "darwin" and arch in {"x86_64", "amd64"}:
        platform_tag = "macosx_10_9_x86_64" if python_version == "3.11" else "macosx_10_13_x86_64"
    else:
        raise ValueError(f"no released poker-eval wheel for {system}/{machine}")

    return f"pypoker_eval-{version}-{py_tag}-{py_tag}-{platform_tag}.whl"


def release_asset(tag: str, filename: str) -> tuple[str, str]:
    if not VERSION_TAG.fullmatch(tag):
        raise ValueError(f"invalid pypoker-eval release tag {tag!r}")
    url = f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{tag}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "fpdb-ci-wheel-installer"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310 - fixed GitHub API URL
        release = json.load(response)

    assets = [asset for asset in release["assets"] if asset["name"] == filename]
    if len(assets) != 1:
        raise ValueError(f"release {tag} must contain exactly one {filename}")
    asset = assets[0]
    download_url = asset.get("browser_download_url")
    if not isinstance(download_url, str) or not download_url.startswith(
        "https://github.com/jejellyroll-fr/poker-eval/releases/download/"
    ):
        raise ValueError(f"release asset {filename} has an unexpected download URL")
    digest = asset.get("digest", "")
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        raise ValueError(f"release asset {filename} has no SHA-256 digest")
    return download_url, digest.removeprefix("sha256:")


def download_verified_wheel(tag: str, filename: str, destination: Path) -> Path:
    url, expected_digest = release_asset(tag, filename)
    if not url.startswith("https://github.com/jejellyroll-fr/poker-eval/releases/download/"):
        raise ValueError("refusing to download a wheel from an unexpected host")
    request = urllib.request.Request(url, headers={"User-Agent": "fpdb-ci-wheel-installer"})
    digest = hashlib.sha256()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(request, timeout=60) as response, destination.open("wb") as output:  # nosec B310 - URL host is verified above
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            output.write(chunk)
    actual_digest = digest.hexdigest()
    if actual_digest != expected_digest:
        destination.unlink(missing_ok=True)
        raise ValueError(f"SHA-256 mismatch for {filename}: expected {expected_digest}, got {actual_digest}")
    return destination


def interpreter_info() -> dict[str, str]:
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.check_output(  # nosemgrep  # noqa: S603  # nosec B603 - fixed Python code, no shell
        [
            sys.executable,
            "-c",
            "import json, platform, sys; "
            "print(json.dumps({'version': f'{sys.version_info.major}.{sys.version_info.minor}', "
            "'system': platform.system(), 'machine': platform.machine()}))",
        ],
        text=True,
    )
    return json.loads(result)


def install(extra: str | None) -> None:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        pyproject = tomllib.load(handle)

    if extra is not None and extra not in EXTRA_GROUPS:
        raise ValueError(f"unknown optional dependency group {extra!r}")

    interpreter = sys.executable
    uv = shutil.which("uv")
    if uv is None:
        raise FileNotFoundError("uv executable was not found on PATH")
    ref = poker_eval_ref(pyproject)

    with tempfile.TemporaryDirectory(prefix="fpdb-ci-deps-") as temporary:
        temp = Path(temporary)
        requirements = temp / "requirements.txt"
        export = [uv, "export", "--locked"]
        if extra == "build":
            export.extend(["--extra", "build"])
        elif extra == "test":
            export.extend(["--extra", "test"])
        elif extra == "test-no-gui":
            export.extend(["--extra", "test-no-gui"])
        export.extend(
            [
                "--no-emit-project",
                "--no-emit-package",
                "pypoker-eval",
                "--format",
                "requirements.txt",
                "--output-file",
                str(requirements),
            ]
        )
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        subprocess.run(  # nosemgrep  # noqa: S603  # nosec B603 - fixed argv, validated extra only
            export,
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        subprocess.run(
            [uv, "pip", "install", "--python", interpreter, "-r", str(requirements)], cwd=ROOT, check=True
        )  # nosemgrep  # noqa: S603  # nosec B603 - fixed argv
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        subprocess.run(
            [uv, "pip", "install", "--python", interpreter, "--no-deps", "-e", "."], cwd=ROOT, check=True
        )  # nosemgrep  # noqa: S603  # nosec B603 - fixed argv
        wheel = download_wheel(temp / "wheel")
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        subprocess.run(  # nosemgrep  # noqa: S603  # nosec B603 - fixed argv
            [uv, "pip", "install", "--python", interpreter, "--reinstall-package", "pypoker-eval", str(wheel)],
            cwd=ROOT, check=True,
        )
    smoke_test = (
        "import importlib.metadata as metadata, sys\n"
        "from fpdb_3_legacy.equity import load_poker_eval\n"
        "assert not sys.argv[1] or metadata.version('pypoker-eval') == sys.argv[1]\n"
        "assert load_poker_eval() is not None"
    )
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    subprocess.run(  # nosemgrep  # noqa: S603  # nosec B603 - fixed smoke test, no shell
        [sys.executable, "-c", smoke_test, ref.removeprefix("v") if VERSION_TAG.fullmatch(ref) else ""],
        cwd=ROOT,
        check=True,
    )


def download_wheel(directory: Path) -> Path:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        pyproject = tomllib.load(handle)
    tag = poker_eval_ref(pyproject)
    if COMMIT_SHA.fullmatch(tag):
        return build_pinned_wheel(tag, directory)
    target = interpreter_info()
    filename = wheel_filename(tag, target["version"], target["system"], target["machine"])
    return download_verified_wheel(tag, filename, directory / filename)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extra", help="pyproject optional dependency group to install")
    parser.add_argument("--download-wheel-dir", type=Path, help="prepare the pinned wheel without installing it")
    args = parser.parse_args()
    if args.download_wheel_dir is not None:
        if args.extra is not None:
            parser.error("--download-wheel-dir cannot be combined with install options")
        print(download_wheel(args.download_wheel_dir))
        return 0
    install(args.extra)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
