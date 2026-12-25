"""The window on the real worker process, with no double (#1626, #1630)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from helpers import hh_synthetic as synthetic
from PySide6.QtCore import Qt

from fpdb_3_legacy.hh_batch_dialog import HandHistoryAnonymizerDialog

pytestmark = pytest.mark.qt

_WAIT_MS = 60_000


def _source(tmp_path: Path, copies: int = 1) -> Path:
    folder = tmp_path / "in"
    folder.mkdir()
    text = synthetic.HORSE_TRANSCRIPT * copies
    (folder / synthetic.HORSE_FILENAME).write_text(text, encoding="utf-8")
    return folder / synthetic.HORSE_FILENAME


def _dialog(qtbot, source: Path) -> HandHistoryAnonymizerDialog:
    dialog = HandHistoryAnonymizerDialog(None)
    qtbot.addWidget(dialog)
    dialog.add_sources([source])
    qtbot.waitUntil(lambda: bool(dialog.items) and not dialog.timer.isActive(), timeout=_WAIT_MS)
    dialog.destination_edit.setText(str(source.parent.parent / "saved"))
    return dialog


def test_preview_save_and_reread(qtbot, tmp_path: Path) -> None:
    source = _source(tmp_path)
    original = source.read_bytes()
    dialog = _dialog(qtbot, source)
    try:
        dialog.start_preview()
        qtbot.waitUntil(lambda: dialog.preview is not None and not dialog.busy, timeout=_WAIT_MS)
        assert dialog.preview.report.ready
        # The approval is reachable without scrolling, at the smallest supported height.
        dialog.resize(1280, 720)
        dialog.show()
        dialog.tabs.setCurrentIndex(2)
        qtbot.waitUntil(lambda: dialog.approve_check.isVisible(), timeout=_WAIT_MS)  # pylint: disable=unnecessary-lambda
        assert not dialog.approve_check.visibleRegion().isEmpty()

        dialog.approve_check.setChecked(True)
        dialog.save_copies()
        qtbot.waitUntil(lambda: not dialog.busy, timeout=_WAIT_MS)
    finally:
        dialog.shutdown()

    (saved,) = (tmp_path / "saved").iterdir()
    text = saved.read_text(encoding="utf-8")
    assert text.count("PokerStars Hand #") == 3
    assert not any(name in text for name in synthetic.PLAYERS)
    assert source.read_bytes() == original


def test_package_of_one_hand_from_the_window(qtbot, tmp_path: Path) -> None:
    dialog = _dialog(qtbot, _source(tmp_path))
    try:
        dialog.start_preview()
        qtbot.waitUntil(lambda: dialog.preview is not None and not dialog.busy, timeout=_WAIT_MS)
        dialog.approve_check.setChecked(True)
        node = dialog.hand_tree.topLevelItem(0)
        node.setExpanded(True)  # the hands are listed when the file is opened
        node.child(1).setCheckState(0, Qt.CheckState.Checked)
        assert [selection.hand_ordinals for selection in dialog.selections()] == [(2,)]
        dialog._package_to(tmp_path / "package.zip")
        qtbot.waitUntil(lambda: dialog.package_result is not None and not dialog.busy, timeout=_WAIT_MS)
    finally:
        dialog.shutdown()

    with zipfile.ZipFile(tmp_path / "package.zip") as archive:
        assert archive.testzip() is None
        (hands,) = [name for name in archive.namelist() if name.startswith("hands/")]
        text = archive.read(hands).decode("utf-8")
    assert text.count("PokerStars Hand #") == 1
    assert "HORSE (Hold'em Limit)" in text


@pytest.mark.parametrize("stop", ["cancel", "shutdown"])
def test_stopping_a_running_preview_leaves_nothing(qtbot, tmp_path: Path, stop: str) -> None:
    dialog = _dialog(qtbot, _source(tmp_path))
    dialog.start_preview()
    assert dialog.busy
    job = dialog._job
    staging = job._session.job.path

    getattr(dialog, stop)()
    qtbot.waitUntil(lambda: not dialog.busy, timeout=_WAIT_MS)
    dialog.shutdown()

    assert dialog.preview is None
    assert not staging.exists()
