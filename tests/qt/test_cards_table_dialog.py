"""Configure → Cards and table (#1820): one draft, written once, followed by the open views.

The dialog runs on a real configuration copied from the example file, so what is
written, and what is not, is read back from the file itself.
"""

from __future__ import annotations

import builtins
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QScrollArea

from fpdb_3_legacy import Configuration, appearance_bus, i18n_compile, menu_layout
from fpdb_3_legacy import appearance_settings as settings
from fpdb_3_legacy import deck_preferences as prefs
from fpdb_3_legacy import replay_skin_preferences as skins
from fpdb_3_legacy.cards_table_dialog import COMMON, SECTIONS, CardsTableDialog, choice_data, skin_credit

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

REPO = Path(__file__).resolve().parents[2]
WIDTHS = (640, 768, 960, 1366)


@pytest.fixture(autouse=True)
def _no_developer_skin(monkeypatch) -> None:
    monkeypatch.delenv(skins.SKIN_ENV, raising=False)


@pytest.fixture
def config(tmp_path) -> Configuration.Config:
    shutil.copyfile(REPO / "HUD_config.xml.example", tmp_path / "HUD_config.xml")
    return Configuration.Config(file=str(tmp_path / "HUD_config.xml"))


@pytest.fixture
def make_dialog(qtbot, config):
    def build(section: str = COMMON, **options) -> CardsTableDialog:
        dialog = CardsTableDialog(options.pop("config", config), section=section, **options)
        qtbot.addWidget(dialog)
        return dialog

    return build


@pytest.fixture
def saves(config, monkeypatch) -> list[int]:
    calls: list[int] = []
    real = config.save
    monkeypatch.setattr(config, "save", lambda *args, **kwargs: (calls.append(1), real(*args, **kwargs))[1])
    return calls


@pytest.fixture
def french(monkeypatch) -> dict[str, str]:
    """The committed French catalogue as the running translation."""
    labels = i18n_compile.parse_po(REPO / "locale" / "fpdb-fr_FR.po")
    monkeypatch.setattr(builtins, "_", lambda message: labels.get(message) or message, raising=False)
    return labels


def _pick(dialog: CardsTableDialog, screen: str, aspect: str, mode: str, name: str | None = None) -> None:
    combo = dialog.editors[screen].combos[aspect]
    index = combo.findData(choice_data(mode, name))
    assert index >= 0, (screen, aspect, mode, name)
    combo.setCurrentIndex(index)


def _pick_common_face(dialog: CardsTableDialog, face: str) -> None:
    picker = dialog.common_picker
    picker.face_list.setCurrentRow(picker._row_of(picker.face_list, face))


# -- opening, cancelling, resetting: nothing is written ---------------------------------------------------------------


def test_it_is_in_the_configure_menu() -> None:
    configure = next(menu for menu in menu_layout.menu_layout() if menu.title == "Configure")
    item = next(item for item in configure.items if item.handler == "dia_cards_table")
    assert item.label == "Cards and table…"


def test_opening_writes_nothing_and_starts_on_the_common_deck(make_dialog, config, saves) -> None:
    before = Path(config.file).read_bytes()

    dialog = make_dialog()

    assert dialog.current_section() == COMMON
    assert dialog.status_label.text() == "No changes"
    assert dialog.draft == dialog.saved
    assert saves == []
    assert Path(config.file).read_bytes() == before


def test_the_replayer_shortcut_opens_its_section(make_dialog) -> None:
    assert make_dialog(prefs.REPLAYER).current_section() == prefs.REPLAYER


@pytest.mark.parametrize("how", ["cancel", "escape", "close", "reset-then-cancel", "unchanged-apply"])
def test_nothing_is_written_unless_applied(make_dialog, config, saves, how) -> None:
    config.set_deck_override(prefs.REPLAYER, face="deck_that_is_gone")  # a stale name must not be "repaired"
    saves.clear()
    before = Path(config.file).read_bytes()
    dialog = make_dialog()
    dialog.show()
    if how != "unchanged-apply":
        _pick_common_face(dialog, "rodeo_4c")
        _pick(dialog, prefs.HAND_VIEWER, prefs.BACK, prefs.MODE_CUSTOM, "back03")
        dialog.select_section(prefs.REPLAYER)
        dialog.skin_picker.select(f"{skins.PACK_PREFIX}obsidian")
        assert dialog.status_label.text() != "No changes"

    if how == "cancel":
        dialog.cancel_button.click()
    elif how == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    elif how == "close":
        dialog.close()
    elif how == "reset-then-cancel":
        dialog.reset_button.click()
        assert saves == []
        dialog.cancel_button.click()
    else:
        dialog.apply_button.click()

    assert saves == []
    assert Path(config.file).read_bytes() == before
    assert dialog.change is None
    assert config.get_deck_override(prefs.REPLAYER) == ("deck_that_is_gone", None)


def test_reset_touches_only_the_section_on_screen(make_dialog) -> None:
    dialog = make_dialog()
    _pick_common_face(dialog, "rodeo_4c")
    _pick(dialog, prefs.HAND_VIEWER, prefs.FACE, prefs.MODE_CUSTOM, "goodall")
    dialog.select_section(prefs.REPLAYER)
    dialog.skin_picker.select(f"{skins.PACK_PREFIX}obsidian")
    _pick(dialog, prefs.REPLAYER, prefs.BACK, prefs.MODE_CUSTOM, "back03")

    dialog.reset_button.click()

    assert dialog.draft.skin is None
    assert dialog.draft.custom(prefs.REPLAYER, prefs.BACK) is None
    assert dialog.draft.shared_face == "rodeo_4c", "another section's edit survives"
    assert dialog.draft.custom(prefs.HAND_VIEWER, prefs.FACE) == "goodall"
    dialog.select_section(COMMON)
    dialog.reset_button.click()
    assert dialog.draft.shared_face == dialog.saved.shared_face


# -- applying: one save, and every view of the setting agrees ---------------------------------------------------------


def test_apply_writes_once_and_memory_xml_and_a_fresh_start_agree(make_dialog, config, saves) -> None:
    received: list[settings.AppearanceChange] = []
    appearance_bus.subscribe(received.append)
    dialog = make_dialog()
    _pick_common_face(dialog, "rodeo_4c")
    dialog.editors[prefs.HAND_VIEWER].common_button.click()
    dialog.editors[prefs.TOUR_HAND_VIEWER].common_button.click()
    dialog.select_section(prefs.REPLAYER)
    dialog.skin_picker.select(f"{skins.PACK_PREFIX}obsidian")
    expected = dialog.draft

    dialog.apply_button.click()

    assert saves == [1]
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert received and received[-1] is dialog.change
    assert set(dialog.change.screens) == set(prefs.SCREENS) | {settings.TABLE}
    fresh = Configuration.Config(file=config.file)
    for current in (config, fresh):
        assert settings.read_draft(current) == expected
        for screen in prefs.SCREENS:
            assert prefs.resolve_deck_choice(current, screen).face == "rodeo_4c", screen
    appearance_bus.bus().changed.disconnect(received.append)


def test_the_status_lists_the_screens_a_change_reaches_before_apply(make_dialog) -> None:
    dialog = make_dialog()
    assert dialog.hud_effect_label.isHidden()

    _pick_common_face(dialog, "rodeo_4c")

    assert dialog.status_label.text() == "Apply changes: HUD, Replayer"
    assert not dialog.hud_effect_label.isHidden()
    assert "the next time it starts" in dialog.hud_effect_label.text()
    assert "Rodeo 4C" in dialog.usage_labels[prefs.HUD].text()
    assert "Simple" in dialog.usage_labels[prefs.HAND_VIEWER].text(), "the lists keep their current behaviour"
    assert dialog.usage_labels[prefs.HAND_VIEWER].text() == "Simple · Back 04 (current behaviour, built-in default)"


def test_keeping_the_hud_keeps_its_saved_cards(make_dialog, config) -> None:
    dialog = make_dialog()
    hud_before = prefs.resolve_deck_choice(config, prefs.HUD)
    _pick_common_face(dialog, "rodeo_4c")
    assert dialog.keep_hud_box.isVisibleTo(dialog)

    dialog.keep_hud_box.setChecked(True)

    assert dialog.status_label.text() == "Apply changes: Replayer"
    dialog.apply_button.click()
    assert prefs.resolve_deck_choice(config, prefs.HUD) == hud_before
    assert prefs.resolve_deck_choice(config, prefs.REPLAYER).face == "rodeo_4c"


def test_keeping_the_hud_also_covers_later_common_deck_edits(make_dialog, config) -> None:
    hud_before = prefs.resolve_deck_choice(config, prefs.HUD)
    dialog = make_dialog()
    _pick_common_face(dialog, "rodeo_4c")
    dialog.keep_hud_box.setChecked(True)

    picker = dialog.common_picker
    picker.back_list.setCurrentRow(picker._row_of(picker.back_list, "back03"))

    assert dialog.keep_hud_box.isChecked()
    assert dialog.draft.shared_back == "back03"
    assert dialog.draft.effective(prefs.HUD, prefs.BACK).value == hud_before.back
    assert dialog.status_label.text() == "Apply changes: Replayer"
    dialog.apply_button.click()
    assert prefs.resolve_deck_choice(config, prefs.HUD) == hud_before
    assert config.get_hud_ui_parameters()["card_back"] == "back03"


def test_unkeeping_the_hud_restores_only_what_keeping_pinned(make_dialog) -> None:
    dialog = make_dialog()
    _pick_common_face(dialog, "rodeo_4c")
    dialog.keep_hud_box.setChecked(True)
    assert dialog.draft.mode(prefs.HUD, prefs.FACE) == prefs.MODE_CUSTOM

    dialog.keep_hud_box.setChecked(False)

    assert dialog.draft.mode(prefs.HUD, prefs.FACE) == dialog.saved.mode(prefs.HUD, prefs.FACE)
    assert dialog.draft.effective(prefs.HUD, prefs.FACE).value == "rodeo_4c"


def test_resetting_the_common_deck_keeps_the_hud_sections_own_edits(make_dialog) -> None:
    dialog = make_dialog()
    _pick(dialog, prefs.HUD, prefs.FACE, prefs.MODE_CUSTOM, "goodall")
    dialog.select_section(COMMON)

    dialog.reset_button.click()

    assert dialog.draft.custom(prefs.HUD, prefs.FACE) == "goodall"


def test_resetting_the_common_deck_undoes_the_hud_it_kept(make_dialog) -> None:
    dialog = make_dialog()
    _pick(dialog, prefs.HUD, prefs.BACK, prefs.MODE_CUSTOM, "back03")
    _pick_common_face(dialog, "rodeo_4c")
    dialog.keep_hud_box.setChecked(True)

    dialog.reset_button.click()

    assert dialog.draft.shared_face == dialog.saved.shared_face
    assert dialog.draft.mode(prefs.HUD, prefs.FACE) == dialog.saved.mode(prefs.HUD, prefs.FACE)
    assert dialog.draft.custom(prefs.HUD, prefs.BACK) == "back03", "the HUD section's edit stays"
    assert not dialog.keep_hud_box.isChecked()


def test_a_custom_hud_choice_is_never_touched_by_the_common_deck(make_dialog, config) -> None:
    config.set_deck_override(prefs.HUD, face="jumbo_4c", back="back03")
    dialog = make_dialog()
    _pick_common_face(dialog, "rodeo_4c")

    dialog.apply_button.click()

    assert prefs.resolve_deck_choice(config, prefs.HUD) == prefs.DeckChoice("jumbo_4c", "back03")


def test_a_failed_save_is_reported_and_keeps_the_draft_open(make_dialog, config, monkeypatch) -> None:
    before = Path(config.file).read_bytes()
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text, *args: warnings.append(text))
    monkeypatch.setattr(Configuration, "_replace_with", MagicMock(side_effect=OSError("read-only")))
    dialog = make_dialog()
    _pick(dialog, prefs.HAND_VIEWER, prefs.FACE, prefs.MODE_CUSTOM, "goodall")
    draft = dialog.draft

    dialog.apply_button.click()

    assert warnings and "read-only" in warnings[0]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.draft == draft
    assert settings.read_draft(config) == dialog.saved
    assert Path(config.file).read_bytes() == before


def test_the_felt_and_the_cards_are_applied_independently(make_dialog, config) -> None:
    config.set_replayer_skin(f"{skins.PACK_PREFIX}obsidian")
    dialog = make_dialog(prefs.REPLAYER)
    _pick(dialog, prefs.REPLAYER, prefs.FACE, prefs.MODE_CUSTOM, "goodall")
    dialog.apply_button.click()
    assert dialog.change.screens == (prefs.REPLAYER,)
    assert skins.saved_skin(config) == f"{skins.PACK_PREFIX}obsidian"

    dialog = make_dialog(prefs.REPLAYER)
    dialog.skin_picker.select(None)
    dialog.apply_button.click()
    assert dialog.change.screens == (settings.TABLE,)
    assert prefs.resolve_deck_choice(config, prefs.REPLAYER).face == "goodall"


def test_the_obsidian_artist_is_credited(make_dialog) -> None:
    dialog = make_dialog(prefs.REPLAYER)
    dialog.skin_picker.select(f"{skins.PACK_PREFIX}obsidian")

    assert dialog.skin_credit.text() == "Artwork by Beezus Fuffoon"
    assert skin_credit(None) == ""
    assert dialog.skin_credit.textFormat() == Qt.TextFormat.PlainText
    dialog.skin_picker.select(None)
    assert dialog.skin_credit.isHidden()


def test_a_local_credit_is_one_short_line_of_plain_text(tmp_path) -> None:
    (tmp_path / "README.md").write_text("**Drawn by <img src=x>.**\n**Drawn by Ann\nBob.**\n", encoding="utf-8")
    assert skin_credit(tmp_path) == ""
    (tmp_path / "README.md").write_text("**Drawn by " + "x" * 200 + ".**", encoding="utf-8")
    assert skin_credit(tmp_path) == ""


def test_the_local_folder_and_the_developer_override_are_kept(make_dialog, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(skins.SKIN_ENV, str(tmp_path))
    dialog = make_dialog(prefs.REPLAYER)

    assert not dialog.skin_picker.override_label.isHidden()
    assert dialog.skin_picker.folder_button.isEnabled()


# -- keyboard and width -----------------------------------------------------------------------------------------------


def test_every_section_and_control_is_reachable_by_keyboard(make_dialog) -> None:
    dialog = make_dialog()
    dialog.show()
    dialog.nav.setFocus()

    for row, section in enumerate(SECTIONS):
        dialog.nav.setCurrentRow(row)
        assert dialog.current_section() == section
    for editor in dialog.editors.values():
        for combo in editor.combos.values():
            assert combo.focusPolicy() & Qt.FocusPolicy.TabFocus
            assert combo.accessibleName()
    assert dialog.nav.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert dialog.apply_button.isDefault()


@pytest.mark.parametrize("language", ["english", "french"])
def test_no_section_needs_sideways_scrolling(qtbot, config, language, request) -> None:
    if language == "french":
        request.getfixturevalue("french")
    dialog = CardsTableDialog(config)
    qtbot.addWidget(dialog)
    dialog.show()
    for width in WIDTHS:
        dialog.resize(width, 600)
        QApplication.processEvents()
        assert dialog.width() <= width
        for section in SECTIONS:
            dialog.select_section(section)
            QApplication.processEvents()
            area = dialog.stack.currentWidget()
            assert isinstance(area, QScrollArea)
            assert area.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            page = dialog.pages[section]
            assert page.minimumSizeHint().width() <= area.viewport().width(), (language, width, section)
        for button in (dialog.reset_button, dialog.cancel_button, dialog.apply_button):
            assert button.width() >= button.sizeHint().width(), (language, width, button.text())
    if language == "french":
        assert dialog.windowTitle() == "Cartes et table"


# -- the open views ---------------------------------------------------------------------------------------------------


def _build_viewer(viewer_cls, config):
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        return viewer_cls(config, MagicMock(), None)


def test_an_open_hand_list_redraws_in_place_and_keeps_its_rows(qtbot, config) -> None:
    from PySide6.QtGui import QStandardItem

    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    viewer = _build_viewer(GuiHandViewer, config)
    qtbot.addWidget(viewer)
    images = viewer.cardImages
    columns = len(viewer.colnum)
    for hole, runs in (("As Kh", [["2c", "3d", "4h", "5s", "6c"], ["2c", "3d", "4h", "Ts", "Jc"]]), ("Qd Jc", [[]])):
        row = [QStandardItem("") for _column in range(columns)]
        row[viewer.colnum["Street0"]].setData(hole, Qt.ItemDataRole.UserRole + 1)
        board = row[viewer.colnum["Street1-4"]]
        board.setData(" ".join(card for run in runs for card in run), Qt.ItemDataRole.UserRole + 1)
        board.setData(runs, Qt.ItemDataRole.UserRole + 3)
        viewer.model.appendRow(row)
    viewer.view.selectionModel().setCurrentIndex(
        viewer.filterModel.index(1, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect
    )
    resets: list[int] = []
    viewer.model.modelReset.connect(lambda: resets.append(1))
    old_face = viewer.cardImages[1]

    config.set_deck_override(prefs.HAND_VIEWER, face="goodall")
    change = settings.AppearanceChange(
        general={"hand_viewer_deck_type": "goodall"}, hud_ui={}, screens=(prefs.HAND_VIEWER,), source=config
    )
    viewer.appearance_changed(change)

    assert viewer.deck_instance.deck_type == "goodall"
    assert viewer.cardImages is images, "the preview holds this list: replaced in place"
    assert viewer.cardImages[1] is not old_face
    assert not resets and viewer.model.rowCount() == 2
    assert viewer.view.selectionModel().currentIndex().row() == 1
    board = viewer.model.item(0, viewer.colnum["Street1-4"]).data(Qt.ItemDataRole.DecorationRole)
    assert board.height() == 42 * 2 + 3, "the two runs stay two rows"


def test_an_open_tournament_list_follows_only_its_own_screen(qtbot, config) -> None:
    from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

    viewer = _build_viewer(TourHandViewer, config)
    qtbot.addWidget(viewer)
    deck = viewer.deck_instance

    viewer.appearance_changed(
        settings.AppearanceChange(general={}, hud_ui={}, screens=(prefs.HAND_VIEWER,), source=config)
    )
    assert viewer.deck_instance is deck

    config.set_deck_override(prefs.TOUR_HAND_VIEWER, back="back03")
    viewer.appearance_changed(
        settings.AppearanceChange(general={}, hud_ui={}, screens=(prefs.TOUR_HAND_VIEWER,), source=config)
    )
    assert viewer.deck_instance.card_back == "back03"


def test_a_hand_preview_keeps_its_step_when_the_felt_changes(qtbot, config) -> None:
    from fpdb_3_legacy.hand_preview import HandPreview

    preview = HandPreview(config, [None] * 53)
    qtbot.addWidget(preview)
    preview.canvas.model = object()  # a hand on screen, without building one
    preview.canvas.index = 3
    config.set_replayer_skin(f"{skins.PACK_PREFIX}obsidian")

    preview.refresh_appearance(reload_skin=True)

    assert preview.canvas.index == 3
    assert preview.canvas.skin is not None
