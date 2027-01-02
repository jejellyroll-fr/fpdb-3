"""The native package probe uses a disposable bundle and propagates failures."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import hh_build_frozen_smoke as build


def test_native_build_uses_explicit_resources_and_hooks(tmp_path):
    root = tmp_path / "checkout with spaces"
    output = tmp_path / "isolated output"
    command = build.build_command(root, output)
    assert command[:3] == [sys.executable, "-m", "PyInstaller"]
    assert command[-1] == str(root / "fpdb_3_legacy" / "fpdb.pyw")
    resources = [command[i + 1] for i, arg in enumerate(command) if arg == "--add-data"]
    assert f"{root / 'HUD_config.xml.example'}{os.pathsep}." in resources
    assert f"{root / 'fpdb_3_legacy'}{os.pathsep}fpdb_3_legacy" in resources
    assert str(root / "tools" / "pyinstaller_hooks") in command
    assert str(output / "dist") in command


def test_probe_failure_propagates_and_removes_build(monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert kwargs["cwd"] == build.ROOT
        return SimpleNamespace(returncode=7 if "tools.hh_wave3_frozen_smoke" in command else 0)

    monkeypatch.setattr(build.subprocess, "run", run)
    assert build.main() == 7
    output = Path(calls[0][calls[0].index("--distpath") + 1]).parent
    assert not output.exists()
    assert calls[1][-2] == "--bundle"


def test_build_failure_never_runs_probe(monkeypatch):
    calls = []

    def fail(command, **_kwargs):
        calls.append(command)
        raise build.subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(build.subprocess, "run", fail)
    with pytest.raises(build.subprocess.CalledProcessError):
        build.main()
    assert len(calls) == 1
