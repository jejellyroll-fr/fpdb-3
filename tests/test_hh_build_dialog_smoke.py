"""Verify the disposable packaged dialog smoke orchestration."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import hh_build_dialog_smoke as smoke


@pytest.mark.parametrize(("platform", "failure"), [("linux", 0), ("darwin", 1), ("win32", 2)])
def test_build_once_and_stop_on_failed_probe(monkeypatch, platform, failure):
    calls = []

    def build_command(root, output):
        assert root == smoke.ROOT
        return ["build", str(output)]

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=7 if failure and len(calls) == failure + 1 else 0)

    monkeypatch.setattr(smoke, "build_command", build_command)
    monkeypatch.setattr(smoke, "sys", SimpleNamespace(platform=platform, executable="python"))
    monkeypatch.setattr(smoke.subprocess, "run", run)
    assert smoke.main() == (7 if failure else 0)
    output = Path(calls[0][0][1])
    assert not output.exists()
    assert calls[0][1]["check"]
    expected = ["tools.hh_samples_frozen_smoke", "tools.hh_dialog_frozen_smoke"]
    assert [call[0][2] for call in calls[1:]] == expected[:failure or 2]
    bundle = output / "dist" / ("fpdb.app" if platform == "darwin" else "fpdb")
    assert all(call[0][-2:] == ["--bundle", str(bundle)] for call in calls[1:])
