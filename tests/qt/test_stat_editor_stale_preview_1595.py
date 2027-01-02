"""An asynchronous preview must describe the current editor inputs."""

import builtins
import gettext
import os
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy import stat_editor_dialog as editor
from fpdb_3_legacy.i18n_compile import generate_mo, parse_po
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_unavailable_filter_never_replaces_existing_population(qtbot):
    widget = editor.FilterEditor()
    qtbot.addWidget(widget)
    widget.set_filters({"street": "flop"})

    with pytest.raises(ValueError, match="Unavailable filter: private_operand"):
        widget.set_filters({"position": "BB", "private_operand": "value"})
    assert widget.filters() == {"street": "flop"}

    with pytest.raises(ValueError, match="Unavailable filter"):
        widget.add_row("private_operand", "value")
    assert widget.filters() == {"street": "flop"}


def test_preview_is_discarded_after_edit_and_cleared_after_display(qtbot, tmp_path, monkeypatch):
    pending = []
    monkeypatch.setattr(editor.QThreadPool, "globalInstance", lambda: SimpleNamespace(start=pending.append))
    dialog = editor.StatEditorDialog(db=object(), packs_dir=tmp_path)
    qtbot.addWidget(dialog)
    dialog.source.setCurrentIndex(1)
    dialog.load_source()
    result = {"candidates": 1, "eligible": 1, "numerator": 1, "excluded": 0, "hands": 1,
              "display": [({}, "100%")], "decisions": [((1, "A", "raise"), "numerator")]}

    dialog.run_preview()
    assert len(pending) == 1
    dialog.minimum.setValue(dialog.minimum.value() + 1)
    pending.pop().signals.finished.emit(result)
    assert dialog.results.rowCount() == 0
    assert "changed" in dialog.status.text()
    assert dialog.preview_button.isEnabled() and dialog.worker is None

    dialog.run_preview()
    pending.pop().signals.finished.emit(result)
    assert dialog.results.rowCount() == 1
    dialog.compare_scope.setChecked(True)
    assert dialog.results.rowCount() == 0 and not dialog.preview_rows
    assert "changed" in dialog.status.text()

    dialog.run_preview()
    pending.pop().signals.finished.emit({**result, "decisions": []})
    dialog.metric_selector.setCurrentIndex((dialog.metric_selector.currentIndex() + 1) % dialog.metric_selector.count())
    assert "changed" in dialog.status.text()


@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_blue.xml"])
def test_french_compact_editor_keyboard_navigation(qtbot, tmp_path, monkeypatch, theme):
    root = Path(__file__).resolve().parents[2]
    catalog = gettext.GNUTranslations(BytesIO(generate_mo(parse_po(root / "locale/fpdb-fr_FR.po"))))
    monkeypatch.setattr(builtins, "_", catalog.gettext, raising=False)
    with application_state():
        switch_theme_like_the_app(theme)
        dialog = editor.StatEditorDialog(packs_dir=tmp_path)
        qtbot.addWidget(dialog)
        dialog.resize(540, 440)
        dialog.show()
        qtbot.wait(50)
        assert dialog.width() <= 560
        assert dialog.section_selector.isVisible()
        assert dialog.section_selector.itemText(0) == catalog.gettext("Presentation")
        dialog.section_selector.setFocus()
        qtbot.keyClick(dialog.section_selector, Qt.Key.Key_Down)
        assert dialog.tabs.currentIndex() == 1
        dialog.population.add_row("street", "flop")
        assert dialog.population.filters() == {"street": "flop"}
        dialog.section_selector.setCurrentIndex(dialog.tabs.count() - 1)
        assert not dialog.formula.isVisible()
        if output := os.environ.get("FPDB_STAT_EDITOR_CAPTURE_DIR"):
            assert dialog.grab().save(str(Path(output) / f"{theme}.png"))
        dialog.close()
