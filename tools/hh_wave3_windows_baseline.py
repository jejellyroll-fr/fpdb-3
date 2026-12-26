"""Reproduce the historical owner-death test in an isolated Windows checkout."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404  # fixed, direct subprocess dispatch
import sys
import tarfile
import tempfile
from pathlib import Path

from defusedxml import ElementTree as ET

BASELINE = "81f979dd86dd6f8665874a0e60d43e26cdb28663"
TEST = "tests/test_hh_batch_isolation.py::test_the_worker_leaves_when_its_owner_is_killed"


def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("This reproduction requires Windows")
    git = shutil.which("git")
    if git is None:
        raise SystemExit("Git is required for the historical reproduction")
    available = subprocess.run(  # nosec B603  # nosemgrep  # resolved Git executable and fixed arguments
        [git, "cat-file", "-e", BASELINE + "^{commit}"], check=False
    )
    if available.returncode:
        subprocess.run([git, "fetch", "--no-tags", "--depth=1", "origin", BASELINE], check=True)  # nosec B603  # nosemgrep
    with tempfile.TemporaryDirectory(prefix="fpdb-wave3-baseline-") as directory:
        root = Path(directory)
        archive = root / "baseline.tar"
        with archive.open("wb") as stream:
            subprocess.run([git, "archive", BASELINE], stdout=stream, check=True)  # nosec B603  # nosemgrep
        checkout = root / "checkout"
        checkout.mkdir()
        with tarfile.open(archive) as source:
            source.extractall(checkout, filter="data")
        for name in ("home", "data", "tmp"):
            (root / name).mkdir()
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.update(
            HOME=str(root / "home"),
            USERPROFILE=str(root / "home"),
            FPDB_DATA_DIR=str(root / "data"),
            APPDATA=str(root / "data"),
            LOCALAPPDATA=str(root / "data"),
            XDG_CONFIG_HOME=str(root / "data"),
            XDG_DATA_HOME=str(root / "data"),
            TMPDIR=str(root / "tmp"),
            TEMP=str(root / "tmp"),
            TMP=str(root / "tmp"),
            QT_QPA_PLATFORM="offscreen",
        )
        result = root / "result.xml"
        run = subprocess.run(  # nosec B603  # nosemgrep  # fixed interpreter and test identifier
            [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "--junitxml=" + str(result), TEST],
            cwd=checkout,
            env=env,
            capture_output=True,
            timeout=180,
            check=False,
        )
        if not result.is_file():
            raise SystemExit("Historical reproduction produced no test result")
        suite = ET.parse(result)
        cases = list(suite.iter("testcase"))
        if len(cases) != 1 or cases[0].find("error") is not None or cases[0].find("skipped") is not None:
            raise SystemExit("Historical reproduction did not execute exactly one test")
        failure = cases[0].find("failure")
        if run.returncode == 0 and failure is None:
            print("Historical Windows failure: NOT_REPRODUCED")
        elif run.returncode == 1 and failure is not None and "timed out" in (failure.text or ""):
            print("Historical Windows owner-death failure: REPRODUCED")
        else:
            raise SystemExit("Historical reproduction failed for an unrelated reason")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
