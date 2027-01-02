"""Verify packaged smoke reporting with disposable synthetic bundles."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import frozen_probe_runner as runner
from tools.hh_wave3_frozen_smoke import EXPECTED_EVIDENCE


@pytest.mark.parametrize("platform,executable", [("nt", "fpdb.exe"), ("posix", "fpdb")])
def test_native_bundle_paths(monkeypatch, tmp_path, platform, executable):
    monkeypatch.setattr(runner, "os", SimpleNamespace(name=platform))
    bundle = tmp_path / "bundle"
    assert runner.bundle_paths(bundle, "probe.py") == (bundle / executable, bundle / "_internal/probe.py")
    app = tmp_path / "fpdb.app"
    assert runner.bundle_paths(app, "probe.py") == (
        app / "Contents/MacOS/fpdb", app / "Contents/Frameworks/probe.py"
    )


@pytest.mark.parametrize("outcome", ["passed", "extra", "partial", "malformed", "oversized", "exit", "timeout"])
def test_probe_only_reports_complete_aggregate_evidence(tmp_path, monkeypatch, capsys, outcome):
    bundle = tmp_path / "bundle"
    executable, module = runner.bundle_paths(bundle, "probe.py")
    module.parent.mkdir(parents=True)
    executable.touch()
    source = tmp_path / "probe.py"
    source.write_text("# synthetic probe", encoding="utf-8")
    monkeypatch.setenv("FPDB_HH_SMOKE_OWNER", "private-marker")
    monkeypatch.setenv("PYTHONPATH", "private-marker")
    roots = []

    def run(command, **kwargs):
        root = Path(kwargs["cwd"])
        roots.append(root)
        assert command == [str(executable), "--run-module", "probe"]
        assert module.read_text(encoding="utf-8") == "# synthetic probe"
        assert "FPDB_HH_SMOKE_OWNER" not in kwargs["env"]
        assert "PYTHONPATH" not in kwargs["env"]
        assert kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        evidence = dict(EXPECTED_EVIDENCE)
        if outcome == "extra":
            evidence["private"] = "private-marker"
        elif outcome == "partial":
            evidence.pop("cleanup")
        payload = json.dumps(evidence).encode()
        if outcome == "malformed":
            payload = b"private-marker"
        elif outcome == "oversized":
            payload = b"private-marker" * 1000
        Path(kwargs["env"]["FPDB_HH_SMOKE_RESULT"]).write_bytes(payload)
        return SimpleNamespace(returncode=1 if outcome == "exit" else 0)

    monkeypatch.setattr(runner.subprocess, "run", run)
    result = runner.run_bundle(bundle, probe_source=source, expected_evidence=EXPECTED_EVIDENCE)
    output = capsys.readouterr().out
    assert result == (0 if outcome == "passed" else 1)
    assert "private-marker" not in output
    if outcome == "passed":
        assert json.loads(output) == EXPECTED_EVIDENCE
    assert not module.exists()
    assert roots and not roots[0].exists()
    assert source.is_file()
