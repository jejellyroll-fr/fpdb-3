"""The native package probe uses a disposable bundle and propagates failures."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import frozen_probe_runner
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


@pytest.mark.parametrize("platform", [None, "xcb"])
def test_frozen_probe_qt_platform_is_explicit(tmp_path, monkeypatch, platform):
    bundle = tmp_path / "bundle"
    executable, _module = frozen_probe_runner.bundle_paths(bundle, "probe.py")
    executable.parent.mkdir(parents=True)
    executable.touch()
    (bundle / "_internal").mkdir()
    source = tmp_path / "probe.py"
    source.write_text("# synthetic probe", encoding="utf-8")
    if platform:
        monkeypatch.setenv("FPDB_FROZEN_PROBE_QPA", platform)
    else:
        monkeypatch.delenv("FPDB_FROZEN_PROBE_QPA", raising=False)

    def run(_command, **kwargs):
        env = kwargs["env"]
        assert env["QT_QPA_PLATFORM"] == (platform or "offscreen")
        Path(env["FPDB_HH_SMOKE_RESULT"]).write_text('{"status":"passed"}', encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(frozen_probe_runner.subprocess, "run", run)
    assert frozen_probe_runner.run_bundle(bundle, probe_source=source) == 0
    assert not (bundle / "_internal" / source.name).exists()
