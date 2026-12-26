"""Exercise a live import and method identity at real QProcess boundaries."""

import pytest

from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hh_batch.contracts import BatchError
from tests.helpers.hh_synthetic import HOLDEM_HAND, STUD_HI_HAND
from tests.test_hh_batch_qt import (
    HAS_BUSINESS,
    assert_clean,
    import_hands,
    release,
    source_file,
    wait_done,
    wait_file,
)
from tests.test_hh_batch_qt import isolated_qt_jobs as _isolated_qt_jobs

isolated_qt_jobs = _isolated_qt_jobs

pytestmark = pytest.mark.qt


def test_c11_collision_leaves_an_independent_live_import_unchanged(tmp_path, qtbot, isolated_qt_jobs):
    original = Hand.addPlayer
    live = source_file(tmp_path, "live.txt", HOLDEM_HAND)
    control = import_hands(tmp_path, live)
    job, gate = isolated_qt_jobs(source_file(tmp_path), "double-collision")
    assert wait_file(qtbot, gate, "collision") is True
    assert import_hands(tmp_path, live) == control
    assert Hand.addPlayer is original
    release(gate)
    wait_done(qtbot, job)
    assert wait_file(qtbot, gate, "collision_detected") is True
    with pytest.raises(BatchError):
        job.result()
    assert_clean(job)
    assert import_hands(tmp_path, live) == control
    assert Hand.addPlayer is original


@pytest.mark.parametrize("outcome", ["failure", "cancel", "crash"])
def test_c12_method_identity_after_interruption_and_live_import(tmp_path, qtbot, isolated_qt_jobs, outcome):
    original = Hand.addPlayer
    live = source_file(tmp_path, "live.txt", HOLDEM_HAND)
    control = import_hands(tmp_path, live)
    source = source_file(tmp_path, "batch.txt", STUD_HI_HAND)
    mode, signal = {
        "failure": ("double-fail", "collecting"),
        "cancel": ("double-phase", "phase"),
        "crash": ("double-write", "writing"),
    }[outcome]
    job, gate = isolated_qt_jobs(source, mode, "scan" if outcome == "cancel" else None)
    wait_file(qtbot, gate, signal)
    assert Hand.addPlayer is original
    if outcome == "failure":
        release(gate)
    elif outcome == "cancel":
        job.cancel()
    else:
        job._process.kill()
    wait_done(qtbot, job)
    with pytest.raises(BatchError):
        job.result()
    assert Hand.addPlayer is original
    assert_clean(job)
    assert import_hands(tmp_path, live) == control
    assert Hand.addPlayer is original


@pytest.mark.skipif(not HAS_BUSINESS, reason="independent Wave 1 business modules not integrated")
@pytest.mark.parametrize("phase", ["transform", "reparse"])
def test_c12_method_identity_during_real_transformation_and_reparse(tmp_path, qtbot, isolated_qt_jobs, phase):
    original = Hand.addPlayer
    mode = "real-reparse" if phase == "reparse" else "real-phase"
    job, gate = isolated_qt_jobs(source_file(tmp_path), mode, phase)
    if phase == "reparse":
        assert wait_file(qtbot, gate, "reparsing") is True
    else:
        assert wait_file(qtbot, gate, "phase") == phase
    assert Hand.addPlayer is original
    release(gate)
    wait_done(qtbot, job)
    assert job.result().report.ready
    assert Hand.addPlayer is original
    assert_clean(job)
