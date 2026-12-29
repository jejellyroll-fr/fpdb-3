"""Real Qt sharing workflows and layout checks for #1118."""

from __future__ import annotations

import builtins
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.hand_share_dialog import HandShareDialog
from fpdb_3_legacy.i18n_compile import parse_po
from tests.qt.test_hand_share_dialog import FIXTURES

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def playing_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    source = FIXTURES / "holdem" / "cash_nl_6max.txt"
    copy = tmp_path / source.name
    copy.write_bytes(source.read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    replayer = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.play_hand(0)
    replayer.stateSlider.setValue(5)
    replayer.review_pane.note.setPlainText("Private synthetic draft")
    return replayer


@pytest.mark.parametrize("outcome", ["save", "cancel", "error", "exception"])
def test_modal_share_keeps_hand_step_and_draft_while_playback_is_paused(
    playing_replayer, monkeypatch, tmp_path, outcome
):
    replayer = playing_replayer
    hand = replayer.shared_hand
    hand_id = replayer.shared_hand_id
    frame = replayer._frame_on_screen()
    observations = []
    errors = []
    warnings = []
    target = tmp_path / "share.txt"

    class ExercisedDialog(HandShareDialog):
        def exec(self):
            if outcome == "exception":
                observations.append((replayer.playing, replayer.playTimer.isActive()))
                raise RuntimeError("dialog failure")

            def exercise():
                try:
                    observations.append((replayer.playing, replayer.playTimer.isActive()))
                    assert QApplication.activeModalWidget() is self
                    assert self._selected_frame() == frame
                    assert self.hand is hand
                    QTest.qWait(40)
                    assert replayer._frame_on_screen() == frame
                    assert replayer.shared_hand_id == hand_id
                    assert replayer.review_pane.note.toPlainText() == "Private synthetic draft"
                    self.format_combo.setCurrentIndex(self.format_combo.findData("markdown"))
                    self.copy()
                    assert QApplication.clipboard().text() == self.preview.toPlainText()
                    self.save()
                    # Browsing the dialog must not seek the Replayer.
                    self.step_combo.setCurrentIndex(min(6, self.step_combo.count() - 1))
                    assert replayer._frame_on_screen() == frame
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    self.reject()

            QTimer.singleShot(0, exercise)
            return super().exec()

    monkeypatch.setattr("fpdb_3_legacy.GuiReplayer.HandShareDialog", ExercisedDialog)
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName",
        lambda *args: ("", "") if outcome == "cancel" else (str(target), ""),
    )
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QMessageBox.warning", lambda *args: warnings.append(args[-1]))
    if outcome == "error":

        def fail(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(Path, "write_text", fail)
    replayer.play_clicked(True)
    assert replayer.playing
    if outcome == "exception":
        with pytest.raises(RuntimeError, match="dialog failure"):
            replayer.share_clicked()
    else:
        replayer.share_clicked()
    assert not errors
    assert observations == [(False, False)]
    assert not replayer.playing
    assert not replayer.playTimer.isActive()
    assert replayer.shared_hand is hand and replayer.shared_hand_id == hand_id
    assert replayer._frame_on_screen() == frame
    assert replayer.review_pane.note.toPlainText() == "Private synthetic draft"
    if outcome == "save":
        assert target.exists() and not warnings
    elif outcome == "error":
        assert not target.exists() and len(warnings) == 1 and "disk full" in warnings[0]
    else:
        assert not target.exists() and not warnings
    replayer.play_clicked(True)
    assert replayer.playing and replayer.playTimer.isActive()
    replayer.play_clicked(False)


@pytest.mark.parametrize("language", ["en", "fr"])
def test_narrow_dialog_keyboard_and_translated_labels(qtbot, legacy_config, monkeypatch, language):
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    if language == "fr":
        catalog = parse_po(ROOT / "locale" / "fpdb-fr_FR.po")
        monkeypatch.setattr(builtins, "_", lambda text: catalog.get(text, text), raising=False)
    else:
        monkeypatch.setattr(builtins, "_", lambda text: text, raising=False)
    hand = PokerStars(
        config=legacy_config, in_path=str(FIXTURES / "holdem" / "cash_nl_6max.txt"), autostart=True
    ).getProcessedHands()[0]
    dialog = HandShareDialog(hand)
    qtbot.addWidget(dialog)
    dialog.resize(480, 640)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.windowTitle() == ("Partager la main" if language == "fr" else "Share hand")
    assert dialog.save_png_button.text() == ("Enregistrer en PNG..." if language == "fr" else "Save PNG...")
    assert dialog.width() <= 480
    assert dialog.anonymize_combo.toolTip() == dialog.anonymize_combo.currentText()
    scroll = dialog.findChild(QScrollArea)
    assert scroll is not None
    context = next(c for c in dialog._contexts.all() if c.next_action and c.next_action.street == "PREFLOP")
    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(context.frame_index))
    label = dialog.step_combo.currentText()
    assert ("Préflop" if language == "fr" else "Preflop") in label
    assert ("étape" if language == "fr" else "step") in label.lower()

    dialog.activateWindow()
    QApplication.setActiveWindow(dialog)  # make Qt focus deterministic on Cocoa
    qtbot.waitUntil(dialog.isActiveWindow, timeout=3000)
    dialog.step_combo.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog.step_combo, timeout=3000)
    for _ in range(5):
        qtbot.keyClick(QApplication.focusWidget() or dialog, Qt.Key.Key_Tab)
        if QApplication.focusWidget() is dialog.hero_cards_check:
            break
    assert QApplication.focusWidget() is dialog.hero_cards_check
    qtbot.keyClick(dialog.hero_cards_check, Qt.Key.Key_Space)
    assert not dialog.hero_cards_check.isChecked()
    wanted = {dialog.copy_decision_button, dialog.save_png_button, dialog.save_gif_button}
    visited = set()
    for _ in range(45):
        focused = QApplication.focusWidget()
        if focused in wanted:
            qtbot.waitUntil(
                lambda focused=focused: scroll.viewport().rect().contains(
                    focused.mapTo(scroll.viewport(), focused.rect().center())
                ),
                timeout=1500,
            )
            visited.add(focused)
        if visited == wanted:
            break
        qtbot.keyClick(focused or dialog, Qt.Key.Key_Tab)
    assert visited == wanted
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()


def test_decision_selection_uses_next_action_street_and_cuts_off_future(qtbot, legacy_config):
    from fpdb_3_legacy.replay_forum import forum_copy
    from fpdb_3_legacy.replay_labels import street_label
    from fpdb_3_legacy.replay_prefix import decision_cutoff, prefix_view
    from tests.qt.test_replay_png import HOLDEM, parse

    hand = parse(legacy_config, HOLDEM)
    dialog = HandShareDialog(hand)
    qtbot.addWidget(dialog)
    contexts = dialog._contexts.all()
    transitions = [c for c in contexts if c.next_action and c.street != c.next_action.street]
    assert len(transitions) >= 3
    for context in transitions:
        dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(context.frame_index))
        assert dialog.step_combo.currentText().startswith(street_label(context.next_action.street))
        cutoff = decision_cutoff(hand, dialog._model.states, dialog._model.steps, context.frame_index)
        expected = forum_copy(prefix_view(hand, cutoff))
        assert dialog._forum.for_format("plain") == expected.for_format("plain")
        assert dialog._png is not None and dialog.save_png_button.isEnabled()
    dialog.step_combo.setCurrentIndex(dialog.step_combo.count() - 1)
    assert dialog._png is None
    assert not dialog.save_png_button.isEnabled()
    assert "no decision" in dialog.decision_status.text()


def test_unsaved_note_survives_share_after_note_save_fails(playing_replayer, monkeypatch):
    replayer = playing_replayer
    pane = replayer.review_pane
    pane.favorite.click()
    assert pane.note_button.isEnabled()
    monkeypatch.setattr(pane, "save", lambda: False)
    pane.open_note()
    pane.note.setPlainText("Unsaved synthetic note")
    pane.note_popup.close()
    assert pane.dirty
    hand_id = replayer.shared_hand_id
    frame = replayer._frame_on_screen()

    class CancelDialog:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 0

    monkeypatch.setattr("fpdb_3_legacy.GuiReplayer.HandShareDialog", CancelDialog)
    replayer.share_clicked()
    assert replayer.shared_hand_id == hand_id
    assert replayer._frame_on_screen() == frame
    assert pane.dirty and pane.note.toPlainText() == "Unsaved synthetic note"
    pane._show(pane._bookmark, "")  # discard the test draft before closing the replayer


def test_resizing_preserves_export_and_keeps_content_within_the_viewport(qtbot, legacy_config):
    from tests.qt.test_hand_share_dialog import parse

    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    scroll = dialog.findChild(QScrollArea)
    original = dialog._png.png_bytes()
    widths = []
    for width in (320, 480, 800):
        dialog.resize(width, 640)
        QApplication.processEvents()
        assert dialog.width() == width
        assert scroll.horizontalScrollBar().maximum() == 0
        assert dialog._png.png_bytes() == original
        preview = dialog.image_label.pixmap().deviceIndependentSize()
        assert preview.width() <= dialog.image_label.width()
        assert preview.height() <= dialog.image_label.height()
        assert abs(preview.width() * 5 - preview.height() * 8) <= 8
        widths.append(dialog.image_label.width())
    assert widths[0] < widths[1] == widths[2]


def test_tab_and_backtab_reach_all_share_controls(qtbot, legacy_config):
    from PySide6.QtWidgets import QDialogButtonBox

    from tests.qt.test_hand_share_dialog import parse

    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    dialog.resize(480, 640)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.activateWindow()
    QApplication.setActiveWindow(dialog)  # make Qt focus deterministic on Cocoa
    qtbot.waitUntil(dialog.isActiveWindow, timeout=3000)
    context = next(c for c in dialog._contexts.all() if c.next_action)
    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(context.frame_index))
    dialog.format_combo.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog.format_combo, timeout=3000)
    targets = {
        dialog.format_combo,
        dialog.anonymize_combo,
        dialog.amounts_combo,
        dialog.preview,
        dialog.step_combo,
        dialog.hero_cards_check,
        dialog.copy_decision_button,
        dialog.save_png_button,
        dialog.save_gif_button,
        *dialog.findChild(QDialogButtonBox).buttons(),
        *dialog.checks.values(),
    }
    for modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
        visited = set()
        for _ in range(60):
            focused = QApplication.focusWidget()
            if focused in targets:
                visited.add(focused)
            if visited == targets:
                break
            qtbot.keyClick(focused or dialog, Qt.Key.Key_Tab, modifiers)
        assert visited == targets, [type(widget).__name__ for widget in targets - visited]

    hidden = dialog.checks["site"]
    disabled = dialog.copy_decision_button
    hidden.hide()
    disabled.setEnabled(False)
    dialog.format_combo.setFocus(Qt.FocusReason.TabFocusReason)
    for _ in range(60):
        focused = QApplication.focusWidget()
        assert focused not in (hidden, disabled)
        qtbot.keyClick(focused or dialog, Qt.Key.Key_Tab)
