"""Unit tests for fpdb_3_legacy.Deck.

A QApplication is required because the Deck constructor builds QPixmap objects.
Without artwork on disk the deck falls back to explicit placeholders (issue
#1183): an "unknown" face and a face-down back, never a silent blank card.
"""

from __future__ import annotations

import logging
import os
import types
from pathlib import Path

import pytest
from PySide6.QtCore import qInstallMessageHandler
from PySide6.QtGui import QColor

from fpdb_3_legacy import Deck

pytestmark = pytest.mark.qt


@pytest.fixture(scope="module")
def _qapp():
    qtwidgets = pytest.importorskip("PySide6.QtWidgets")
    app = qtwidgets.QApplication.instance()
    if app is None:
        app = qtwidgets.QApplication([])
    return app


@pytest.fixture
def deck(_qapp):
    from fpdb_3_legacy.Deck import Deck

    config = types.SimpleNamespace(graphics_path="/tmp/fpdb_test_gfx_does_not_exist")
    return Deck(config)


class TestDeckConstruction:
    def test_all_suits_loaded(self, deck) -> None:
        images = deck.get_all_card_images()
        for suit in ("s", "h", "d", "c"):
            assert suit in images
            assert len(images[suit]) == 13

    def test_card_back_under_key_zero(self, deck) -> None:
        images = deck.get_all_card_images()
        assert 0 in images
        assert images[0] is deck.back()

    def test_custom_dimensions(self, _qapp) -> None:
        from fpdb_3_legacy.Deck import Deck

        config = types.SimpleNamespace(graphics_path="/tmp/fpdb_test_gfx")
        d = Deck(config, deck_type="simple", card_back="back04", width=10, height=14)
        pm = d.card("s", 14)
        assert pm.width() == 10
        assert pm.height() == 14


class TestCardLookup:
    @pytest.mark.parametrize("suit", ["s", "h", "d", "c"])
    @pytest.mark.parametrize("rank", [2, 9, 10, 11, 12, 13, 14])
    def test_card_returns_pixmap(self, deck, suit, rank) -> None:
        pm = deck.card(suit, rank)
        assert pm is not None
        assert pm.width() == 30
        assert pm.height() == 42

    def test_card_invalid_rank_raises(self, deck) -> None:
        with pytest.raises(KeyError):
            deck.card("s", 1)

    def test_card_invalid_suit_raises(self, deck) -> None:
        with pytest.raises((KeyError, TypeError)):
            deck.card("x", 14)


class TestBack:
    def test_back_returns_pixmap(self, deck) -> None:
        assert deck.back() is not None


class TestRank:
    @pytest.mark.parametrize(
        ("token", "expected"),
        [
            ("2", 2),
            ("9", 9),
            ("t", 10),
            ("T", 10),
            ("j", 11),
            ("J", 11),
            ("q", 12),
            ("k", 13),
            ("a", 14),
            ("A", 14),
        ],
    )
    def test_rank_values(self, deck, token, expected) -> None:
        assert deck.rank(token) == expected

    def test_rank_unknown_raises(self, deck) -> None:
        with pytest.raises(KeyError):
            deck.rank("Z")


class TestGetAllCardImages:
    def test_structure(self, deck) -> None:
        images = deck.get_all_card_images()
        # 4 suits + the back image under key 0 == 5 top-level keys
        assert len(images) == 5
        # Each card image must be the same object returned by card()
        assert images["s"][14] is deck.card("s", 14)


# --- Issue #1183: one inventory, validation and safe recovery ----------------

VALID_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="42" viewBox="0 0 30 42">'
    '<rect width="30" height="42" fill="#ffffff"/></svg>'
)
FACE_TOKENS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")
ALL_SUITS = ("s", "h", "d", "c")


def _write_face(deck_dir: Path, suit: str, token: str, content: str = VALID_SVG) -> Path:
    path = deck_dir / f"{suit}_{token}.svg"
    path.write_text(content, encoding="utf-8")
    return path


def _make_complete_deck(cards_root: Path, name: str) -> Path:
    deck_dir = cards_root / name
    deck_dir.mkdir(parents=True)
    for suit in ALL_SUITS:
        for token in FACE_TOKENS:
            _write_face(deck_dir, suit, token)
    return deck_dir


def _make_backs(cards_root: Path, *names: str, content: str = VALID_SVG) -> Path:
    backs = cards_root / "backs"
    backs.mkdir(parents=True, exist_ok=True)
    for name in names:
        (backs / f"{name}.svg").write_text(content, encoding="utf-8")
    return backs


@pytest.fixture
def cards_root(tmp_path: Path) -> Path:
    root = tmp_path / "gfx" / "cards"
    root.mkdir(parents=True)
    return root


def _config_for(cards_root: Path) -> types.SimpleNamespace:
    return types.SimpleNamespace(graphics_path=str(cards_root.parent))


def _make_unreadable(monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
    """Make *target* fail the loader's readability check, even when running as root.

    chmod(0) cannot do that: root reads through the permission bits, so the
    os.access call _is_readable_file makes (Deck.py) is patched for this one
    path instead of relying on the file mode.
    """
    real_access = os.access

    def fake_access(path, mode, *args, **kwargs):
        if Path(path) == target and mode & os.R_OK:
            return False
        return real_access(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "access", fake_access)


class TestInventoryScan:
    """The single inventory scan shared by the selector and the loader."""

    def test_complete_custom_set_is_listed(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "custom")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert inventory.decks == ("custom",)
        assert not inventory.rejected_decks

    def test_one_missing_card_rejects_the_set_and_names_the_face(self, _qapp, cards_root) -> None:
        deck_dir = _make_complete_deck(cards_root, "custom")
        (deck_dir / "h_7.svg").unlink()
        inventory = Deck.scan_deck_inventory(cards_root)
        assert not inventory.decks
        assert inventory.rejected_decks == {"custom": ("h_7.svg",)}

    def test_invalid_xml_rejects_the_set(self, _qapp, cards_root) -> None:
        deck_dir = _make_complete_deck(cards_root, "custom")
        _write_face(deck_dir, "s", "a", content="this is not xml")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert not inventory.decks
        assert "s_a.svg" in inventory.rejected_decks["custom"]

    def test_empty_file_rejects_the_set(self, _qapp, cards_root) -> None:
        deck_dir = _make_complete_deck(cards_root, "custom")
        _write_face(deck_dir, "d", "10", content="")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert not inventory.decks
        assert "d_10.svg" in inventory.rejected_decks["custom"]

    def test_unreadable_file_rejects_the_set(self, _qapp, cards_root, monkeypatch) -> None:
        deck_dir = _make_complete_deck(cards_root, "custom")
        _make_unreadable(monkeypatch, deck_dir / "c_k.svg")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert not inventory.decks
        assert "c_k.svg" in inventory.rejected_decks["custom"]

    def test_extras_and_source_entries_are_ignored(self, _qapp, cards_root) -> None:
        deck_dir = _make_complete_deck(cards_root, "custom")
        (deck_dir / "jk_b.svg").write_text(VALID_SVG, encoding="utf-8")
        (deck_dir / "notes.txt").write_text("joker art", encoding="utf-8")
        (cards_root / "readme").mkdir()
        (cards_root / "faceDeck0.svg").write_text(VALID_SVG, encoding="utf-8")
        (cards_root / "simple_flat_4color.zip").write_text("zip", encoding="utf-8")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert inventory.decks == ("custom",)
        assert not inventory.rejected_decks

    def test_backs_are_checked_separately(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "custom")
        _make_backs(cards_root, "back04")
        (cards_root / "backs" / "back03.svg").write_text("not xml", encoding="utf-8")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert inventory.decks == ("custom",)
        assert inventory.backs == ("back04",)
        assert set(inventory.rejected_backs) == {"back03"}

    def test_unreadable_back_is_rejected(self, _qapp, cards_root, monkeypatch) -> None:
        _make_backs(cards_root, "back04")
        _make_unreadable(monkeypatch, cards_root / "backs" / "back04.svg")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert not inventory.backs
        assert set(inventory.rejected_backs) == {"back04"}

    def test_missing_cards_root_gives_an_empty_inventory(self, _qapp, tmp_path) -> None:
        inventory = Deck.scan_deck_inventory(tmp_path / "nope" / "cards")
        assert not inventory.decks
        assert not inventory.rejected_decks
        assert not inventory.backs
        assert not inventory.rejected_backs


class TestResolution:
    """Stale preferences resolve to a complete deck, with diagnostics."""

    def test_complete_request_is_kept(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "custom")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert Deck.resolve_deck_type(inventory, "custom") == "custom"

    def test_stale_preference_falls_back_to_simple_and_lists_missing_faces(self, _qapp, cards_root, caplog) -> None:
        _make_complete_deck(cards_root, "simple")
        broken = _make_complete_deck(cards_root, "momoko")
        (broken / "h_2.svg").unlink()
        (broken / "s_3.svg").unlink()
        inventory = Deck.scan_deck_inventory(cards_root)
        with caplog.at_level(logging.WARNING, logger="deck"):
            resolved = Deck.resolve_deck_type(inventory, "momoko")
        assert resolved == "simple"
        assert "h_2.svg" in caplog.text
        assert "s_3.svg" in caplog.text

    def test_fallback_uses_the_first_complete_deck_when_simple_is_absent(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "zeta")
        _make_complete_deck(cards_root, "alpha")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert Deck.resolve_deck_type(inventory, "gone") == "alpha"

    def test_missing_fallback_resolves_to_the_explicit_unknown_placeholder(self, _qapp, cards_root) -> None:
        broken = _make_complete_deck(cards_root, "momoko")
        (broken / "h_2.svg").unlink()
        inventory = Deck.scan_deck_inventory(cards_root)
        assert Deck.PLACEHOLDER_DECK_TYPE == "unknown"
        assert Deck.resolve_deck_type(inventory, "momoko") == "unknown"

    def test_available_deck_types_lists_complete_sets_only(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "simple")
        broken = _make_complete_deck(cards_root, "momoko")
        (broken / "h_2.svg").unlink()
        inventory = Deck.scan_deck_inventory(cards_root)
        assert Deck.available_deck_types(inventory) == ["simple"]

    def test_available_deck_types_reports_unknown_when_nothing_is_complete(self, _qapp, cards_root) -> None:
        inventory = Deck.scan_deck_inventory(cards_root)
        assert Deck.available_deck_types(inventory) == ["unknown"]

    def test_card_back_resolution_prefers_the_request_then_the_default(self, _qapp, cards_root) -> None:
        _make_backs(cards_root, "back04", "back03")
        inventory = Deck.scan_deck_inventory(cards_root)
        assert Deck.resolve_card_back(inventory, "back03") == "back03"
        assert Deck.resolve_card_back(inventory, "missing") == "back04"

    def test_card_back_resolution_without_any_valid_back_returns_none(self, _qapp, tmp_path) -> None:
        root = tmp_path / "gfx" / "cards"
        root.mkdir(parents=True)
        inventory = Deck.scan_deck_inventory(root)
        assert Deck.resolve_card_back(inventory, "back04") is None


class TestDeckRecovery:
    """The loader recovers safely from invalid faces, backs and fallbacks."""

    def test_complete_custom_set_loads_for_real(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "custom")
        _make_backs(cards_root, "back04")
        deck = Deck.Deck(_config_for(cards_root), deck_type="custom")
        assert deck.deck_type == "custom"
        assert deck.card_back == "back04"
        assert not deck.placeholders_used
        assert deck.card("s", 14).toImage().pixelColor(0, 0) == QColor("#ffffff")
        assert deck.back().toImage().pixelColor(0, 0) == QColor("#ffffff")

    def test_incomplete_requested_deck_falls_back_to_a_complete_one(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "simple")
        broken = _make_complete_deck(cards_root, "momoko")
        (broken / "h_2.svg").unlink()
        _make_backs(cards_root, "back04")
        deck = Deck.Deck(_config_for(cards_root), deck_type="momoko")
        assert deck.deck_type == "simple"
        assert not deck.placeholders_used
        assert deck.card("s", 14).toImage().pixelColor(0, 0) == QColor("#ffffff")

    def test_invalid_xml_face_falls_back_to_a_complete_deck(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "simple")
        broken = _make_complete_deck(cards_root, "momoko")
        _write_face(broken, "s", "a", content="not xml")
        _make_backs(cards_root, "back04")
        deck = Deck.Deck(_config_for(cards_root), deck_type="momoko")
        assert deck.deck_type == "simple"
        assert not deck.placeholders_used

    def test_empty_face_file_falls_back_to_a_complete_deck(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "simple")
        broken = _make_complete_deck(cards_root, "momoko")
        _write_face(broken, "c", "k", content="")
        _make_backs(cards_root, "back04")
        deck = Deck.Deck(_config_for(cards_root), deck_type="momoko")
        assert deck.deck_type == "simple"
        assert not deck.placeholders_used

    def test_unreadable_back_falls_back_to_a_valid_back(self, _qapp, cards_root, monkeypatch) -> None:
        _make_complete_deck(cards_root, "simple")
        _make_backs(cards_root, "back04", "back03")
        _make_unreadable(monkeypatch, cards_root / "backs" / "back03.svg")
        deck = Deck.Deck(_config_for(cards_root), deck_type="simple", card_back="back03")
        assert deck.deck_type == "simple"
        assert deck.card_back == "back04"
        assert not deck.placeholders_used

    def test_no_valid_back_uses_the_face_down_placeholder(self, _qapp, cards_root) -> None:
        _make_complete_deck(cards_root, "simple")
        _make_backs(cards_root, "back04", content="not xml")
        deck = Deck.Deck(_config_for(cards_root), deck_type="simple", card_back="back04")
        assert deck.deck_type == "simple"
        assert deck.card_back is None
        assert deck.placeholders_used
        # the faces are still the real artwork
        assert deck.card("s", 14).toImage().pixelColor(0, 0) == QColor("#ffffff")
        # the back is an explicit face-down placeholder, never a face
        assert deck.back().toImage().pixelColor(0, 0) == QColor(Deck.FACE_DOWN_FILL)
        assert deck.back().cacheKey() != deck.card("s", 14).cacheKey()

    def test_missing_fallback_uses_unknown_faces_and_a_face_down_back(self, _qapp, cards_root) -> None:
        broken = _make_complete_deck(cards_root, "momoko")
        (broken / "h_2.svg").unlink()
        deck = Deck.Deck(_config_for(cards_root), deck_type="momoko")
        assert deck.deck_type == "unknown"
        assert deck.card_back is None
        assert deck.placeholders_used
        for suit in ALL_SUITS:
            for rank in (2, 7, 10, 14):
                assert deck.card(suit, rank).toImage().pixelColor(0, 0) == QColor(Deck.UNKNOWN_FACE_FILL)
        assert deck.back().toImage().pixelColor(0, 0) == QColor(Deck.FACE_DOWN_FILL)
        # never reveal a hidden card: no face placeholder masquerades as the back
        assert deck.back().cacheKey() != deck.card("s", 14).cacheKey()

    def test_face_invalid_at_load_time_gets_the_unknown_placeholder(self, _qapp, cards_root, monkeypatch) -> None:
        deck_dir = _make_complete_deck(cards_root, "custom")
        _write_face(deck_dir, "s", "a", content="not xml")
        _make_backs(cards_root, "back04")
        real_scan = Deck.scan_deck_inventory

        def _optimistic_scan(path):
            inventory = real_scan(path)
            return Deck.DeckInventory(
                decks=("custom",),
                rejected_decks={},
                backs=inventory.backs,
                rejected_backs=inventory.rejected_backs,
            )

        monkeypatch.setattr(Deck, "scan_deck_inventory", _optimistic_scan)
        deck = Deck.Deck(_config_for(cards_root), deck_type="custom")
        assert deck.deck_type == "custom"
        # rendering is on demand (#1185): the flag is set when the invalid
        # face is first rendered and falls back to the placeholder
        assert deck.card("s", 14).toImage().pixelColor(0, 0) == QColor(Deck.UNKNOWN_FACE_FILL)
        assert deck.placeholders_used
        assert deck.card("h", 14).toImage().pixelColor(0, 0) == QColor("#ffffff")


class TestBundledArtwork:
    """The shipped sets use only the SVG constructs Qt can draw.

    Goodall nested <use> inside <symbol>: valid SVG that Qt loads as "valid",
    warns about on every inventory scan, and paints as solid blocks.
    """

    CARDS = Path(__file__).resolve().parents[2] / "gfx" / "cards"

    def test_scanning_the_bundled_sets_emits_no_svg_warning(self, _qapp) -> None:
        messages: list[str] = []
        previous = qInstallMessageHandler(lambda _type, _context, message: messages.append(message))
        try:
            inventory = Deck.scan_deck_inventory(self.CARDS)
        finally:
            qInstallMessageHandler(previous)
        assert "goodall" in inventory.decks
        assert [message for message in messages if "<use>" in message] == []

    @pytest.mark.parametrize("suit", ALL_SUITS)
    def test_goodall_faces_are_drawn_on_white_paper(self, _qapp, suit) -> None:
        deck = Deck.Deck(_config_for(self.CARDS), deck_type="goodall", width=70, height=108, dpr=1.0)
        white = QColor("#ffffff")
        for rank in range(2, 15):
            image = deck.card(suit, rank).toImage()
            pixels = [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())]
            share = pixels.count(white) / len(pixels)
            assert share > 0.3, f"{suit}{rank}: only {share:.0%} of the face is white"
