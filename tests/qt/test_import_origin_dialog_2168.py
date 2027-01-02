import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from fpdb_3_legacy.gui_import_origin import ImportOriginDialog
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_origin_preview import PreviewCancelled
from tests.test_stars_room_boundaries_2163 import history

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def ok_button(dialog):
    return dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)


def test_finished_preview_without_worker_is_ignored(qtbot, tmp_path, legacy_config):
    dialog = ImportOriginDialog(tmp_path / "synthetic.txt", legacy_config)
    qtbot.addWidget(dialog)
    assert dialog.worker is None
    dialog._preview_finished()
    assert dialog.worker is None
    assert not ok_button(dialog).isEnabled()


def test_native_preview_requires_current_file_and_selection(qtbot, tmp_path, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    dialog = ImportOriginDialog(path, legacy_config)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not ok_button(dialog).isEnabled()
    dialog.mode.setCurrentIndex(dialog.mode.findData("native"))
    assert not dialog.preview_button.isEnabled()
    dialog.room.setCurrentIndex(dialog.room.findData("PokerStars.FR"))
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
    assert ok_button(dialog).isEnabled(), dialog.status.text()
    dialog.room.setCurrentIndex(dialog.room.findData("PokerStars.COM"))
    assert not ok_button(dialog).isEnabled()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
    path.write_text(history("PokerStars", 1002))
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert not ok_button(dialog).isEnabled()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.declaration == SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)


def test_converted_preview_requires_current_attestation_and_rejects_conflicts(qtbot, tmp_path, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    dialog = ImportOriginDialog(path, legacy_config)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.mode.setCurrentIndex(dialog.mode.findData("converted"))
    dialog.original_room.setText("PokerBros")
    dialog.producer.setText("converter")
    dialog.network.setText("Synthetic network")
    assert not dialog.preview_button.isEnabled()
    dialog.namespace.setText("PokerBros original hand IDs")
    assert not dialog.preview_button.isEnabled()
    dialog.original_ids.setChecked(True)
    assert dialog.preview_button.isEnabled()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
    assert ok_button(dialog).isEnabled(), dialog.status.text()
    assert dialog._selection().network == "Synthetic network"
    dialog.network.setText("Another network")
    assert not dialog.original_ids.isChecked()
    assert not ok_button(dialog).isEnabled()
    dialog.original_ids.setChecked(True)
    dialog.namespace.setText("Another namespace")
    assert not dialog.original_ids.isChecked()
    assert not dialog.preview_button.isEnabled()
    assert not ok_button(dialog).isEnabled()
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    path.write_text(history("PokerBros", 1001))
    dialog.mode.setCurrentIndex(dialog.mode.findData("native"))
    dialog.room.setCurrentIndex(dialog.room.findData("PokerStars.FR"))
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
    assert not ok_button(dialog).isEnabled()
    assert "conflicts with an explicit header" in dialog.details.toPlainText()


def test_cancel_waits_for_worker_without_returning_a_selection(qtbot, tmp_path, legacy_config, monkeypatch):
    def slow_preview(*args, cancelled, **kwargs):
        while not cancelled():
            time.sleep(0.01)
        raise PreviewCancelled

    monkeypatch.setattr("fpdb_3_legacy.gui_import_origin.preview_stars_origins", slow_preview)
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    dialog = ImportOriginDialog(path, legacy_config)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.preview_button.click()
    dialog.reject()
    qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.declaration is None


@pytest.mark.parametrize("encoding", ["utf-16", "iso-8859-1"])
def test_preview_matches_importer_encodings(tmp_path, legacy_config, encoding):
    from fpdb_3_legacy.gui_import_origin import OriginPreviewThread

    path = tmp_path / "synthetic.txt"
    data = (history("PokerStars", 1001) + "\n# café\x81\n").encode(encoding)
    path.write_bytes(data + (b"\n" if encoding == "utf-16" else b""))
    worker = OriginPreviewThread(path, legacy_config, None)
    worker.run()
    assert not worker.failed and worker.result is not None


def test_preview_reports_size_limit(tmp_path, legacy_config, monkeypatch):
    from fpdb_3_legacy import gui_import_origin

    monkeypatch.setattr(gui_import_origin, "MAX_PREVIEW_CHARACTERS", 10)
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    worker = gui_import_origin.OriginPreviewThread(path, legacy_config, None)
    worker.run()
    assert worker.too_large and worker.result is None


def test_preview_preserves_mixed_room_and_erased_header_boundaries(legacy_config):
    from fpdb_3_legacy.import_origin_preview import preview_stars_origins

    erased = history("PokerNow", 1002).replace("PokerNow Hand", "Hand")
    text = "\n".join((history("PokerStars", 1001), erased, history("PokerBros", 1003), history("Chico", 1004)))
    result = preview_stars_origins(text, legacy_config, SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert len(result.hands) == 4
    assert result.counts["declared"] == 1
    assert result.counts["conflicting"] + result.counts["unsupported"] + result.counts["ambiguous"] == 3


def test_origin_controls_are_keyboard_accessible(qtbot, tmp_path, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    dialog = ImportOriginDialog(path, legacy_config)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    dialog.mode.setFocus()
    qtbot.waitUntil(dialog.mode.hasFocus, timeout=3000)
    qtbot.keyClick(dialog.mode, Qt.Key.Key_Down)
    assert dialog.mode.currentData() == "native"
    qtbot.keyClick(dialog.mode, Qt.Key.Key_Tab)
    qtbot.waitUntil(dialog.room.hasFocus, timeout=3000)
    qtbot.keyClick(dialog.room, Qt.Key.Key_Down)
    assert dialog.room.currentData()


def test_preview_and_approval_are_reachable_with_tab(qtbot, tmp_path, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    dialog = ImportOriginDialog(path, legacy_config)
    qtbot.addWidget(dialog)
    with qtbot.waitActive(dialog, timeout=5000):
        dialog.show()
        dialog.activateWindow()

    def tab_to(widget):
        for _ in range(80):
            if QApplication.focusWidget() is widget:
                return
            qtbot.keyClick(QApplication.focusWidget() or dialog, Qt.Key.Key_Tab)
        pytest.fail(f"Keyboard focus did not reach {type(widget).__name__}")

    tab_to(dialog.mode)
    qtbot.keyClick(dialog.mode, Qt.Key.Key_Down)
    tab_to(dialog.room)
    qtbot.keyClick(dialog.room, Qt.Key.Key_Home)
    for _ in range(dialog.room.findData("PokerStars.FR")):
        qtbot.keyClick(dialog.room, Qt.Key.Key_Down)
    assert dialog.room.currentData() == "PokerStars.FR"
    tab_to(dialog.preview_button)
    qtbot.keyClick(dialog.preview_button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
    assert ok_button(dialog).isEnabled()
    tab_to(ok_button(dialog))
    qtbot.keyClick(ok_button(dialog), Qt.Key.Key_Space)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_origin_dialog_uses_french_catalog(qtbot, tmp_path, legacy_config, monkeypatch):
    import gettext
    import io
    from pathlib import Path

    from fpdb_3_legacy.i18n_compile import generate_mo, parse_po

    catalog = Path(__file__).resolve().parents[2] / "locale" / "fpdb-fr_FR.po"
    french = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(catalog))))
    monkeypatch.setattr("builtins._", french.gettext, raising=False)
    dialog = ImportOriginDialog(tmp_path / "synthetic.txt", legacy_config)
    qtbot.addWidget(dialog)
    assert dialog.windowTitle() == "Prévisualiser l’origine de l’import"
    assert dialog.mode.itemText(0) == "Détection automatique"
    assert dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel).text() == "Annuler"
    assert french.gettext("Hand {number} · {reason}").format(number=2, reason="test") == "Main 2 · test"
