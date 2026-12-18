"""Deck selector tests for issue #1183.

The replayer's deck combo must list complete, valid sets only, and show the
deck actually loaded when a stale preference resolves to a fallback.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox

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
        assert replayer.deckTypeCombo.currentText() == "simple"
        assert _combo_items(replayer.deckTypeCombo) == ["simple"]

    def test_valid_preference_is_kept_and_incomplete_sets_stay_hidden(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        _make_complete_deck(cards, "bordered")
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        replayer = _FakeReplayer(tmp_path / "gfx", "bordered")
        replayer._populate_deck_selector()
        assert replayer.deckType == "bordered"
        assert replayer.deckTypeCombo.currentText() == "bordered"
        assert _combo_items(replayer.deckTypeCombo) == ["bordered", "simple"]

    def test_no_complete_set_shows_the_unknown_placeholder(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        cards.mkdir(parents=True)
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        replayer._populate_deck_selector()
        assert replayer.deckType == "unknown"
        assert replayer.deckTypeCombo.currentText() == "unknown"
        assert _combo_items(replayer.deckTypeCombo) == ["unknown"]
