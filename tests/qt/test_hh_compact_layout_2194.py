"""Compact history review uses the same validated snapshot as the full layout."""

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _inside(dialog, widget):
    return widget.isVisible() and dialog.rect().contains(widget.mapTo(dialog, QPoint(0, 0))) and (
        dialog.rect().contains(widget.mapTo(dialog, widget.rect().bottomRight()))
    )


def test_compact_layout_preserves_review_and_hides_original(qtbot, tmp_path, monkeypatch):
    source = tmp_path / ("long-history-name-" * 8 + ".txt")
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.resize(1000, 650)
    dialog.show()
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    snapshot = dialog._preview
    assert snapshot and snapshot.report.ready
    dialog.hand.setValue(0)
    scroll = dialog.masked.verticalScrollBar()
    scroll.setValue(scroll.maximum() // 2)
    position = scroll.value()
    dialog.highlight.setChecked(False)
    assert scroll.value() == position
    dialog.highlight.setChecked(True)
    assert scroll.value() == position
    dialog.hand.setValue(1)
    dialog.reveal.setChecked(True)
    assert dialog.original.isVisible()
    monkeypatch.setattr(dialog, "_start_preview", lambda: pytest.fail("Layout must not rebuild"))

    for width, height in ((800, 680), (640, 560), (1000, 650)):
        dialog.resize(width, height)
        qtbot.wait(30)
        assert dialog._preview is snapshot
        assert dialog.hand.value() == 1
        assert _inside(dialog, dialog.review_export)
        assert _inside(dialog, dialog.masked)
        if width < 800:
            assert not dialog.settings_scroll.isVisible()
            dialog.settings_toggle.setFocus()
            qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
            assert dialog.settings_scroll.isVisible()
            qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
            assert not dialog.settings_scroll.isVisible()

    QApplication.sendEvent(dialog, QEvent(QEvent.Type.WindowDeactivate))
    assert not dialog.reveal.isChecked()
    assert not dialog.original.isVisible()
    dialog.review_export.click()
    assert dialog.pages.currentIndex() == 1
    assert not dialog.save.isEnabled()
    dialog.destination.setText(str(tmp_path / "output"))
    dialog.approve.setChecked(True)
    assert _inside(dialog, dialog.save)
    dialog.back_to_preview.click()
    assert not dialog.approve.isChecked()
    assert dialog._preview is snapshot
    assert not dialog.save.isEnabled()


def test_empty_compact_state_and_profile_controls(qtbot):
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.resize(640, 560)
    dialog.show()
    assert dialog.preview_area.currentIndex() == 0
    assert not dialog.room_row.isVisible()
    dialog.settings_toggle.click()
    dialog.profile.setCurrentIndex(1)
    assert dialog.room_row.isVisible()
    assert dialog.room_warning.isVisible()
    assert not dialog.custom_shift.isVisible()
    dialog.profile.setCurrentIndex(0)
    dialog.custom_shift.setChecked(True)
    assert dialog.shift_weeks.isVisible()


def test_cancelled_picker_and_duplicate_inputs_preserve_snapshot(qtbot, tmp_path, monkeypatch):
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    snapshot = dialog._preview
    assert snapshot and snapshot.report.ready
    monkeypatch.setattr(dialog, "_settings_changed", lambda: pytest.fail("Unchanged inputs must not rebuild"))
    dialog._add([])
    dialog._add([str(source)])
    assert dialog._preview is snapshot


def test_rejected_then_retried_eight_game_and_stale_result(qtbot, tmp_path):
    from fpdb_3_legacy.hh_samples import AMBIGUOUS, EIGHT_GAME

    good, bad = tmp_path / "eight.txt", tmp_path / "bad.txt"
    good.write_text(EIGHT_GAME, encoding="utf-8")
    bad.write_text(AMBIGUOUS, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog._add([str(good), str(bad)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and not dialog._preview.report.ready
    assert not dialog.review_export.isEnabled()
    current = dialog._preview
    dialog._finished(object(), "preview")
    assert dialog._preview is current
    bad.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready
    assert len(dialog._preview.report.files) == 2


def test_fixture_profile_cannot_export_private_zip(qtbot, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.profile.setCurrentIndex(1)
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready
    dialog.review_export.click()
    dialog.approve.setChecked(True)
    assert not dialog.package.isVisible() or not dialog.package.isEnabled()


@pytest.mark.parametrize("language", ["en", "fr"])
@pytest.mark.parametrize("dark", [False, True])
def test_compact_translated_themes(qtbot, tmp_path, monkeypatch, language, dark):
    import builtins
    import os
    from pathlib import Path

    from PySide6.QtGui import QColor, QPalette

    from fpdb_3_legacy.i18n_compile import read_entries

    app = QApplication.instance()
    if os.environ.get("HH_NATIVE_PLATFORM"):
        assert app.platformName() == os.environ["HH_NATIVE_PLATFORM"]
    if language == "fr":
        catalog = Path(__file__).resolve().parents[2] / "locale" / "fpdb-fr_FR.po"
        translations = {entry.msgid: entry.msgstr for entry in read_entries(catalog) if not entry.fuzzy}
        monkeypatch.setattr(builtins, "_", lambda text: translations.get(text) or text, raising=False)
    original_palette = app.palette()
    palette = QPalette(original_palette)
    background, foreground = ("#252525", "#eeeeee") if dark else ("#ffffff", "#202020")
    for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base, QPalette.ColorRole.Button):
        palette.setColor(role, QColor(background))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(role, QColor(foreground))
    app.setPalette(palette)
    try:
        source = tmp_path / "synthetic.txt"
        source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
        dialog = HandHistoryBatchDialog()
        qtbot.addWidget(dialog)
        dialog.resize(640, 560)
        dialog.show()
        dialog._add([str(source)])
        dialog.review.click()
        qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
        assert dialog._preview and dialog._preview.report.ready
        assert _inside(dialog, dialog.review_export)
        dialog.settings_toggle.click()
        qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
        dialog.review_export.click()
        assert _inside(dialog, dialog.save)
        dialog.close()
    finally:
        app.setPalette(original_palette)


def test_expanding_folder_never_promotes_external_links(qtbot, tmp_path):
    from types import SimpleNamespace

    from fpdb_3_legacy.hh_batch.contracts import SourceItem

    folder = tmp_path / "selected"
    folder.mkdir()
    inside = folder / "inside.txt"
    inside.write_text("synthetic", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    link = folder / "outside-link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog._add_input(str(folder))
    preview = SimpleNamespace(items=(SourceItem(1, inside), SourceItem(2, link, reason="inventory.link_outside_selection")))
    dialog._expand_selected_folders(preview)
    assert [dialog._input_path(dialog.inputs.item(i)) for i in range(dialog.inputs.count())] == [str(inside)]
    assert dialog._preview_paths() == [folder]
    assert not dialog._valid_destination(str(folder / "output"))


def test_folder_refresh_keeps_boundaries_and_pruned_selections(qtbot, tmp_path):
    from types import SimpleNamespace

    from fpdb_3_legacy.hh_batch.contracts import SourceItem

    folder = tmp_path / "selected"
    folder.mkdir()
    first, second = folder / "a.txt", folder / "b.txt"
    first.write_text("a")
    second.write_text("b")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog._add_input(str(folder))
    dialog._expand_selected_folders(SimpleNamespace(items=(SourceItem(1, first), SourceItem(2, second))))
    assert dialog._preview_paths() == [folder]
    dialog.inputs.takeItem(1)
    assert dialog._preview_paths() == [first]
    first.unlink()
    try:
        first.symlink_to(tmp_path / "private.txt")
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError):
        dialog._preview_paths()
