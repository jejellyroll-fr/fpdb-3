"""Make-believe copies of fpdb for the launcher's tests: the right files, and a program that waits."""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: Writes where a real fpdb would, then waits for a file named ``stop`` beside its data.
FAKE_FPDB = """
import json, os, sys, time
from pathlib import Path
data = Path(os.environ.get("FPDB_DATA_DIR") or Path(os.environ["HOME"], ".fpdb"))
data.mkdir(parents=True, exist_ok=True)
(data / "written.json").write_text(json.dumps({
    "root": str(Path(__file__).resolve().parents[1]), "cwd": os.getcwd(), "argv": sys.argv[1:], "env": dict(os.environ),
}))
Path(os.environ["HOME"], "in-home.txt").write_text(str(data))
if (Path(__file__).parent / "crash").exists():
    print("broken on purpose")
    sys.exit(3)
end = time.monotonic() + 60
while not (data / "stop").exists() and time.monotonic() < end:
    time.sleep(0.02)
"""

STARTUP_PATHS = 'DATA_DIR_ENV = "FPDB_DATA_DIR"\n'


def make_package(folder: Path, *, data_dir: bool = True, skin: bool = True, describe: str = "") -> Path:
    """The ``fpdb_3_legacy`` folder of a copy, with the files the launcher reads."""
    package = folder / "fpdb_3_legacy"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('"""A copy."""\n\n__version__ = "3.11.1"\n', encoding="utf-8")
    (package / "fpdb.pyw").write_text(FAKE_FPDB, encoding="utf-8")
    (package / "legacy_launcher.py").write_text(FAKE_FPDB, encoding="utf-8")
    reader = 'os.environ.get("FPDB_REPLAY_SKIN")' if skin else "None"
    (package / "GuiReplayer.py").write_text(f"SKIN = {reader}\n", encoding="utf-8")
    if data_dir:
        (package / "startup_paths.py").write_text(STARTUP_PATHS, encoding="utf-8")
    if describe:
        provenance = f'BUILD_PROVENANCE = {{"describe": "{describe}", "packaging": "PyInstaller"}}\n'
        (package / "build_provenance.py").write_text(provenance, encoding="utf-8")
    return package


def make_environment(folder: Path, *, packages: bool = True, version: str = "3.12.4") -> Path:
    """A virtual environment whose Python is the one running the tests."""
    windows = sys.platform == "win32"
    python = folder / ("Scripts/python.exe" if windows else "bin/python")
    python.parent.mkdir(parents=True)
    if windows:
        python.write_bytes(b"")
    else:
        os.symlink(sys.executable, python)
    # The real home, as a real environment writes it: another one would lend the system's library.
    home = Path(os.path.realpath(sys.executable)).parent
    (folder / "pyvenv.cfg").write_text(f"home = {home}\nversion = {version}\n", encoding="utf-8")
    site = folder / ("Lib/site-packages" if windows else "lib/python3.12/site-packages")
    site.mkdir(parents=True)
    if packages:
        (site / "PySide6").mkdir()
    return python


def make_source(root: Path, *, environment: bool = True, **package) -> Path:
    """A source copy, as an unpacked development ZIP leaves it."""
    make_package(root, **package)
    (root / "pyproject.toml").write_text('[project]\nname = "fpdb-3"\nversion = "3.11.1"\n', encoding="utf-8")
    if environment:
        make_environment(root / ".venv")
    return root


def make_packaged(root: Path, *, name: str | None = None, **package) -> Path:
    """A PyInstaller folder; its program is a script that says it ran, and must not be run by a check."""
    make_package(root / "_internal", **package)
    program = root / (name or ("fpdb.exe" if sys.platform == "win32" else "fpdb"))
    program.write_text('#!/bin/sh\ntouch "$(dirname "$0")/it-was-run"\n', encoding="utf-8")
    program.chmod(0o755)
    return root
