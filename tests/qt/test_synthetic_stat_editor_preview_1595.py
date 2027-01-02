"""Exercise the real editor and preview with an isolated synthetic NLHE hand."""

import gettext
import os
from io import BytesIO
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.i18n_compile import generate_mo, parse_po
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.stat_editor import read_editor_pack
from fpdb_3_legacy.stat_editor_dialog import StatEditorDialog
from tests.helpers.analytics_golden import build_config
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
ROOT = Path(__file__).resolve().parents[2]

HISTORY = """PokerStars Hand #9000001595: Hold'em No Limit ($1.00/$2.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic editor' 3-max Seat #1 is the button
Seat 1: Aster ($100.00 in chips)
Seat 2: Beryl ($100.00 in chips)
Seat 3: Cedar ($100.00 in chips)
Beryl: posts small blind $1.00
Cedar: posts big blind $2.00
*** HOLE CARDS ***
Dealt to Aster [Ah Kh]
Aster: calls $2.00
Beryl: calls $1.00
Cedar: checks
*** FLOP *** [2c 7d 9h]
Beryl: bets $2.00
Cedar: calls $2.00
Aster: calls $2.00
*** TURN *** [2c 7d 9h] [Ts]
Beryl: bets $4.00
Cedar: folds
Aster: folds
Uncalled bet ($4.00) returned to Beryl
Beryl collected $12.00 from pot
*** SUMMARY ***
Total pot $12.00 | Rake $0.00
Board [2c 7d 9h Ts]
Seat 1: Aster folded on the Turn
Seat 2: Beryl collected ($12.00)
Seat 3: Cedar folded on the Turn
"""


def _capture(dialog, name):
    if folder := os.environ.get("FPDB_STAT_EDITOR_CAPTURE_DIR"):
        saved = dialog.grab().save(str(Path(folder) / (name + ".png")))
        assert saved


def _check_reopened(qtbot, db, root, definition):
    reopened = StatEditorDialog(db=db, packs_dir=root)
    qtbot.addWidget(reopened)
    reopened.source.setCurrentIndex(reopened.source.findData(definition.name))
    reopened.load_source()
    assert reopened.population.filters() == {"street": "flop"}
    assert reopened.numerator.filters() == {"action_taken": "bets"}
    assert (reopened.minimum.value(), reopened.precision.value()) == (2, 1)
    reopened.close()


def _exercise_editor(qtbot, tmp_path, db, theme, language, size):
    with application_state():
        switch_theme_like_the_app(theme)
        dialog = StatEditorDialog(db=db, packs_dir=tmp_path / "packs")
        qtbot.addWidget(dialog)
        dialog.resize(*size)
        dialog.show()
        qtbot.waitExposed(dialog)
        dialog.slug.setText("synthetic")
        dialog.label.setText("Synthetic")
        dialog.precision.setValue(1)
        dialog.population.set_filters({"street": "flop"})
        dialog.numerator.set_filters({"action_taken": "bets"})
        if dialog.section_selector.isVisible():
            dialog.section_selector.setFocus()
            qtbot.keyClick(dialog.section_selector, Qt.Key.Key_Down)
            assert dialog.tabs.currentIndex() == 1
        else:
            dialog.tabs.tabBar().setFocus()
            qtbot.keyClick(dialog.tabs.tabBar(), Qt.Key.Key_Right)
            assert dialog.tabs.currentIndex() == 1
        _capture(dialog, f"{language}-{theme}-{size[0]}-population")
        dialog.preview_button.setFocus()
        qtbot.keyClick(dialog.preview_button, Qt.Key.Key_Space)
        qtbot.waitUntil(lambda: dialog.worker is None, timeout=30000)
        assert (len(dialog.preview_rows), dialog.results.rowCount()) == (3, 3)
        assert sum(state == "numerator" for _, state in dialog.preview_rows) == 1
        assert "33.3" in dialog.status.text()
        _capture(dialog, f"{language}-{theme}-{size[0]}-preview")
        dialog.resize(1000, 620)
        qtbot.waitUntil(lambda: not dialog.section_selector.isVisible())
        dialog.minimum.setValue(2)
        assert dialog.results.rowCount() == 0
        dialog.save_button.setFocus()
        qtbot.keyClick(dialog.save_button, Qt.Key.Key_Space)
        assert dialog.editing_slug == "synthetic"
        definition = read_editor_pack("synthetic", tmp_path / "packs").definitions[0]
        assert definition.display.label_for() == "Synthetic"
        assert dict(definition.filters) == {"street": "flop"}
        assert dict(definition.numerator) == {"action_taken": "bets"}
        assert (definition.display.min_sample, definition.display.precision) == (2, 1)
        dialog.duplicate_button.setFocus()
        qtbot.keyClick(dialog.duplicate_button, Qt.Key.Key_Space)
        assert not dialog.slug.isReadOnly() and not dialog.slug.text()
        _check_reopened(qtbot, db, tmp_path / "packs", definition)
        dialog.close()


@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_blue.xml"])
@pytest.mark.parametrize("language", ["en", "fr"])
@pytest.mark.parametrize("size", [(1000, 620), (540, 440)])
def test_synthetic_preview_keyboard_and_resize(qtbot, tmp_path, monkeypatch, theme, language, size):
    if language == "fr":
        catalog = gettext.GNUTranslations(BytesIO(generate_mo(parse_po(ROOT / "locale/fpdb-fr_FR.po"))))
        monkeypatch.setattr("builtins._", catalog.gettext, raising=False)
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    assert Path(config.get_db_parameters()["db-databaseName"]).parent == tmp_path
    db = Database(config)
    db.recreate_tables()
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    importer.database.disconnect()
    importer.database = db
    importer.setCallHud(False)
    try:
        source = tmp_path / "synthetic.txt"
        source.write_text(HISTORY, encoding="utf-8")
        importer.addImportFile(str(source), "PokerStars",
                               source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        assert importer.runImport()[0] == 1
        _exercise_editor(qtbot, tmp_path, db, theme, language, size)
    finally:
        importer.database = None
        importer.close()
        db.disconnect()
