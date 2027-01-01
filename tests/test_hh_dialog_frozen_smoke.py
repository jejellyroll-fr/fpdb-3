"""The packaged dialog probe also runs against the source application."""

import pytest

from tools.hh_dialog_frozen_smoke import ProbeJobError, _wait_job, exercise
from tools.hh_wave3_frozen_smoke import bundle_paths, run_bundle


@pytest.mark.qt
def test_dialog_probe_from_source(qapp, tmp_path):
    assert qapp is not None
    assert exercise(tmp_path) == {"status": "passed", "dialog_review": "passed", "reviewed_save": "passed"}


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_probe_reports_worker_reason():
    from PySide6.QtCore import QObject, QTimer, Signal

    class Job(QObject):
        finished = Signal()
        failed = Signal(str)

    job = Job()
    QTimer.singleShot(0, lambda: job.failed.emit("worker.bad_result"))
    with pytest.raises(ProbeJobError, match="worker.bad_result"):
        _wait_job(job)


def test_custom_probe_never_overwrites_existing_module(tmp_path):
    app = tmp_path / "fpdb.app"
    executable, module = bundle_paths(app)
    executable.parent.mkdir(parents=True)
    executable.touch()
    module.parent.mkdir(parents=True)
    probe = tmp_path / "hh_dialog_frozen_smoke.py"
    probe.write_text("probe", encoding="utf-8")
    existing = module.with_name(probe.name)
    existing.write_text("existing", encoding="utf-8")
    with pytest.raises(SystemExit):
        run_bundle(app, probe_source=probe)
    assert existing.read_text(encoding="utf-8") == "existing"
