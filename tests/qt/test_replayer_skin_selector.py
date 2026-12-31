"""Choosing the replayer's table skin: saved, previewed, reset, and never losing the hand (#1114).

Since #1820 the choice is made in Configure → Cards and table, opened from the Replayer's single shortcut.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from fpdb_3_legacy import Configuration, deck_preferences
from fpdb_3_legacy import replay_skin_preferences as preferences
from fpdb_3_legacy.cards_table_dialog import CardsTableDialog, choice_data
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.replay_skin_picker import ReplaySkinDialog
from fpdb_3_legacy.replay_skin_renderer import load_skin_renderer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

CASH_HAND = Path(__file__).resolve().parents[1] / "fixtures/hands/pokerstars/holdem/cash_nl_6max.txt"


def _layer(box: str, body: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}">{body}</svg>'


def _skin(folder: Path, colour: str = "#8a1f5c") -> Path:
    """A partial skin: a felt, its shape, and an active seat."""
    folder.mkdir(parents=True, exist_ok=True)
    felt = f'<rect width="1200" height="620" rx="310" fill="{colour}"/>'
    (folder / "table_felt.svg").write_text(_layer("0 0 1200 620", felt), encoding="utf-8")
    active = '<rect width="240" height="88" rx="12" fill="#3a2a10" stroke="#ffcc55" stroke-width="5"/>'
    (folder / "player_active_frame.svg").write_text(_layer("0 0 240 88", active), encoding="utf-8")
    (folder / "skin.json").write_text(json.dumps({"felt_shape": "stadium"}), encoding="utf-8")
    return folder


@pytest.fixture(autouse=True)
def _no_developer_skin(monkeypatch) -> None:
    monkeypatch.delenv(preferences.SKIN_ENV, raising=False)


@pytest.fixture
def legacy_config(legacy_config, tmp_path):
    """The shared configuration, saved to a copy: these tests write the preference."""
    copy = tmp_path / "HUD_config.xml"
    shutil.copyfile(legacy_config.file, copy)
    legacy_config.file = str(copy)
    return legacy_config


@pytest.fixture
def make_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    copy = tmp_path / "hand.txt"
    copy.write_bytes(CASH_HAND.read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT MAX(id) FROM Hands")
    hand_id = int(cursor.fetchone()[0])

    def build(config=legacy_config) -> GuiReplayer:
        widget = GuiReplayer(config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        widget.resize(1300, 900)
        QApplication.processEvents()  # the layout settles once, before any comparison
        return widget

    return build


def _table(replayer: GuiReplayer) -> QImage:
    """The table as the canvas paints it."""
    image = QImage(replayer.canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    replayer.paint_canvas(image)
    return image


# -- the choice, in the replayer: through Configure → Cards and table (#1820) ------------------------------------


def _through_preferences(replayer: GuiReplayer, action) -> CardsTableDialog:
    """Open the Replayer's shortcut, do ``action`` in the dialog, then Apply."""
    seen: list[CardsTableDialog] = []

    def run(dialog: CardsTableDialog) -> int:
        seen.append(dialog)
        action(dialog)
        dialog.apply_button.click()
        return dialog.result()

    with patch.object(CardsTableDialog, "exec", run):
        replayer.open_cards_table()
    return seen[0]


def _apply_skin(replayer: GuiReplayer, value: str | None) -> CardsTableDialog:
    return _through_preferences(replayer, lambda dialog: dialog.skin_picker.select(value))


def test_a_choice_survives_a_restart(make_replayer, legacy_config, tmp_path) -> None:
    replayer = make_replayer()
    builtin = _table(replayer)

    _apply_skin(replayer, str(_skin(tmp_path / "skin")))

    chosen = _table(replayer)
    assert chosen != builtin
    reopened = make_replayer(Configuration.Config(file=legacy_config.file))
    assert reopened._replay_skin() is not None
    assert _table(reopened) == chosen


def test_the_builtin_table_comes_back(make_replayer, legacy_config, tmp_path) -> None:
    replayer = make_replayer()
    builtin = _table(replayer)
    _apply_skin(replayer, str(_skin(tmp_path / "skin")))

    _apply_skin(replayer, None)

    assert _table(replayer) == builtin
    assert preferences.SKIN_ATTR not in Path(legacy_config.file).read_text(encoding="utf-8")


def test_the_hand_the_frame_and_the_deck_are_left_alone(make_replayer, legacy_config, tmp_path) -> None:
    replayer = make_replayer()
    replayer.select_frame(4)
    hand = replayer.shared_hand
    deck = (replayer.deckType, replayer.deckBack, legacy_config.get_deck_override("replayer"))

    _apply_skin(replayer, str(_skin(tmp_path / "skin")))

    assert replayer._frame_on_screen() == 4
    assert replayer.shared_hand is hand
    assert (replayer.deckType, replayer.deckBack, legacy_config.get_deck_override("replayer")) == deck


def test_the_deck_leaves_the_skin_alone(make_replayer, legacy_config, tmp_path) -> None:
    replayer = make_replayer()
    folder = str(_skin(tmp_path / "skin"))
    _apply_skin(replayer, folder)

    def pick(dialog: CardsTableDialog) -> None:
        editor = dialog.editors[deck_preferences.REPLAYER]
        combo = editor.combos[deck_preferences.FACE]
        combo.setCurrentIndex(combo.findData(choice_data(deck_preferences.MODE_CUSTOM, "bordered")))

    _through_preferences(replayer, pick)

    assert replayer.deckType == "bordered"
    assert legacy_config.get_replayer_skin() == folder
    assert replayer._replay_skin() is not None


def test_a_skin_that_is_gone_falls_back_and_can_be_reset(make_replayer, legacy_config, tmp_path) -> None:
    folder = _skin(tmp_path / "skin")
    first = make_replayer()
    builtin = _table(first)
    _apply_skin(first, str(folder))
    shutil.rmtree(folder)

    reopened = make_replayer()

    assert _table(reopened) == builtin
    assert legacy_config.get_replayer_skin() == str(folder), "kept: the drive may come back"
    _apply_skin(reopened, None)
    assert legacy_config.get_replayer_skin() is None


def test_the_developer_override_wins_and_is_never_saved(make_replayer, legacy_config, tmp_path, monkeypatch) -> None:
    saved, draft = str(_skin(tmp_path / "saved")), _skin(tmp_path / "draft", "#1f5c8a")
    _apply_skin(make_replayer(), saved)
    monkeypatch.setenv(preferences.SKIN_ENV, str(draft))

    replayer = make_replayer()
    dialog = _through_preferences(replayer, lambda _dialog: None)

    assert not dialog.skin_picker.override_label.isHidden()
    assert replayer._replay_skin().skin.source == draft
    assert "draft" not in Path(legacy_config.file).read_text(encoding="utf-8")


def test_a_preference_that_cannot_be_saved_is_reported_and_not_applied(
    make_replayer, legacy_config, tmp_path, monkeypatch
) -> None:
    """#1820: a failed save is said, keeps the dialog's draft, and nothing pretends it was applied."""
    replayer = make_replayer()
    before = _table(replayer)
    warnings: list[str] = []
    monkeypatch.setattr(legacy_config, "save", MagicMock(side_effect=PermissionError("read-only")))
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text, *args: warnings.append(text))
    folder = str(_skin(tmp_path / "skin"))

    dialog = _apply_skin(replayer, folder)

    assert warnings and "read-only" in warnings[0]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.draft.skin == folder, "the draft is still there to try again"
    assert legacy_config.get_replayer_skin() is None
    assert _table(replayer) == before


def test_the_preview_is_what_ok_gives(make_replayer, tmp_path) -> None:
    """Drawn by the canvas's own code, and without a trace on the table on screen."""
    replayer = make_replayer()
    builtin, hits = _table(replayer), list(replayer.chips.hits)
    folder = _skin(tmp_path / "skin")

    preview = replayer._skin_preview(load_skin_renderer(folder))

    assert _table(replayer) == builtin
    assert list(replayer.chips.hits) == hits
    _apply_skin(replayer, str(folder))
    after = _table(replayer)
    centre = replayer._canvas_layout(replayer._frame_from_state(replayer.states[replayer._frame_on_screen()])).felt_rect
    point = centre.topLeft().toPoint() + centre.bottomRight().toPoint()
    point.setX(round(centre.center().x()))
    point.setY(round(centre.top() + centre.height() * 0.3))
    assert preview.pixel(point * preview.devicePixelRatio()) == after.pixel(point)


def test_the_shortcut_opens_the_replayer_section_on_the_saved_skin(make_replayer, legacy_config, tmp_path) -> None:
    folder = str(_skin(tmp_path / "skin"))
    legacy_config.set_replayer_skin(folder)
    seen = []
    replayer = make_replayer()

    def look_then_reset(dialog: CardsTableDialog) -> None:
        seen.append(
            (dialog.current_section(), dialog.skin_picker.choice(), dialog.skin_picker.preview.pixmap().isNull())
        )
        dialog.reset_button.click()

    _through_preferences(replayer, look_then_reset)

    assert seen == [(deck_preferences.REPLAYER, folder, False)]
    assert legacy_config.get_replayer_skin() is None


# -- the dialog --------------------------------------------------------------------------------------------------


@pytest.fixture
def make_dialog(qtbot, tmp_path):
    def build(saved: str | None = None, **options) -> tuple[ReplaySkinDialog, list, list]:
        painted: list = []

        def paint(skin):
            painted.append(skin)
            image = QImage(QSize(800, 500), QImage.Format.Format_RGB32)
            image.fill(0x336699)
            return image

        dialog = ReplaySkinDialog(str(tmp_path / "gfx"), saved, options.pop("paint", paint), **options)
        qtbot.addWidget(dialog)
        applied: list = []
        dialog.applied.connect(applied.append)
        return dialog, painted, applied

    return build


def _lines(dialog: ReplaySkinDialog) -> list[str]:
    return [dialog.skin_list.item(row).text() for row in range(dialog.skin_list.count())]


def test_the_builtin_table_and_the_shipped_skins_are_offered(make_dialog, tmp_path) -> None:
    _skin(tmp_path / "gfx" / preferences.PACKS_FOLDER / "night-table")
    dialog, _painted, applied = make_dialog()

    assert _lines(dialog) == ["Built-in table", "Night Table"]
    dialog.skin_list.setCurrentRow(1)
    dialog.ok_button.click()

    assert applied == [f"{preferences.PACK_PREFIX}night-table"]


def test_a_partial_skin_says_what_it_draws(make_dialog, tmp_path) -> None:
    dialog, painted, _applied = make_dialog(str(_skin(tmp_path / "skin")))

    assert "felt, active seat" in dialog.status_label.text()
    assert painted[-1] is not None
    assert not dialog.preview.pixmap().isNull()


def test_one_broken_layer_leaves_the_others(make_dialog, tmp_path) -> None:
    folder = _skin(tmp_path / "skin")
    (folder / "table_frame.svg").write_text("<svg broken", encoding="utf-8")

    dialog, _painted, _applied = make_dialog(str(folder))

    assert "felt, active seat" in dialog.status_label.text()


@pytest.mark.parametrize(("make", "expected"), [(False, "not there any more"), (True, "no usable skin file")])
def test_a_folder_that_draws_nothing_is_explained(make_dialog, tmp_path, make: bool, expected: str) -> None:
    folder = tmp_path / "skin"
    if make:
        folder.mkdir()

    dialog, painted, _applied = make_dialog(str(folder))

    assert expected in dialog.status_label.text()
    assert painted[-1] is None
    assert dialog.choice() == str(folder)


def test_a_folder_is_chosen_and_listed_once(make_dialog, tmp_path, monkeypatch) -> None:
    folder = _skin(tmp_path / "skin")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(folder))
    dialog, _painted, applied = make_dialog()

    dialog.folder_button.click()
    dialog.folder_button.click()
    dialog.ok_button.click()

    assert _lines(dialog) == ["Built-in table", "skin"]
    assert applied == [str(folder)]


def test_no_folder_chosen_changes_nothing(make_dialog, monkeypatch) -> None:
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: "")
    dialog, _painted, _applied = make_dialog()

    dialog.folder_button.click()

    assert dialog.choice() is None


def test_cancel_applies_nothing_and_reset_waits_for_ok(make_dialog, tmp_path) -> None:
    dialog, _painted, applied = make_dialog(str(_skin(tmp_path / "skin")))

    dialog.reset_button.click()
    assert dialog.choice() is None
    dialog.cancel_button.click()

    assert applied == []


def test_the_override_is_announced(make_dialog) -> None:
    assert make_dialog()[0].override_label.isHidden()

    dialog, _painted, _applied = make_dialog(overridden=True)

    assert not dialog.override_label.isHidden()
    assert preferences.SKIN_ENV in dialog.override_label.text()


def test_no_hand_open(make_dialog) -> None:
    dialog, _painted, _applied = make_dialog(paint=lambda _skin_renderer: None)

    assert "Open a hand" in dialog.preview.text()
