"""Additional privacy and export checks for the compact hand review."""

import gettext
import io
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.hh_batch.contracts import BatchReport, FileResult, FileState, PreviewResult, Profile
from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def ready_preview(profile=Profile.CONTRIBUTOR):
    return PreviewResult(BatchReport(profile, (FileResult(1, FileState.VALIDATED, "history.txt", 1),)))


def test_rejected_preview_can_be_rebuilt(qtbot):
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.inputs.addItem("history.txt")
    preview = ready_preview()
    dialog._preview = replace(preview, report=replace(preview.report, cancelled=True))
    dialog._update_controls()
    assert not dialog.review.isHidden() and dialog.review.isEnabled()
    assert dialog.review.text() == "Refresh preview"
    assert not dialog.review_export.isEnabled()


def test_long_filename_keeps_footer_reachable(qtbot, tmp_path):
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    path = tmp_path / ("long-history-name-" * 10 + ".txt")
    dialog._add_input(str(path))
    dialog.resize(640, 580)
    dialog.show()
    qtbot.wait(30)
    assert dialog.inputs.item(0).toolTip() == str(path)
    assert dialog.rect().contains(dialog.review.mapTo(dialog, dialog.review.rect().bottomRight()))


def test_cancelled_completion_cannot_authorize_review(qtbot):
    class Job(QObject):
        progressed = Signal()
        finished = Signal()
        failed = Signal(str)

        def result(self):
            return ready_preview()

        def cancel(self):
            pass

        def close(self):
            pass

    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    job = Job()
    dialog._watch(job, "preview")
    dialog._cancel()
    job.finished.emit()
    assert dialog._preview is None
    assert not dialog.review_export.isEnabled()


def test_incomplete_result_cannot_save_even_by_direct_call(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._preview = ready_preview()
    dialog._update_controls()
    dialog.review_export.click()
    dialog.destination.setText(str(tmp_path / "output"))
    dialog.approve.setChecked(True)
    dialog._preview = replace(dialog._preview, report=replace(dialog._preview.report, cancelled=True))
    monkeypatch.setattr(QtBatchJob, "start_save", lambda *_a, **_kw: pytest.fail("Incomplete export"))
    dialog._save()
    assert not (tmp_path / "output").exists()


def test_folder_can_be_pruned_individually(qtbot, tmp_path):
    from fpdb_3_legacy.hh_samples import EIGHT_GAME, HORSE

    for name, text in (("a.txt", HORSE), ("b.txt", EIGHT_GAME)):
        (tmp_path / name).write_text(text, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(tmp_path)])
    qtbot.waitUntil(lambda: dialog._preview is not None, timeout=30000)
    assert dialog.inputs.count() == 2
    dialog.inputs.setCurrentRow(1)
    dialog.remove.click()
    qtbot.waitUntil(lambda: dialog._preview is not None, timeout=30000)
    assert dialog.inputs.count() == 1
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == EIGHT_GAME


def test_rejected_files_show_recovery_steps(qtbot, tmp_path):
    from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

    (tmp_path / "a.txt").write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    (tmp_path / "b.txt").write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    (tmp_path / "c.txt").write_text("unsupported synthetic text", encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(tmp_path)])
    qtbot.waitUntil(lambda: dialog._preview is not None, timeout=30000)
    assert dialog.inputs.count() == 3
    dialog.report_toggle.click()
    assert dialog.report.isVisible()
    assert "Remove the duplicate file and retry." in dialog.report.toPlainText()
    assert "complete history in a supported format" in dialog.report.toPlainText()
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == HORSE_TRANSCRIPT


@pytest.mark.parametrize("size", [(1000, 650), (800, 680), (640, 680)])
def test_primary_action_inside_window_after_resize(qtbot, size):
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qtbot.wait(50)
    dialog.resize(*size)
    qtbot.wait(30)
    assert dialog.width() == size[0] and dialog.height() == size[1]
    dialog._preview = ready_preview()
    dialog._update_controls()
    action = dialog.review_export
    point = action.mapTo(dialog, QPoint())
    assert action.isVisible() and dialog.rect().contains(point)
    assert dialog.rect().contains(point + QPoint(action.width() - 1, action.height() - 1))
    qtbot.mouseClick(action, Qt.MouseButton.LeftButton)
    assert dialog.pages.currentIndex() == 1
    assert not dialog.approve.isChecked()


@pytest.mark.parametrize("size", [(1000, 650), (800, 680), (640, 680)])
@pytest.mark.parametrize("language", ["en", "fr"])
@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("large_font", [False, True])
def test_layout_matrix(qtbot, monkeypatch, size, language, dark, large_font):
    from fpdb_3_legacy import hh_batch_dialog as module
    from fpdb_3_legacy.i18n_compile import generate_mo, parse_po

    if language == "fr":
        catalog = Path(__file__).resolve().parents[2] / "locale" / "fpdb-fr_FR.po"
        translate = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(catalog)))).gettext
        monkeypatch.setattr(module, "_", translate)
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    if dark:
        palette = dialog.palette()
        for role, color in ((QPalette.ColorRole.Window, "#24212e"),
                            (QPalette.ColorRole.WindowText, "#f0eafa"),
                            (QPalette.ColorRole.Base, "#191720"),
                            (QPalette.ColorRole.Text, "#f0eafa"),
                            (QPalette.ColorRole.Highlight, "#8052bf")):
            palette.setColor(role, QColor(color))
        dialog.setPalette(palette)
    if large_font:
        font = QFont(dialog.font())
        font.setPointSizeF(max(10, font.pointSizeF()) * 1.5)
        dialog.setFont(font)
    dialog.show()
    qtbot.waitExposed(dialog)
    qtbot.wait(50)
    dialog.resize(*size)
    qtbot.wait(30)
    dialog._preview = ready_preview()
    dialog._update_controls()
    action = dialog.review_export
    assert dialog.rect().contains(action.mapTo(dialog, action.rect().bottomRight()))
    if size[0] < 800:
        dialog.settings_toggle.setFocus()
        qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
        assert dialog.settings_scroll.isVisible()
        qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
    qtbot.mouseClick(action, Qt.MouseButton.LeftButton)
    assert dialog.pages.currentIndex() == 1
    assert dialog.rect().contains(dialog.save.mapTo(dialog, dialog.save.rect().bottomRight()))


def test_late_result_cannot_replace_current_preview(qtbot):
    class Job(QObject):
        progressed = Signal()
        finished = Signal()
        failed = Signal(str)

        def __init__(self, value):
            super().__init__()
            self.value = value

        def result(self):
            return self.value

        def cancel(self):
            pass

        def close(self):
            pass

    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    a, b = Job(ready_preview()), Job(ready_preview())
    dialog._watch(a, "preview")
    dialog._supersede_preview()
    dialog._watch(b, "preview")
    b.finished.emit()
    a.finished.emit()
    assert dialog._preview is b.value


def test_deactivation_clears_original_and_presentation_does_not_reparse(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
    from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    qtbot.waitUntil(lambda: dialog._preview is not None, timeout=30000)
    monkeypatch.setattr(QtBatchJob, "start_preview", lambda *_a, **_kw: pytest.fail("Unexpected preview"))
    dialog.resize(640, 680)
    dialog.settings_toggle.click()
    dialog.settings_toggle.click()
    dialog.highlight.click()
    dialog.reveal.click()
    assert "Alice" in dialog.original.toPlainText()
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.WindowDeactivate))
    assert not dialog.reveal.isChecked()
    assert not dialog.original.isVisible() and not dialog.original.toPlainText()


def test_destination_change_revokes_approval(qtbot, tmp_path):
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._preview = ready_preview()
    dialog._update_controls()
    dialog.review_export.click()
    dialog.destination.setText(str(tmp_path / "first"))
    dialog.approve.click()
    assert dialog.save.isEnabled()
    dialog.destination.setText(str(tmp_path / "second"))
    assert not dialog.approve.isChecked() and not dialog.save.isEnabled()


def test_developer_cannot_export_zip_even_by_direct_call(qtbot, monkeypatch):
    from fpdb_3_legacy import hh_package_dialog
    from fpdb_3_legacy.hh_batch.contracts import BatchOptions

    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.profile.setCurrentIndex(1)
    dialog._preview = replace(ready_preview(Profile.DEVELOPER_FIXTURE),
                              options=BatchOptions(profile=Profile.DEVELOPER_FIXTURE))
    dialog._update_controls()
    dialog.review_export.click()
    dialog.approve.click()
    monkeypatch.setattr(hh_package_dialog, "PackageSelectionDialog", lambda *_a: pytest.fail("Developer ZIP"))
    assert not dialog.package.isVisible()
    dialog._package()


@pytest.mark.parametrize("sample", ["HORSE", "EIGHT_GAME"])
def test_synthetic_rotation_exports_reviewed_bytes(qtbot, tmp_path, sample):
    from fpdb_3_legacy import hh_samples

    source = tmp_path / "synthetic.txt"
    source.write_text(getattr(hh_samples, sample), encoding="utf-8")
    original = source.read_bytes()
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    qtbot.waitUntil(lambda: dialog._preview is not None, timeout=30000)
    preview = dialog._preview
    assert preview.report.ready
    file = preview.report.files[0]
    assert file.hands == (3 if sample == "HORSE" else 2)
    assert preview.mapping["names"]["Charlie"] == "Hero"
    assert "Alice" not in dialog.masked.toPlainText() and "Alice" not in dialog.report.toPlainText()
    approved = (preview.staging_dir / "out" / file.output_name).read_bytes()
    dialog.review_export.click()
    destination = tmp_path / "copies"
    dialog.destination.setText(str(destination))
    dialog.approve.click()
    dialog.save.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert (destination / file.output_name).read_bytes() == approved
    assert source.read_bytes() == original
