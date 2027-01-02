"""Desktop review of synthetic histories, using the real isolated worker."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from fpdb_3_legacy.menu_layout import menu_layout
from tests.helpers.hh_synthetic import HOLDEM_HAND, HORSE_TRANSCRIPT

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("width", [380, 1000])
def test_settings_are_named_and_reachable_with_keyboard(qtbot, width):
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.resize(width, 600)
    dialog.show()
    if dialog._compact:
        dialog.settings_toggle.click()
    assert dialog.profile.accessibleName() == "Privacy profile"
    assert dialog.room.accessibleName() == "Fixture room"
    assert dialog.shift_weeks.accessibleName() == "Time shift in weeks"
    assert dialog.destination.accessibleName() == "Output folder"
    assert dialog.progress.accessibleName() == "Processing progress"
    buddies = {label.buddy() for label in dialog.findChildren(QLabel)}
    assert {dialog.profile, dialog.room, dialog.destination} <= buddies
    dialog.custom_shift.setFocus()
    qtbot.keyClick(dialog.custom_shift, Qt.Key.Key_Space)
    assert dialog.shift_weeks.isEnabled()
    qtbot.keyClick(dialog.custom_shift, Qt.Key.Key_Tab)
    assert dialog.focusWidget() is dialog.shift_weeks
    assert not dialog.reveal.isChecked() and not dialog.original.isVisible()


def test_developer_fixture_previews_real_history(qtbot, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HOLDEM_HAND, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.profile.setCurrentIndex(1)
    dialog._add([str(source)])
    dialog.destination.setText(str(tmp_path / "published"))
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready, dialog.report.toPlainText()
    dialog.review_export.click()
    dialog.approve.setChecked(True)
    assert dialog.save.isEnabled()
    dialog.save.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert list((tmp_path / "published").glob("*.txt"))
    assert source.read_text(encoding="utf-8") == HOLDEM_HAND


def test_tools_menu_contains_dialog():
    tools = next(menu for menu in menu_layout() if menu.title == "Tools")
    assert any(item.handler == "show_hand_history_batch" for item in tools.items)


def test_change_navigation_uses_only_current_highlights_without_reparsing(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    qtbot.waitUntil(lambda: dialog._preview is not None, timeout=30000)
    monkeypatch.setattr(QtBatchJob, "start_preview", lambda *_a, **_kw: pytest.fail("Unexpected preview"))
    positions = dialog._change_positions.copy()
    assert len(positions) >= 2
    assert dialog.next_change.isEnabled() and not dialog.previous_change.isEnabled()
    dialog.next_change.click()
    assert dialog.masked.textCursor().position() == positions[0]
    dialog.next_change.click()
    assert dialog.masked.textCursor().position() == positions[1]
    dialog.previous_change.click()
    assert dialog.masked.textCursor().position() == positions[0]
    dialog.highlight.setChecked(False)
    assert not dialog.next_change.isEnabled() and not dialog.previous_change.isEnabled()
    assert not dialog.original.isVisible()
    dialog.highlight.setChecked(True)
    assert dialog._change_positions == positions
    dialog._invalidate()
    assert not dialog.next_change.isEnabled()


def test_preview_reveal_invalidate_and_save(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    dialog.destination.setText(str(tmp_path / "published"))
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready, dialog.report.toPlainText()
    assert "Alice" not in dialog.masked.toPlainText()
    assert not dialog.original.isVisible()
    dialog.reveal.setChecked(True)
    assert "Alice" in dialog.original.toPlainText()
    dialog.review_export.click()
    dialog.approve.setChecked(True)
    assert dialog.save.isEnabled()
    dialog.destination.setText(str(tmp_path / "published-again"))
    assert not dialog.approve.isChecked()
    assert not dialog.save.isEnabled()
    with monkeypatch.context() as patch:
        patch.setattr(QtBatchJob, "start_save", lambda *_a, **_kw: pytest.fail("Unapproved save"))
        dialog._save()
        dialog.destination.setText(str(tmp_path / "published"))
        assert not dialog.approve.isChecked()
        dialog._save()
        dialog.destination.setText(str(tmp_path / "published-again"))
    dialog.approve.setChecked(True)
    dialog.save.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert list((tmp_path / "published-again").glob("*.txt"))
    assert not (tmp_path / "published").exists()
    assert source.read_text(encoding="utf-8") == HORSE_TRANSCRIPT
    dialog.profile.setCurrentIndex(1)
    assert dialog._preview is None and not dialog.reveal.isChecked()
    assert not dialog.save.isEnabled()


def test_source_changed_after_approval_cannot_publish(qtbot, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    dialog.destination.setText(str(tmp_path / "output"))
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready
    dialog.review_export.click()
    dialog.approve.setChecked(True)
    source.write_text(HORSE_TRANSCRIPT + "private change\n", encoding="utf-8")
    dialog.save.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert not (tmp_path / "output").exists()
    dialog.close()


def test_original_review_aligns_removed_chat_and_uses_validated_snapshot(qtbot, tmp_path, monkeypatch):
    source = tmp_path / "synthetic.txt"
    text = HORSE_TRANSCRIPT.replace("*** SUMMARY ***", 'Alice said, "private chat"\n*** SUMMARY ***', 1)
    source.write_text(text, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready, dialog.report.toPlainText()
    source.write_text("changed after validation", encoding="utf-8")
    dialog.reveal.setChecked(True)
    original = dialog.original.toPlainText().splitlines()
    masked = dialog.masked.toPlainText().splitlines()
    assert len(original) == len(masked)
    chat = next(i for i, line in enumerate(original) if "private chat" in line)
    assert masked[chat] == ""
    assert "changed after validation" not in dialog.original.toPlainText()
    assert "private chat" not in dialog.masked.toPlainText()
    assert dialog.masked.extraSelections()
    dialog.hand.setValue(1)
    assert not dialog.reveal.isChecked()
    dialog.reveal.setChecked(True)
    assert "*** SUMMARY ***" in dialog.original.toPlainText()
    assert "private chat" not in dialog.masked.toPlainText()
    dialog.reveal.setChecked(False)
    assert not dialog.original.isVisible()
    assert "private chat" not in dialog.masked.toPlainText()
    unaligned_units = len(dialog.masked.toPlainText().encode("utf-16-le")) // 2
    dialog.reveal.setChecked(True)
    dialog._next_offset = 100
    monkeypatch.setattr(dialog, "_show_file", lambda *_args: None)
    dialog._next_page()
    assert dialog._page_units[-1] == unaligned_units


def test_preview_pages_do_not_drop_unicode(tmp_path):
    path = tmp_path / "large.txt"
    content = "é🙂\n" * 100000
    path.write_text(content, encoding="utf-8")
    offset = 0
    pieces = []
    while True:
        page, following = HandHistoryBatchDialog._read_page(path, offset)
        pieces.append(page)
        if following is None:
            break
        assert following > offset
        offset = following
    assert "".join(pieces) == content


def test_close_during_processing_cancels_without_publishing(qtbot, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT * 100, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    dialog.review.click()
    assert dialog._active is not None
    dialog.close()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    from shiboken6 import isValid

    assert not isValid(dialog) or not dialog.isVisible()
    assert not (tmp_path / "output").exists()


def test_unsupported_input_cannot_be_approved(qtbot, tmp_path):
    source = tmp_path / "unknown.txt"
    source.write_text("unrecognised synthetic history", encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert not dialog.approve.isEnabled()
    assert not dialog.save.isEnabled()


def test_private_package_from_desktop(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

    from fpdb_3_legacy.hh_package_dialog import PackageSelectionDialog

    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    target = tmp_path / "private.zip"
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    dialog.review_export.click()
    dialog.approve.setChecked(True)

    def choose(selection):
        selection.table.item(0, 1).setText("1-2")
        selection._codes[0].setCurrentText("M02")
        selection.offer.setChecked(True)
        selection.approve.setChecked(True)
        selection._accept_selection()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(PackageSelectionDialog, "exec", choose)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    dialog.package.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert target.exists(), dialog.status.text()
    assert "M02" in dialog.offer_text.toPlainText()
    assert "Alice" not in dialog.offer_text.toPlainText()


def test_hand_range_rejects_duplicates_and_out_of_bounds():
    from fpdb_3_legacy.hh_package_dialog import hand_range

    assert hand_range("1-3,5", 5) == (1, 2, 3, 5)
    for value in ("0", "2-1", "1,1", "1-6", "private"):
        with pytest.raises(ValueError):
            hand_range(value, 5)
