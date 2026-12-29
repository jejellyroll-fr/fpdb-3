"""The Windows wrapper must produce an explicit result for windowed builds."""

import json
import sys
from types import SimpleNamespace

import pytest

from tools import windows_candidate_smoke


@pytest.mark.parametrize("exit_code, expected", [(0, "passed"), (1, "failed")])
def test_smoke_result_is_written(tmp_path, monkeypatch, exit_code, expected):
    result = tmp_path / "result.json"
    monkeypatch.setenv("FPDB_CANDIDATE_SMOKE_RESULT", str(result))
    monkeypatch.setitem(sys.modules, "frozen_smoke", SimpleNamespace(main=lambda: exit_code))
    assert windows_candidate_smoke.main() == (0 if expected == "passed" else 1)
    assert json.loads(result.read_text()) == {"status": expected}


def test_smoke_exception_does_not_publish_details(tmp_path, monkeypatch):
    result = tmp_path / "result.json"
    monkeypatch.setenv("FPDB_CANDIDATE_SMOKE_RESULT", str(result))

    def fail():
        raise RuntimeError("private path")

    monkeypatch.setitem(sys.modules, "frozen_smoke", SimpleNamespace(main=fail))
    assert windows_candidate_smoke.main() == 1
    assert json.loads(result.read_text()) == {"status": "failed"}
