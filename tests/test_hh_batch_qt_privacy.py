"""Check the real worker's public surfaces with distinct synthetic markers."""

import sys

import pytest

from fpdb_3_legacy.hh_batch import client
from tests.helpers.hh_isolation_double import MARKER
from tests.helpers.hh_synthetic import HAND_IDS, PLAYERS, STUD_HI_HAND, TOURNAMENT_ID
from tests.test_hh_batch_qt import (
    HAS_BUSINESS,
    assert_clean,
    release,
    wait_done,
    wait_file,
)
from tests.test_hh_batch_qt import isolated_qt_jobs as _isolated_qt_jobs

isolated_qt_jobs = _isolated_qt_jobs

pytestmark = pytest.mark.qt


@pytest.mark.skipif(not HAS_BUSINESS, reason="independent Wave 1 business modules not integrated")
def test_real_parser_failure_does_not_expose_any_synthetic_marker(
    tmp_path, qtbot, isolated_qt_jobs, monkeypatch, capfd, caplog
):
    markers = (
        "SyntheticPathMarker",
        "SyntheticFileMarker",
        "SyntheticPlayerMarker",
        "SyntheticTextMarker",
        "999999999987654321",
        "888888888876543210",
        MARKER,
    )
    folder = tmp_path / markers[0]
    folder.mkdir()
    source = folder / (markers[1] + ".txt")
    text = (
        STUD_HI_HAND.replace(PLAYERS[0], markers[2])
        .replace(PLAYERS[1], markers[3])
        .replace(HAND_IDS[0], markers[4])
        .replace(TOURNAMENT_ID, markers[5])
    )
    source.write_text(text, encoding="utf-8")
    frames = []
    feed = client.Session.feed

    def observe(session, data):
        frames.append(data)
        return feed(session, data)

    monkeypatch.setattr(client.Session, "feed", observe)
    job, gate = isolated_qt_jobs(source, "real-fail")
    assert wait_file(qtbot, gate, "collecting") is True
    release(gate)
    wait_done(qtbot, job)
    preview = job.result()
    assert not preview.report.ready
    public = b"".join(frames).decode("ascii") + repr(preview.report) + repr(job.poll()) + caplog.text
    public += "".join(capfd.readouterr()) + bytes(job._process.readAllStandardError().data()).decode()
    public += repr(job._session._final)
    for path in job._session.job.data.rglob("*"):
        if path.is_file():
            public += path.read_bytes().decode("utf-8", errors="replace")
    assert all(marker not in public for marker in markers)
    assert job._process.program() == sys.executable
    assert all(marker not in repr(job._process.arguments()) for marker in markers)
    assert_clean(job)
