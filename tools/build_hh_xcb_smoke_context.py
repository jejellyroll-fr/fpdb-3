"""Prepare a filtered, revision-pinned Linux history smoke build context."""

import argparse
import io
import re
import shutil
import subprocess  # nosec B404
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = ("fpdb_3_legacy", "gfx", "icons", "fonts", "locale", "tools/pyinstaller_hooks")
EXCLUDED = re.compile(r"pt4|campaign|fixture|regression", re.IGNORECASE)
EXTRA_FILES = (
    "pyproject.toml", "uv.lock", "HUD_config.xml.example", "LICENSE", "README.md",
    "tools/install_ci_dependencies.py", "tools/hh_build_frozen_smoke.py",
    "tools/hh_wave3_frozen_smoke.py", "tools/frozen_probe_runner.py",
)


def build_context(output: Path, revision: str) -> str:
    if output.exists() and any(output.iterdir()):
        raise ValueError("Output must be an empty directory")
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("Git is required to build the smoke context")
    git = str(Path(git).resolve())
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", revision) or ".." in revision:
        raise ValueError("Invalid Git revision")
    commit = subprocess.check_output(  # noqa: S603  # nosec B603 B607 - executable is resolved above
        ["git", "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"], cwd=ROOT, executable=git, text=True,
    ).strip()
    raw = subprocess.check_output(  # noqa: S603  # nosec B603 B607 - executable is resolved above
        ["git", "ls-tree", "-r", "-z", "--name-only", commit, "--", *SOURCE_DIRS], cwd=ROOT, executable=git,
    )
    names = [name.decode() for name in raw.split(b"\0") if name]
    names = [name for name in names if not EXCLUDED.search(name)] + list(EXTRA_FILES)
    archive = subprocess.check_output(  # noqa: S603  # nosec B603 B607 - executable is resolved above
        ["git", "archive", commit, "--", *names], cwd=ROOT, executable=git,
    )
    output.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
        stream.extractall(output, filter="data")
    shutil.copyfile(ROOT / "tools" / "hh_xcb_smoke.Dockerfile", output / "Dockerfile")
    return commit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", default="HEAD")
    args = parser.parse_args()
    print(build_context(args.output, args.revision))


if __name__ == "__main__":
    main()
