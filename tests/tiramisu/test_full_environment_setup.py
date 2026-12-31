"""Opt-in integration test of the actual locked FPDB environment (#1472)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy.tiramisu import env_setup as setup


@pytest.mark.skipif(os.environ.get("FPDB_TEST_FULL_UV_SYNC") != "1", reason="requires full dependency downloads")
def test_full_locked_environment_in_disposable_checkout(tmp_path):
    """Install the real lockfile, verify repair, then check that a healthy environment is kept."""
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv is not installed")
    source = Path(__file__).resolve().parents[2]
    root = tmp_path / "FPDB source with spaces"
    root.mkdir()
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy2(source / name, root / name)
    shutil.copytree(source / "fpdb_3_legacy", root / "fpdb_3_legacy",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    lock = (root / "uv.lock").read_bytes()
    environment = root / ".venv"
    environment.mkdir()
    (environment / "broken-sentinel").write_text("incomplete", encoding="utf-8")
    plan = setup.plan_setup(root, sys.executable, uv)
    assert plan.state == "incomplete"
    assert setup.execute_setup(plan, confirmed=True)
    assert not (environment / "broken-sentinel").exists()
    assert (root / "uv.lock").read_bytes() == lock
    assert not setup.needs_recovery(root)
    python = setup._environment_python(environment)
    subprocess.run(  # nosec B603  # nosemgrep  # fixed isolated interpreter and code
        [str(python), "-I", "-c", "import PySide6, numpy, pandas, psycopg, pokereval"],
        cwd=root, check=True, capture_output=True,
    )
    assert not setup.execute_setup(setup.plan_setup(root, sys.executable, uv), confirmed=True)
    assert (root / "uv.lock").read_bytes() == lock
