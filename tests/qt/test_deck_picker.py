"""Tests for the #1187 phase 2 deck picker widget (prepared ahead of wiring).

The widget lists only complete face sets and usable backs (#1183), starts
from the resolved preference of its screen, repaints its preview on every
selection change, and tags the preview canvas with the device pixel ratio
while painting in logical coordinates (#1204 lesson). The module is new in
this branch, so on the unpatched base every test here fails at collection
with an ImportError (red-on-base proof).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QListWidget

from fpdb_3_legacy import Deck, deck_preferences
from fpdb_3_legacy.deck_picker import (
    CARD_H,
    CARD_W,
    GAP,
    MARGIN,
    OVERLAP_STEP,
    PLO_CARDS,
    PREVIEW_CARDS,
    ROW_GAP,
    DeckPickerDialog,
    DeckPickerWidget,
    back_display_name,
    deck_display_name,
)

pytestmark = pytest.mark.qt

REPO_GFX = Path(__file__).resolve().parents[2] / "gfx"

# The preview geometry, recomputed here from the module constants so the
# test does not simply mirror the implementation's arithmetic.
ROW1_W = (len(PREVIEW_CARDS) + 1) * CARD_W + len(PREVIEW_CARDS) * GAP  # five faces + the back
ROW2_W = CARD_W + (len(PLO_CARDS) - 1) * OVERLAP_STEP
LOGICAL_W = MARGIN * 2 + max(ROW1_W, ROW2_W)
LOGICAL_H = MARGIN * 2 + CARD_H * 2 + ROW_GAP


def _config(general: dict[str, Any] | None = None, hud_ui: dict[str, Any] | None = None) -> SimpleNamespace:
    """A duck-typed config: graphics path, general mapping, hud_ui getter."""
    return SimpleNamespace(
        graphics_path=str(REPO_GFX),
        general=general or {},
        get_hud_ui_parameters=lambda: dict(hud_ui or {}),
    )


def _item_ids(list_widget: QListWidget) -> list[str]:
    return [list_widget.item(row).data(Qt.ItemDataRole.UserRole) for row in range(list_widget.count())]


def _capture_pixmaps(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Spy on QLabel.setPixmap: the getter flattens DPR, the setter sees the real canvas."""
    captured: list[Any] = []
    original = QLabel.setPixmap

    def spy(self: QLabel, pixmap: Any) -> None:
        captured.append(pixmap)
        original(self, pixmap)

    monkeypatch.setattr(QLabel, "setPixmap", spy)
    return captured


class TestListsShowOnlyUsableArtwork:
    def test_face_list_shows_complete_sets_only(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        picker = DeckPickerWidget(_config())
        inventory = Deck.scan_deck_inventory(REPO_GFX / "cards")
        assert _item_ids(picker.face_list) == Deck.available_deck_types(inventory)
        assert Deck.PLACEHOLDER_DECK_TYPE not in _item_ids(picker.face_list)  # real sets exist

    def test_back_list_shows_usable_backs_only(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        picker = DeckPickerWidget(_config())
        inventory = Deck.scan_deck_inventory(REPO_GFX / "cards")
        assert inventory.backs  # the shipped artwork has usable backs
        assert _item_ids(picker.back_list) == list(inventory.backs)


class TestInitialSelectionFollowsTheResolver:
    def test_defaults_match_the_current_behaviour(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        picker = DeckPickerWidget(_config())
        assert picker.selected_choice() == (deck_preferences.DEFAULT_FACE, deck_preferences.DEFAULT_BACK)

    def test_per_screen_override_is_preselected(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        config = _config(general={"hand_viewer_deck_type": "goodall", "hand_viewer_card_back": "back03"})
        picker = DeckPickerWidget(config, screen=deck_preferences.HAND_VIEWER)
        assert picker.selected_choice() == ("goodall", "back03")

    def test_opted_in_screen_inherits_the_shared_choice(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        config = _config(
            general={"deck_share": "hand_viewer.all"}, hud_ui={"deck_type": "white", "card_back": "back03"}
        )
        picker = DeckPickerWidget(config, screen=deck_preferences.HAND_VIEWER)
        assert picker.selected_choice() == ("white", "back03")

    def test_a_stale_preference_falls_back_to_a_listed_choice(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        # "back07" does not exist in the shipped artwork (#1183 inventory).
        config = _config(general={"hand_viewer_card_back": "back07"})
        picker = DeckPickerWidget(config, screen=deck_preferences.HAND_VIEWER)
        face, back = picker.selected_choice()
        assert face == deck_preferences.DEFAULT_FACE
        assert back in _item_ids(picker.back_list)


class TestSelectionChangesRepaintAndEmit:
    def test_keyboard_selection_emits_and_repaints(self, qapp, monkeypatch) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        captured = _capture_pixmaps(monkeypatch)
        picker = DeckPickerWidget(_config())
        emitted: list[tuple[str, str]] = []
        picker.choiceChanged.connect(lambda face, back: emitted.append((face, back)))
        before = captured[-1].cacheKey()
        row_before = picker.face_list.currentRow()

        QTest.keyClick(picker.face_list, Qt.Key.Key_Down)

        assert picker.face_list.currentRow() == row_before + 1
        assert emitted, "moving the selection must emit choiceChanged"
        assert emitted[-1] == picker.selected_choice()
        assert captured[-1].cacheKey() != before, "the preview must be repainted"

    def test_set_choice_selects_listed_names_only(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        picker = DeckPickerWidget(_config())
        picker.set_choice("goodall", "back03")
        assert picker.selected_choice() == ("goodall", "back03")
        picker.set_choice("no-such-deck", "back03")
        assert picker.selected_choice() == ("goodall", "back03")  # unknown face ignored

    def test_choice_changed_carries_raw_ids_not_display_names(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        picker = DeckPickerWidget(_config())
        emitted: list[tuple[str, str]] = []
        picker.choiceChanged.connect(lambda face, back: emitted.append((face, back)))
        picker.set_choice("goodall", "back03")
        assert emitted[-1] == ("goodall", "back03")
        assert emitted[-1] != (deck_display_name("goodall"), back_display_name("back03"))


class TestPreviewCanvasIsHiDpiCorrect:
    def test_canvas_is_dpr_tagged_at_logical_size(self, qapp, monkeypatch) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        captured = _capture_pixmaps(monkeypatch)
        _picker = DeckPickerWidget(_config())  # kept alive: the spy captures its canvas
        canvas = captured[-1]
        assert canvas.devicePixelRatio() == pytest.approx(1.0)
        assert (canvas.width(), canvas.height()) == (LOGICAL_W, LOGICAL_H)

    def test_canvas_scales_physical_size_with_the_dpr(self, qapp, monkeypatch) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        captured = _capture_pixmaps(monkeypatch)
        picker = DeckPickerWidget(_config())
        monkeypatch.setattr(picker, "devicePixelRatioF", lambda: 2.0)
        picker.set_choice("goodall", "back04")  # triggers a preview rebuild
        canvas = captured[-1]
        assert canvas.devicePixelRatio() == pytest.approx(2.0)
        assert (canvas.width(), canvas.height()) == (LOGICAL_W * 2, LOGICAL_H * 2)

    def test_repeated_renders_are_deterministic(self, qapp, monkeypatch) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        captured = _capture_pixmaps(monkeypatch)
        picker = DeckPickerWidget(_config())
        picker.set_choice("goodall", "back04")
        first = captured[-1].toImage()
        picker.set_choice("simple", "back04")
        picker.set_choice("goodall", "back04")
        second = captured[-1].toImage()
        assert first == second


class TestAccessibilityAndDisplayNames:
    def test_every_control_has_an_accessible_name(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        picker = DeckPickerWidget(_config())
        for widget in (picker.face_list, picker.back_list, picker.preview):
            assert widget.accessibleName()
            assert widget.accessibleDescription()

    def test_accessible_names_reuse_existing_msgids(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        """The face list and preview reuse the replayer selector's msgids (#1187 audit).

        Pinning the English source strings keeps the reuse visible: a new
        near-duplicate msgid would fail here and add translator work.
        """
        picker = DeckPickerWidget(_config())
        assert picker.face_list.accessibleName() == "Card deck"
        assert picker.preview.accessibleName() == "Current card deck preview"

    def test_display_names_translate_and_fall_back_to_the_raw_id(self) -> None:
        assert deck_display_name("simple") == "Simple"
        assert back_display_name("back04") == "Back 04"
        assert deck_display_name("no-such-deck") == "no-such-deck"
        assert back_display_name("no-such-back") == "no-such-back"


class TestDeckPickerDialog:
    """The modal dialog wrapping the picker (#1187): OK applies, Cancel discards, Reset asks."""

    def test_dialog_wraps_the_picker_with_three_buttons(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        dialog = DeckPickerDialog(_config())
        assert dialog.windowTitle() == "Card deck"  # reuses the existing msgid
        assert dialog.isModal()
        assert dialog.ok_button.text() == "OK"  # reuses the existing msgid
        assert dialog.cancel_button.text() == "Cancel"  # reuses the existing msgid
        assert dialog.reset_button.text() == "Reset"
        assert isinstance(dialog.picker, DeckPickerWidget)

    def test_ok_emits_the_selected_choice_and_accepts(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        dialog = DeckPickerDialog(_config())
        emitted: list[tuple[str, str]] = []
        dialog.applied.connect(lambda face, back: emitted.append((face, back)))
        dialog.picker.set_choice("goodall", "back03")
        dialog.ok_button.click()
        assert emitted == [("goodall", "back03")]
        assert dialog.result() == QDialog.DialogCode.Accepted

    def test_cancel_rejects_without_emitting(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        dialog = DeckPickerDialog(_config())
        emitted: list[tuple[str, str]] = []
        dialog.applied.connect(lambda face, back: emitted.append((face, back)))
        dialog.picker.set_choice("goodall", "back03")
        dialog.cancel_button.click()
        assert not emitted  # cancel discards: nothing is applied
        assert dialog.result() == QDialog.DialogCode.Rejected

    def test_reset_emits_and_stays_open(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        dialog = DeckPickerDialog(_config())
        resets: list[int] = []
        dialog.reset_requested.connect(lambda: resets.append(1))
        dialog.reset_button.click()
        assert resets == [1]
        assert dialog.result() != QDialog.DialogCode.Accepted  # stays open for the re-resolved choice

    def test_initial_selection_follows_the_screen_resolver(self, qapp) -> None:  # pylint: disable=unused-argument  # a widget needs an application
        config = _config(general={"replayer_deck_type": "goodall", "replayer_card_back": "back03"})
        dialog = DeckPickerDialog(config, screen=deck_preferences.REPLAYER)
        assert dialog.picker.selected_choice() == ("goodall", "back03")
