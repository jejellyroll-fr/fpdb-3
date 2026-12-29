"""Record the identity of a Windows x64 candidate for the #1751 audit."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import subprocess
from pathlib import Path


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def candidate_record(
    archive: Path, source_sha: str, lock: bytes, run_url: str, executable_version: str
) -> dict[str, str | None]:
    if not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        raise ValueError("Expected a full Git commit SHA")
    if not re.fullmatch(r"https://github\.com/[^/]+/[^/]+/actions/runs/[0-9]+", run_url):
        raise ValueError("Expected a GitHub Actions run URL")
    if not executable_version.strip():
        raise ValueError("An executable version is required")
    return {
        "source_sha": source_sha,
        "workflow_run": run_url,
        "packaging_mode": "PyInstaller onedir",
        "target": "Windows x64",
        "archive_sha256": file_sha256(archive),
        "uv_lock_sha256": hashlib.sha256(lock).hexdigest(),
        "executable_version": executable_version,
        "capture_windows_build": platform.version() if platform.system() == "Windows" else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--executable-version", required=True)
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    def git(*command: str) -> bytes:
        return subprocess.check_output(["git", "-C", str(args.checkout), *command])

    if git("rev-parse", "HEAD").decode().strip() != args.source_sha:
        parser.error("Checkout HEAD does not match the candidate SHA")
    lock = git("show", f"{args.source_sha}:uv.lock")
    record = candidate_record(args.archive, args.source_sha, lock, args.run_url, args.executable_version)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(record, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
