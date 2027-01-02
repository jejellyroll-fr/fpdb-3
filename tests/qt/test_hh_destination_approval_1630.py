"""Changing the destination revokes approval at the operation boundary."""

import pytest

from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_changed_destination_requires_fresh_approval_for_save_and_package(qtbot, tmp_path, monkeypatch):
    import fpdb_3_legacy.hh_package_dialog as package_dialog

    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    first, second = tmp_path / "first", tmp_path / "second"
    dialog.destination.setText(str(first))
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready
    dialog.review_export.click()
    dialog.approve.setChecked(True)
    assert dialog.save.isEnabled()

    calls = []
    job = object()
    monkeypatch.setattr(QtBatchJob, "start_save", lambda preview, destination, **kw: calls.append(destination) or job)
    monkeypatch.setattr(dialog, "_watch", lambda *_args: None)

    def unexpected_package_dialog(*_args, **_kwargs):
        pytest.fail("package selection opened without fresh approval")

    monkeypatch.setattr(package_dialog, "PackageSelectionDialog", unexpected_package_dialog)
    dialog.destination.setText(str(second))
    assert not dialog.approve.isChecked() and not dialog.save.isEnabled()
    dialog._save()
    dialog._package()
    assert not calls and not first.exists() and not second.exists()

    dialog.approve.setChecked(True)
    dialog._save()
    assert calls == [second]
    assert not dialog.approve.isChecked()
    assert source.read_text(encoding="utf-8") == HORSE_TRANSCRIPT
