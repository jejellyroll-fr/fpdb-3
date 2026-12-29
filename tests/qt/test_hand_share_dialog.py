"""Offscreen checks for the hand share menu and dialog (#400)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMenu, QScrollArea

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.hand_share_dialog import HandShareDialog, add_share_actions
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

pytestmark = pytest.mark.qt

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"


def parse(config, relative: str):
    return PokerStars(config=config, in_path=str(FIXTURES / relative), autostart=True).getProcessedHands()[0]


def menu_actions(menu: QMenu) -> dict[str, object]:
    return {action.text(): action for action in menu.actions() if action.text()}


def test_the_menu_copies_markdown_to_the_clipboard(qtbot, legacy_config) -> None:
    menu = QMenu()
    add_share_actions(menu, parse(legacy_config, "holdem/cash_nl_6max.txt"))

    actions = menu_actions(menu)
    assert list(actions) == ["Copy as text", "Copy as Markdown", "Copy as Markdown in BB", "Share..."]

    actions["Copy as Markdown in BB"].trigger()
    text = QApplication.clipboard().text()
    assert text.startswith("**NL Hold'em 6-max - $0.50/$1.00 (amounts in BB)**")
    assert "Player1" not in text


def test_the_bb_copy_is_disabled_for_stud(qtbot, legacy_config) -> None:
    menu = QMenu()
    add_share_actions(menu, parse(legacy_config, "stud/7stud.txt"))

    assert not menu_actions(menu)["Copy as Markdown in BB"].isEnabled()


def test_the_dialog_previews_what_it_copies(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)

    assert dialog.preview.toPlainText().startswith("NL Hold'em 6-max - $0.50/$1.00\n")

    dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("bbcode"))
    dialog.anonymize_combo.setCurrentIndex(dialog.anonymize_combo.findData("none"))
    dialog.checks["hand_id"].setChecked(True)

    preview = dialog.preview.toPlainText()
    assert preview.startswith("[b]NL Hold'em")
    assert "Hand #1234567890" in preview
    assert "Player2 wins $95.00" in preview

    dialog.copy()
    assert QApplication.clipboard().text() == preview


def test_the_dialog_saves_to_a_file(qtbot, legacy_config, tmp_path, monkeypatch) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    target = tmp_path / "hand.md"
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target), ""),
    )

    dialog.save()

    assert target.read_text(encoding="utf-8") == dialog.preview.toPlainText()


def test_stud_cannot_pick_big_blinds_in_the_dialog(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "stud/7stud.txt"))
    qtbot.addWidget(dialog)

    bb_index = dialog.amounts_combo.findData("bb")
    assert not dialog.amounts_combo.model().item(bb_index).isEnabled()


def test_the_replayer_shares_the_hand_it_plays(qtbot, importer, fresh_db, legacy_config, tmp_path) -> None:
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
    assert not replayer.shareButton.isEnabled()

    replayer.play_hand(0)

    assert replayer.shareButton.isEnabled()
    assert str(replayer.shared_hand.handid) == "1234567890"


def test_the_replayer_shares_from_the_hero_it_resolved(
    qtbot, importer, fresh_db, legacy_config, tmp_path, monkeypatch
) -> None:
    source = FIXTURES / "holdem" / "cash_nl_6max.txt"
    copy = tmp_path / source.name
    copy.write_bytes(source.read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    # A legacy import that never recorded the hero's seat.
    cursor.execute("UPDATE Hands SET heroSeat = 0")
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    monkeypatch.setattr(GuiReplayer, "_resolve_hero", lambda self, site: "Player1")

    replayer = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.play_hand(0)

    # The hand itself is left as loaded; the hero is passed to the renderer.
    assert replayer.shared_hand.hero == ""
    dialog = HandShareDialog(replayer.shared_hand, hero=replayer.shared_hero)
    qtbot.addWidget(dialog)
    assert "Hero: BTN" in dialog.preview.toPlainText()


def test_a_hand_that_fails_to_load_cannot_be_shared_as_the_previous_one(
    qtbot, importer, fresh_db, legacy_config, tmp_path, monkeypatch
) -> None:
    source = FIXTURES / "holdem" / "cash_nl_6max.txt"
    copy = tmp_path / source.name
    copy.write_bytes(source.read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()

    replayer = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id, hand_id + 1], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.play_hand(0)
    assert replayer.shareButton.isEnabled()

    replayer.play_hand(1)  # no such hand in the database

    assert replayer.shared_hand is None
    assert not replayer.shareButton.isEnabled()


# -- the decision export (#1118) ----------------------------------------------------------------------


def test_the_dialog_lists_every_step_and_exports_the_selected_one(qtbot, legacy_config) -> None:
    hand = parse(legacy_config, "holdem/cash_nl_6max.txt")
    dialog = HandShareDialog(hand)
    qtbot.addWidget(dialog)

    assert dialog.step_combo.count() == len(dialog._model.states)
    assert dialog.step_combo.itemText(0).endswith(f"step 1/{dialog.step_combo.count()}")
    assert dialog.step_combo.currentData() == 0  # no slider here: the first step is chosen
    assert "included" in dialog.decision_status.text()
    assert dialog.copy_decision_button.isEnabled() and dialog.save_png_button.isEnabled()
    assert dialog._png is not None and not dialog._png.image.isNull()
    assert (dialog._png.image.width(), dialog._png.image.height()) == (1280, 800)
    assert not dialog.image_label.pixmap().isNull()


def test_the_end_step_is_labelled_not_included(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)

    dialog.step_combo.setCurrentIndex(dialog.step_combo.count() - 1)

    assert "waits for no action" in dialog.decision_status.text()
    assert not dialog.copy_decision_button.isEnabled()
    assert not dialog.save_png_button.isEnabled()
    assert dialog.image_label.pixmap().isNull()


def test_a_refused_step_is_labelled_with_its_reason(qtbot, legacy_config) -> None:
    """A step whose prefix is refused (#1113/#1117): the dialog says why, fail-closed.

    The regression stud fixture's first frame cuts before the first ante, so its
    prefix reaches no second betting street and the PNG export refuses it.
    """
    regressions = Path(__file__).resolve().parents[2] / "regression-test-files" / "cash" / "Stars" / "Stud"
    hand = PokerStars(
        config=legacy_config,
        in_path=str(regressions / "7-StudHL-USD-0.04-0.08-200911.txt"),
        autostart=True,
    ).getProcessedHands()[0]
    hand.stats.getStats(hand)
    dialog = HandShareDialog(hand)
    qtbot.addWidget(dialog)

    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(0))

    assert "not included" in dialog.decision_status.text()
    assert "second betting street" in dialog.decision_status.text()
    assert not dialog.copy_decision_button.isEnabled()
    assert not dialog.save_png_button.isEnabled()


def test_copy_decision_puts_the_anonymous_forum_copy_in_the_chosen_format(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    dialog.step_combo.setCurrentIndex(4)  # a preflop decision frame
    dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("bbcode"))

    dialog.copy_decision()

    text = QApplication.clipboard().text()
    assert text.startswith("[b]")
    assert "Hero" in text and "Villain" in text
    assert "Player1" not in text  # real names never reach the exported copy


def test_save_png_writes_the_neutral_file_atomically(qtbot, legacy_config, tmp_path, monkeypatch) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    target = tmp_path / "spot.png"
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target), ""),
    )

    dialog.save_png()

    assert target.read_bytes() == dialog._png.png_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["spot.png"]  # no partial file left
    assert str(target) in dialog.decision_status.text()


def test_save_gif_exports_the_selected_anonymous_prefix(qtbot, legacy_config, tmp_path, monkeypatch) -> None:
    from fpdb_3_legacy import replay_gif

    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    dialog.step_combo.setCurrentIndex(4)
    dialog.hero_cards_check.setChecked(False)
    target = tmp_path / "spot.animation"
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target), ""),
    )
    captured = {}

    def fake_export(hand, options, **kwargs):
        captured.update(hand=hand, options=options, kwargs=kwargs)
        return SimpleNamespace(path=tmp_path / "spot.gif", frame_count=1, source_frame_count=1)

    monkeypatch.setattr(replay_gif, "export_gif", fake_export)

    dialog.save_gif()

    assert captured["kwargs"]["filename"] == "spot.gif"
    assert captured["kwargs"]["directory"] == tmp_path
    assert captured["kwargs"]["progress"](0, 1) is None
    safe_hand = captured["hand"]
    options = captured["options"]
    assert options.hero_name == "Hero"
    assert options.hero_cards_visible is False
    assert options.open_streets == (dialog._model.states[dialog._selected_frame()].street,)
    assert str(safe_hand.handid) == "0"
    aliases = [row[1] for row in safe_hand.players]
    assert "Hero" in aliases and any(alias.startswith("Villain ") for alias in aliases)
    assert "Player1" not in aliases and "Player2" not in aliases
    assert "spot.gif" in dialog.decision_status.text()


def test_dialog_previews_the_export_without_reducing_its_saved_resolution(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)

    assert (dialog._png.image.width(), dialog._png.image.height()) == (1280, 800)
    preview = dialog.image_label.pixmap()
    preview_size = preview.deviceIndependentSize()
    assert preview_size.width() <= 320 and preview_size.height() <= 200
    assert preview_size.width() * 5 == preview_size.height() * 8


def test_unchecking_my_cards_changes_the_exported_image(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    dialog.step_combo.setCurrentIndex(4)
    shown_bytes = dialog._png.png_bytes()

    dialog.hero_cards_check.setChecked(False)

    assert "included" in dialog.decision_status.text()
    assert dialog._png.png_bytes() != shown_bytes  # the hero cards turned into backs


def test_keyboard_navigation_reaches_the_decision_controls(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.preview.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert dialog.preview.accessibleName() == "Export preview"

    visited = set()
    focused = dialog.nextInFocusChain()
    while focused is not dialog and focused not in visited:
        visited.add(focused)
        focused = focused.nextInFocusChain()

    for widget in (
        dialog.preview,
        dialog.step_combo,
        dialog.hero_cards_check,
        dialog.copy_decision_button,
        dialog.save_png_button,
        dialog.save_gif_button,
    ):
        assert widget in visited
        assert widget.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_a_narrow_screen_keeps_the_decision_controls_usable(qtbot, legacy_config) -> None:
    dialog = HandShareDialog(parse(legacy_config, "holdem/cash_nl_6max.txt"))
    qtbot.addWidget(dialog)
    dialog.resize(480, 700)
    dialog.show()

    scroll = dialog.findChild(QScrollArea)
    assert scroll is not None
    assert dialog.width() <= 480
    assert scroll.horizontalScrollBar().maximum() == 0
    assert dialog.step_combo.width() > 0
    assert dialog.image_label.width() <= dialog.width()
    for button in (dialog.copy_decision_button, dialog.save_png_button, dialog.save_gif_button):
        assert button.isVisibleTo(dialog)
        scroll.ensureWidgetVisible(button)
        assert scroll.viewport().rect().contains(button.mapTo(scroll.viewport(), button.rect().center()))


def test_a_hidpi_screen_renders_the_preview_at_double_density(  # pylint: disable=unused-argument  # qtbot/legacy_config keep the Qt and config fixtures alive for the subprocess
    qtbot, legacy_config
) -> None:
    """HiDPI is simulated for real: QT_SCALE_FACTOR=2 must be set before QApplication."""
    import os
    import subprocess
    import sys

    repo_root = str(Path(__file__).resolve().parents[2])
    script = (
        f"import sys; sys.path.insert(0, {repo_root!r});"
        "from PySide6.QtWidgets import QApplication;"
        "app = QApplication([]);"
        "from fpdb_3_legacy.hand_share_dialog import HandShareDialog;"
        "from tests.qt.test_hand_share_dialog import parse, FIXTURES;"
        "import fpdb_3_legacy.Configuration as Configuration;"
        "cfg = Configuration.Config();"
        "dlg = HandShareDialog(parse(cfg, 'holdem/cash_nl_6max.txt'));"
        "print(dlg.devicePixelRatioF(), dlg._png.image.width(), dlg._png.image.height(),"
        " dlg.image_label.pixmap().devicePixelRatio())"
    )
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="2")
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(  # nosec B603 - fixed argv (sys.executable full path), no shell
        [sys.executable, "-c", script], capture_output=True, text=True, env=env, timeout=120, check=False
    )
    assert result.returncode == 0, result.stderr
    dpr, width, height, pixmap_dpr = result.stdout.strip().splitlines()[-1].split()
    assert float(dpr) == 2.0
    assert (int(width), int(height)) == (1280, 800)  # export resolution does not follow screen DPR
    assert float(pixmap_dpr) == 2.0


def test_share_clicked_passes_the_selected_step_and_preserves_the_state(
    qtbot, importer, fresh_db, legacy_config, tmp_path, monkeypatch
) -> None:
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
    replayer.review_pane.note.setPlainText("draft note kept across the share")
    captured = {}

    class FakeDialog:
        def __init__(self, hand, parent, hero=None, **kwargs):  # pylint: disable=unused-argument  # parent is part of the real dialog's call signature
            captured["hand"] = hand
            captured["hero"] = hero
            captured.update(kwargs)

        def exec(self):
            captured["exec"] = True

    monkeypatch.setattr("fpdb_3_legacy.GuiReplayer.HandShareDialog", FakeDialog)
    replayer.play_clicked(True)  # playing, so the pause is observable
    assert replayer.playing

    replayer.share_clicked()

    assert captured["exec"] is True
    assert captured["hand"] is replayer.shared_hand
    assert captured["hero"] == replayer.shared_hero
    assert captured["model"] is replayer.replay_model  # the step is passed explicitly (#1118)
    assert captured["frame_index"] == 5
    assert not replayer.playing  # pause-on-dialog reused (#1000)
    assert replayer.stateSlider.value() == 5  # the selected step is preserved
    assert replayer.shared_hand is captured["hand"]  # the current hand is preserved
    assert replayer.review_pane.note.toPlainText() == "draft note kept across the share"  # draft preserved


def test_the_decision_export_honors_the_resolved_hero(qtbot, legacy_config) -> None:
    """A legacy hand with an empty hand.hero still exports with the resolved hero.

    The Replayer resolves the hero from the configuration and passes it to the
    dialog; both decision renderers must label that player Hero and keep their
    hole cards when "Show my cards" is on, without mutating the hand.
    """
    hand = parse(legacy_config, "holdem/cash_nl_6max.txt")
    hero_name = str(hand.players[0][1])
    hand.hero = ""  # a legacy hand records no hero
    dialog = HandShareDialog(hand, hero=hero_name)
    qtbot.addWidget(dialog)
    preflop = next(i for i in range(dialog.step_combo.count()) if dialog.step_combo.itemText(i).startswith("Preflop"))
    dialog.step_combo.setCurrentIndex(preflop)

    plain = dialog._forum.for_format("plain")
    assert "\nHero:" in plain  # the resolved hero is labelled Hero, not Villain N
    assert "Hero [" in plain  # their hole cards ride along when Show-my-cards is on
    assert hand.hero == ""  # the original hand is only read, never mutated

    without_hero = HandShareDialog(hand, hero=None)
    qtbot.addWidget(without_hero)
    without_hero.step_combo.setCurrentIndex(preflop)
    assert without_hero._png.image != dialog._png.image  # the render follows the resolved hero too

    dialog.hero_cards_check.setChecked(False)
    plain_hidden = dialog._forum.for_format("plain")
    assert "\nHero:" in plain_hidden  # the label does not depend on the card option
    assert "Hero [" not in plain_hidden  # the option still hides the cards
