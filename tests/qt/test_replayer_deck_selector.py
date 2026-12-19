"""Deck selector tests for issues #1183 and #1187.

The replayer's deck combo must list complete, valid sets only (#1183), show
the deck actually loaded when a stale preference resolves to a fallback, and
— since #1187 — display the localized deck names while keeping the raw id as
the underlying value, and persist a switch as a per-screen override by
default (the shared hud_ui node only when « apply to all screens » is
checked).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QCheckBox, QComboBox

from fpdb_3_legacy import deck_preferences
from fpdb_3_legacy.deck_picker import deck_display_name
from fpdb_3_legacy.GuiReplayer import GuiReplayer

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


class _FakeReplayer:  # pylint: disable=invalid-name  # the replayer's own attribute names
    """A minimal stand-in carrying only what the selector methods touch."""

    _available_deck_types = GuiReplayer._available_deck_types
    _populate_deck_selector = GuiReplayer._populate_deck_selector

    def __init__(self, graphics_path: Path, deck_type: str) -> None:
        self.conf = SimpleNamespace(graphics_path=str(graphics_path))
        self.deckType = deck_type
        self.deckTypeCombo = QComboBox()


def _combo_items(combo: QComboBox) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count())]


def _combo_ids(combo: QComboBox) -> list[str]:
    return [combo.itemData(i) for i in range(combo.count())]


class TestAvailableDeckTypes:
    def test_lists_complete_sets_only(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        _make_complete_deck(cards, "bordered")
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        (cards / "backs").mkdir()
        (cards / "readme").mkdir()
        (cards / "faceDeck0.svg").write_text(VALID_SVG, encoding="utf-8")
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        assert replayer._available_deck_types() == ["bordered", "simple"]

    def test_reports_unknown_when_no_set_is_complete(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        replayer = _FakeReplayer(tmp_path / "gfx", "momoko")
        assert replayer._available_deck_types() == ["unknown"]

    def test_missing_artwork_directory_reports_unknown(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        assert replayer._available_deck_types() == ["unknown"]


class TestPopulateDeckSelector:
    def test_stale_preference_shows_the_deck_actually_loaded(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        replayer = _FakeReplayer(tmp_path / "gfx", "momoko")
        replayer._populate_deck_selector()
        assert replayer.deckType == "simple"
        assert replayer.deckTypeCombo.currentData() == "simple"
        assert _combo_ids(replayer.deckTypeCombo) == ["simple"]

    def test_valid_preference_is_kept_and_incomplete_sets_stay_hidden(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        _make_complete_deck(cards, "bordered")
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        replayer = _FakeReplayer(tmp_path / "gfx", "bordered")
        replayer._populate_deck_selector()
        assert replayer.deckType == "bordered"
        assert replayer.deckTypeCombo.currentData() == "bordered"
        assert _combo_ids(replayer.deckTypeCombo) == ["bordered", "simple"]

    def test_no_complete_set_shows_the_unknown_placeholder(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        cards.mkdir(parents=True)
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        replayer._populate_deck_selector()
        assert replayer.deckType == "unknown"
        assert replayer.deckTypeCombo.currentData() == "unknown"
        assert _combo_ids(replayer.deckTypeCombo) == ["unknown"]


class TestComboShowsLocalizedNames:
    """The combo displays the picker's localized names; the raw id is the value (#1187)."""

    def test_items_carry_the_display_name_and_the_raw_id(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        _make_complete_deck(cards, "bordered")
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        replayer._populate_deck_selector()
        assert _combo_ids(replayer.deckTypeCombo) == ["bordered", "simple"]
        assert _combo_items(replayer.deckTypeCombo) == [deck_display_name("bordered"), deck_display_name("simple")]
        assert _combo_items(replayer.deckTypeCombo) != _combo_ids(replayer.deckTypeCombo)  # display ≠ raw id
        assert replayer.deckTypeCombo.currentData() == "simple"
        assert replayer.deckTypeCombo.currentText() == deck_display_name("simple")

    def test_the_placeholder_gets_its_display_name(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        cards.mkdir(parents=True)
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        replayer._populate_deck_selector()
        assert _combo_items(replayer.deckTypeCombo) == [deck_display_name("unknown")]
        assert _combo_ids(replayer.deckTypeCombo) == ["unknown"]


def _noop() -> None:
    pass


class _SwitchFake:  # pylint: disable=invalid-name,too-many-instance-attributes  # names mirror GuiReplayer's
    """A stand-in carrying what the switch and its persistence touch."""

    _deck_type_changed = GuiReplayer._deck_type_changed
    _persist_deck_choice = GuiReplayer._persist_deck_choice

    def __init__(self, graphics_path: Path, deck_type: str, with_override_setter: bool = True) -> None:
        self.conf = SimpleNamespace(graphics_path=str(graphics_path), general={})
        self.deckType = deck_type
        self.deckBack = deck_preferences.DEFAULT_BACK
        self.deckShareAll = QCheckBox()
        self.overrides: list[tuple[str, str | None]] = []
        self.shared: list[str] = []
        if with_override_setter:
            self.conf.set_deck_override = lambda screen, face=None: self.overrides.append((screen, face))
        self.conf.set_deck_type = self.shared.append
        self.cardImages = None
        self.deck_inst = None  # built by _deck_type_changed
        self.canvas = SimpleNamespace(update=_noop)
        self.window_updates = 0

    def update(self) -> None:
        self.window_updates += 1

    def _update_deck_preview(self) -> None:
        pass  # the preview itself is tested in test_replayer_deck_preview.py


def _two_decks(tmp_path: Path) -> Path:
    cards = tmp_path / "gfx" / "cards"
    _make_complete_deck(cards, "simple")
    _make_complete_deck(cards, "bordered")
    backs = cards / "backs"
    backs.mkdir()
    for name in ("back03", "back04"):
        (backs / f"{name}.svg").write_text(VALID_SVG, encoding="utf-8")
    return tmp_path / "gfx"


class TestDeckChoicePersistence:
    """Where a combo switch is persisted (#1187): override by default, shared node on opt-in."""

    def test_switch_writes_the_per_screen_override_by_default(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake._deck_type_changed("bordered")
        assert fake.overrides == [(deck_preferences.REPLAYER, "bordered")]
        assert not fake.shared  # the shared hud_ui node is untouched
        assert fake.deckType == "bordered"
        assert fake.deck_inst.deck_type == "bordered"

    def test_share_all_writes_the_shared_node_and_clears_the_local_override(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.deckShareAll.setChecked(True)
        fake._deck_type_changed("bordered")
        assert fake.shared == ["bordered"]
        assert fake.overrides == [(deck_preferences.REPLAYER, None)]  # the local face override is cleared
        assert fake.deck_inst.deck_type == "bordered"

    def test_a_conf_without_the_override_setter_keeps_the_shared_path(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple", with_override_setter=False)
        fake._deck_type_changed("bordered")
        assert fake.shared == ["bordered"]
        assert not fake.overrides

    def test_the_back_is_an_independent_aspect(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """Writing the face never disturbs the back (#1187): it re-resolves on its own."""
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.conf.general["replayer_card_back"] = "back03"  # a configured back override
        fake._deck_type_changed("bordered")
        assert fake.overrides == [(deck_preferences.REPLAYER, "bordered")]  # face only
        assert fake.conf.general["replayer_card_back"] == "back03"  # untouched
        assert fake.deckBack == "back03"  # the deck is built with the resolved back
        assert fake.deck_inst.card_back == "back03"

    def test_switching_to_the_same_deck_is_a_no_op(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake._deck_type_changed("simple")
        assert not fake.overrides
        assert not fake.shared
