"""Deck selector tests for issues #1183, #1187 and #1820.

Since #1820 the Replayer has no deck combo of its own: each screen's faces and
back are chosen in Configure → Cards and table. The guarantees stay: only
complete, valid sets are offered (#1183), a stale preference shows the deck
actually loaded, the localized names are displayed while the raw id is the
value (#1187), and an edit writes the screen's own choice for that aspect only.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox

from fpdb_3_legacy import appearance_settings, deck_preferences
from fpdb_3_legacy.cards_table_dialog import ScreenDeckEditor, _Inventory, choice_data
from fpdb_3_legacy.deck_picker import back_display_name, deck_display_name

pytestmark = pytest.mark.qt

VALID_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="42" viewBox="0 0 30 42">'
    '<rect width="30" height="42" fill="#ffffff"/></svg>'
)
FACE_TOKENS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")
ALL_SUITS = ("s", "h", "d", "c")


def _make_complete_deck(cards_root: Path, name: str) -> Path:
    deck_dir = cards_root / name
    deck_dir.mkdir(parents=True)
    for suit in ALL_SUITS:
        for token in FACE_TOKENS:
            (deck_dir / f"{suit}_{token}.svg").write_text(VALID_SVG, encoding="utf-8")
    return deck_dir


def _combo_items(combo: QComboBox) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count())]


def _custom_ids(combo: QComboBox) -> list[str]:
    """The raw names of the custom choices, in order (the first items are the modes)."""
    ids = []
    for index in range(combo.count()):
        data = combo.itemData(index)
        if isinstance(data, str) and data.startswith(f"{deck_preferences.MODE_CUSTOM}:"):
            ids.append(data.split(":", 1)[1])
    return ids


def _gfx(tmp_path: Path, *decks: str, broken: str | None = None, backs: tuple[str, ...] = ("back03", "back04")) -> Path:
    cards = tmp_path / "gfx" / "cards"
    cards.mkdir(parents=True, exist_ok=True)
    for name in decks:
        _make_complete_deck(cards, name)
    if broken:
        (_make_complete_deck(cards, broken) / "h_2.svg").unlink()
    if backs:
        (cards / "backs").mkdir()
        for name in backs:
            (cards / "backs" / f"{name}.svg").write_text(VALID_SVG, encoding="utf-8")
    return tmp_path / "gfx"


def _editor(gfx: Path, screen: str = deck_preferences.REPLAYER, **general: str):
    config = SimpleNamespace(graphics_path=str(gfx), general={})
    draft = appearance_settings.AppearanceDraft(general=general, shared_face="simple", shared_back="back04")
    editor = ScreenDeckEditor(config, _Inventory(str(gfx)), screen)
    editor.load(draft)
    return editor, draft


class TestInventory:
    def test_lists_complete_sets_only(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        gfx = _gfx(tmp_path, "simple", "bordered", broken="momoko")
        (gfx / "cards" / "readme").mkdir()
        (gfx / "cards" / "faceDeck0.svg").write_text(VALID_SVG, encoding="utf-8")
        assert _Inventory(str(gfx)).faces == ["bordered", "simple"]

    def test_reports_unknown_when_no_set_is_complete(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        assert _Inventory(str(_gfx(tmp_path, broken="momoko"))).faces == ["unknown"]

    def test_missing_artwork_directory_reports_unknown(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        assert _Inventory(str(tmp_path / "gfx")).faces == ["unknown"]

    def test_a_stale_name_shows_the_deck_actually_loaded(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        inventory = _Inventory(str(_gfx(tmp_path, "simple", broken="momoko")))
        assert inventory.face("momoko") == "simple"
        assert inventory.label(deck_preferences.FACE, "momoko") == deck_display_name("simple")


class TestScreenEditorLists:
    def test_custom_choices_are_the_complete_sets_with_display_names_and_raw_ids(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, _draft = _editor(_gfx(tmp_path, "simple", "bordered", broken="momoko"))
        faces = editor.combos[deck_preferences.FACE]
        assert _custom_ids(faces) == ["bordered", "simple"]
        assert deck_display_name("bordered") in _combo_items(faces)
        assert "bordered" not in _combo_items(faces)  # the display name, not the raw id
        assert _custom_ids(editor.combos[deck_preferences.BACK]) == ["back03", "back04"]
        assert back_display_name("back03") in _combo_items(editor.combos[deck_preferences.BACK])

    def test_the_modes_come_first_and_name_what_they_show(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, _draft = _editor(_gfx(tmp_path, "simple", "bordered"))
        faces = editor.combos[deck_preferences.FACE]
        assert faces.itemData(0) == deck_preferences.MODE_COMMON
        assert faces.itemData(1) == deck_preferences.MODE_CURRENT
        assert deck_display_name("simple") in faces.itemText(0)
        assert faces.currentData() == deck_preferences.MODE_CURRENT  # no setup: the current behaviour

    def test_a_stale_custom_choice_stays_listed_as_stored_and_says_what_is_shown(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, _draft = _editor(_gfx(tmp_path, "simple", broken="momoko"), replayer_deck_type="momoko")
        faces = editor.combos[deck_preferences.FACE]
        assert faces.currentData() == choice_data(deck_preferences.MODE_CUSTOM, "momoko")
        assert deck_display_name("simple") in faces.currentText()  # the fallback actually loaded

    def test_no_complete_set_offers_the_placeholder_by_its_display_name(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, _draft = _editor(_gfx(tmp_path, backs=()))
        faces = editor.combos[deck_preferences.FACE]
        assert _custom_ids(faces) == ["unknown"]
        assert deck_display_name("unknown") in _combo_items(faces)


class TestScreenEditorEdits:
    """An edit reports one screen, one aspect and one mode; loading reports nothing (#1820)."""

    def test_loading_reports_no_edit(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, draft = _editor(_gfx(tmp_path, "simple", "bordered"), replayer_card_back="back03")
        edits: list = []
        editor.edited.connect(lambda *args: edits.append(args))
        editor.load(draft)
        assert edits == []

    def test_a_face_pick_is_a_custom_face_and_leaves_the_back(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, draft = _editor(_gfx(tmp_path, "simple", "bordered"), replayer_card_back="back03")
        edits: list = []
        editor.edited.connect(lambda *args: edits.append(args))
        faces = editor.combos[deck_preferences.FACE]
        faces.setCurrentIndex(faces.findData(choice_data(deck_preferences.MODE_CUSTOM, "bordered")))
        assert edits == [(deck_preferences.REPLAYER, deck_preferences.FACE, deck_preferences.MODE_CUSTOM, "bordered")]
        edited = appearance_settings.with_mode(draft, *edits[0][:3], edits[0][3])
        assert deck_preferences.resolve_deck_choice(edited, deck_preferences.REPLAYER) == deck_preferences.DeckChoice(
            "bordered", "back03"
        )

    def test_use_the_common_deck_asks_for_both_aspects(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, _draft = _editor(_gfx(tmp_path, "simple", "bordered"), screen=deck_preferences.HAND_VIEWER)
        asked: list = []
        editor.follow_common.connect(asked.append)
        editor.common_button.click()
        assert asked == [deck_preferences.HAND_VIEWER]

    def test_the_source_line_says_where_each_aspect_comes_from(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, _draft = _editor(
            _gfx(tmp_path, "simple", "bordered"),
            screen=deck_preferences.HAND_VIEWER,
            hand_viewer_deck_type="bordered",
            deck_share="hand_viewer.back",
        )
        assert editor.source_label.text() == "Faces: custom. Back: common deck."

    def test_one_source_for_both_aspects_is_said_once(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # pixmaps need an application
        editor, _draft = _editor(_gfx(tmp_path, "simple", "bordered"), screen=deck_preferences.HAND_VIEWER)
        assert editor.source_label.text() == "Faces and back: current behaviour, built-in default."
