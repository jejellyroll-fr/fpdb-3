"""Each packaged smoke launcher supplies its complete expected evidence."""

import sys

import pytest

from tools import frozen_probe_runner, hh_dialog_frozen_smoke, hh_sample_frozen_smoke, hh_samples_frozen_smoke


@pytest.mark.parametrize(
    "launcher,evidence",
    [
        (hh_dialog_frozen_smoke, {"status": "passed", "dialog_review": "passed", "reviewed_save": "passed"}),
        (hh_sample_frozen_smoke, {
            "status": "passed", "samples": "passed", "local_preview": "masked", "reset": "passed", "source": "unchanged",
        }),
        (hh_samples_frozen_smoke, {
            "status": "passed", "builtins": "validated_and_blocked", "local": "masked", "reset": "passed",
            "source": "unchanged",
        }),
    ],
)
def test_launcher_requires_complete_evidence(launcher, evidence, monkeypatch, tmp_path):
    calls = []

    def run_bundle(bundle, *, probe_source, expected_evidence):
        calls.append((bundle, probe_source, expected_evidence))
        return 17

    monkeypatch.setattr(frozen_probe_runner, "run_bundle", run_bundle)
    monkeypatch.setattr(sys, "argv", ["smoke", "--bundle", str(tmp_path)])
    assert launcher.main() == 17
    assert calls == [(tmp_path, launcher.Path(launcher.__file__), evidence)]
