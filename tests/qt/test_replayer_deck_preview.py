"""Tests for issue #1186: unclipped deck previews and immediate deck switching.

The replayer's deck preview used to scale each face/back into a hardcoded
28x36 and paint from y=2 into a 70x34 canvas: a full-height result extends
past the 32 px available and is clipped. The preview bounds now derive from
the label's own logical size, the spacing and the device pixel ratio, and
each item is aspect-fitted into its slot.

The deck switch cleared cardImages and updated the window, but the table is
a child widget with its own paint event, so while paused the felt kept the
old deck until the next seek, and the choice was never remembered for the
next reopening. A switch now repaints the canvas immediately, paused or
playing, updates board, private cards, preview and back together, and
survives reopening.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QLabel

from fpdb_3_legacy import Card, Deck
from fpdb_3_legacy.GuiReplayer import CARD_HEIGHT, CARD_WIDTH, GuiReplayer

pytestmark = pytest.mark.qt

ALL_SUITS = ("s", "h", "d", "c")
FACE_TOKENS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")

PANEL = "#242b31"
FACE_ALPHA = "#ffffff"
FACE_BETA = "#ffcc00"
BACK_COLOR = "#336699"
#: Beta's own back, distinct from the default back04 every replayer path
#: resolves today (the replayer has no per-deck back preference yet).
BACK_BETA_NAME = "back_beta"
BACK_BETA_COLOR = "#993366"

#: A tall (30x60) face with a marked edge on each side and a distinct marker
#: in each corner, so a clipped bottom is measurable, not just visible.
MARKED_TALL_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="60" viewBox="0 0 30 60">'
    '<rect width="30" height="60" fill="#ffffff"/>'
    '<rect x="0" y="0" width="30" height="10" fill="#ff0000"/>'
    '<rect x="0" y="50" width="30" height="10" fill="#0000ff"/>'
    '<rect x="0" y="0" width="10" height="60" fill="#ffff00"/>'
    '<rect x="20" y="0" width="10" height="60" fill="#00ff00"/>'
    '<rect x="0" y="0" width="12" height="12" fill="#ff00ff"/>'
    '<rect x="18" y="0" width="12" height="12" fill="#00ffff"/>'
    '<rect x="0" y="48" width="12" height="12" fill="#ff8800"/>'
    '<rect x="18" y="48" width="12" height="12" fill="#8800ff"/>'
    "</svg>"
)

#: The marked edges and corners, as (name, colour) pairs.
MARKERS = (
    ("top", "#ff0000"),
    ("bottom", "#0000ff"),
    ("left", "#ffff00"),
    ("right", "#00ff00"),
    ("corner_tl", "#ff00ff"),
    ("corner_tr", "#00ffff"),
    ("corner_bl", "#ff8800"),
    ("corner_br", "#8800ff"),
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"
CASH_HAND = "holdem/cash_nl_6max.txt"


def _flat_svg(color: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="42" viewBox="0 0 30 42">'
        f'<rect width="30" height="42" fill="{color}"/></svg>'
    )


def _make_complete_deck(cards_root: Path, name: str, svg: str) -> Path:
    deck_dir = cards_root / name
    deck_dir.mkdir(parents=True)
    for suit in ALL_SUITS:
        for token in FACE_TOKENS:
            (deck_dir / f"{suit}_{token}.svg").write_text(svg, encoding="utf-8")
    return deck_dir


def _make_back(cards_root: Path, color: str = BACK_COLOR, name: str = "back04") -> None:
    backs = cards_root / "backs"
    backs.mkdir(parents=True, exist_ok=True)
    (backs / f"{name}.svg").write_text(_flat_svg(color), encoding="utf-8")


@pytest.fixture
def gfx_marked(tmp_path) -> Path:
    """Artwork with one complete tall, edge- and corner-marked deck and a back."""
    cards = tmp_path / "gfx" / "cards"
    _make_complete_deck(cards, "marked", MARKED_TALL_SVG)
    _make_back(cards)
    return tmp_path / "gfx"


@pytest.fixture
def gfx_no_backs(tmp_path) -> Path:
    """Artwork with a complete deck but no usable back at all."""
    cards = tmp_path / "gfx" / "cards"
    _make_complete_deck(cards, "marked", MARKED_TALL_SVG)
    return tmp_path / "gfx"


@pytest.fixture
def gfx_two_decks(tmp_path) -> Path:
    """Artwork with two complete, differently coloured decks, each with its own back.

    Alpha keeps the default back04; beta gets its own back file and colour,
    so the two decks resolve distinct back pixmaps — distinct asset
    identities in the #1185 render cache, which is what makes identity-based
    staleness assertions meaningful (with one shared back file the cache
    legitimately returned the same QPixmap for both decks).
    """
    cards = tmp_path / "gfx" / "cards"
    _make_complete_deck(cards, "alpha", _flat_svg(FACE_ALPHA))
    _make_complete_deck(cards, "beta", _flat_svg(FACE_BETA))
    _make_back(cards)
    _make_back(cards, color=BACK_BETA_COLOR, name=BACK_BETA_NAME)
    return tmp_path / "gfx"


def _config(gfx: Path) -> SimpleNamespace:
    return SimpleNamespace(graphics_path=str(gfx))


def _count_near(image: QImage, hex_color: str, tol: int = 40) -> int:
    """Pixels within ``tol`` per channel of the colour (antialiasing-tolerant)."""
    target = QColor(hex_color)
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            if (
                abs(pixel.red() - target.red()) <= tol
                and abs(pixel.green() - target.green()) <= tol
                and abs(pixel.blue() - target.blue()) <= tol
            ):
                count += 1
    return count


def _marker_counts(image: QImage) -> dict[str, int]:
    return {name: _count_near(image, color) for name, color in MARKERS}


class _PreviewFake:
    """A minimal stand-in carrying only what _update_deck_preview touches."""

    # pylint: disable=invalid-name  # attribute names mirror GuiReplayer's; the borrowed methods require them

    _update_deck_preview = GuiReplayer._update_deck_preview

    def __init__(self, gfx: Path, deck_type: str = "marked", size: tuple[int, int] = (72, 38)) -> None:
        self.conf = _config(gfx)
        self.deck_inst = Deck.Deck(self.conf, deck_type=deck_type, height=CARD_HEIGHT, width=CARD_WIDTH)
        self.deckPreview = QLabel()
        self.deckPreview.setFixedSize(*size)
        self._replayer_panel_color = PANEL


class TestPreviewBounds:
    def test_canvas_derives_from_the_label_size(self, qapp, gfx_marked) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _PreviewFake(gfx_marked)
        fake._update_deck_preview()
        pixmap = fake.deckPreview.pixmap()
        assert pixmap is not None
        assert (pixmap.width(), pixmap.height()) == (72, 38)
        assert pixmap.devicePixelRatio() == pytest.approx(1.0)

    def test_tall_face_keeps_all_four_edges_and_corners(self, qapp, gfx_marked) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """The bottom of a tall face is not cut off: every marker survives, symmetric."""
        fake = _PreviewFake(gfx_marked)
        fake._update_deck_preview()
        counts = _marker_counts(fake.deckPreview.pixmap().toImage())
        assert all(count > 0 for count in counts.values()), counts
        # opposite markers are painted at the same scale, so a clipped bottom
        # or side shows up as a lopsided ratio
        assert counts["bottom"] >= 0.6 * counts["top"], counts
        assert counts["right"] >= 0.6 * counts["left"], counts
        assert counts["corner_bl"] >= 0.6 * counts["corner_tl"], counts
        assert counts["corner_br"] >= 0.6 * counts["corner_tr"], counts

    def test_narrow_label_keeps_both_items_inside(self, qapp, gfx_marked) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _PreviewFake(gfx_marked, size=(48, 38))
        fake._update_deck_preview()
        pixmap = fake.deckPreview.pixmap()
        assert (pixmap.width(), pixmap.height()) == (48, 38)
        image = pixmap.toImage()
        counts = _marker_counts(image)
        assert counts["top"] > 0 and counts["bottom"] > 0
        assert _count_near(image, BACK_COLOR) > 0  # the back still has its slot
        # the gap between the two slots stays panel-coloured
        gap_column = [image.pixelColor(24, y) for y in range(2, 36)]
        assert all(abs(pixel.red() - QColor(PANEL).red()) <= 10 for pixel in gap_column)

    def test_missing_back_still_previews(self, qapp, gfx_no_backs) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _PreviewFake(gfx_no_backs)
        fake._update_deck_preview()  # must not raise
        pixmap = fake.deckPreview.pixmap()
        assert (pixmap.width(), pixmap.height()) == (72, 38)
        image = pixmap.toImage()
        assert _count_near(image, Deck.FACE_DOWN_FILL) > 0  # the explicit face-down placeholder
        assert _count_near(image, "#ff0000") > 0  # the face still paints

    def test_dpr_two_renders_at_physical_resolution(self, qapp, gfx_marked, monkeypatch) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _PreviewFake(gfx_marked)
        monkeypatch.setattr(fake.deckPreview, "devicePixelRatioF", lambda: 2.0)
        # QLabel's pixmap() getter flattens the DPR, so capture the canvas
        # the preview code hands to the label
        canvases: list = []
        real_set_pixmap = fake.deckPreview.setPixmap

        def spy(pixmap) -> None:
            canvases.append(pixmap)
            real_set_pixmap(pixmap)

        monkeypatch.setattr(fake.deckPreview, "setPixmap", spy)
        fake._update_deck_preview()
        assert len(canvases) == 1
        canvas = canvases[0]
        assert canvas.devicePixelRatio() == pytest.approx(2.0)
        assert (canvas.width(), canvas.height()) == (144, 76)
        # the logical layout is unchanged: the markers stay symmetric at 2x
        counts = _marker_counts(canvas.toImage())
        assert counts["bottom"] >= 0.6 * counts["top"], counts
        assert counts["corner_bl"] >= 0.6 * counts["corner_tl"], counts


class _SwitchFake:
    """A minimal stand-in carrying only what the switch and the paint path touch."""

    # pylint: disable=invalid-name,too-many-instance-attributes  # names mirror GuiReplayer's (borrowed methods require them); the stand-in carries exactly what those methods touch

    _deck_type_changed = GuiReplayer._deck_type_changed
    _persist_deck_choice = GuiReplayer._persist_deck_choice
    _apply_deck_choice = GuiReplayer._apply_deck_choice
    _update_deck_preview = GuiReplayer._update_deck_preview
    _ensure_replayer_assets = GuiReplayer._ensure_replayer_assets

    def __init__(self, gfx: Path, deck_type: str) -> None:
        self.conf = _config(gfx)
        self.conf.ui = SimpleNamespace(deck_type=deck_type)
        self.saved_decks: list[str] = []

        def set_deck_type(deck: str) -> None:
            self.conf.ui.deck_type = deck
            self.saved_decks.append(deck)

        self.conf.set_deck_type = set_deck_type
        self.deckType = deck_type
        self.deck_inst = Deck.Deck(self.conf, deck_type=deck_type, height=CARD_HEIGHT, width=CARD_WIDTH)
        self.deckPreview = QLabel()
        self.deckPreview.setFixedSize(72, 38)
        self._replayer_panel_color = PANEL
        self.cardImages: list | None = None
        self.canvas_updates = 0
        self.canvas = SimpleNamespace(update=self._count_canvas_update)
        self.window_updates = 0

    def _count_canvas_update(self) -> None:
        self.canvas_updates += 1

    def update(self) -> None:
        self.window_updates += 1


class TestDeckSwitch:
    def test_switch_while_paused_repaints_the_table_immediately(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake._update_deck_preview()
        before = fake.deckPreview.pixmap().toImage()
        fake._deck_type_changed("beta")
        # the table is a child widget: the switch must request its repaint
        # itself, not wait for a seek or the play loop
        assert fake.canvas_updates == 1
        assert fake.window_updates == 1
        assert fake.cardImages is None
        assert fake.deckType == "beta"
        assert fake.deck_inst.deck_type == "beta"
        assert fake.deckPreview.pixmap().toImage() != before

    def test_switch_while_playing_repaints_without_waiting_for_the_next_frame(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake._ensure_replayer_assets()  # mid-play: the frame loop already rendered
        assert fake.cardImages is not None
        fake._deck_type_changed("beta")
        assert fake.canvas_updates == 1  # the switch itself asked, no frame tick simulated
        assert fake.cardImages is None

    def test_switch_updates_board_private_cards_preview_and_back_together(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake._ensure_replayer_assets()
        images = fake.cardImages
        assert images is not None  # the asset pass populated them
        old_face = images[Card.cardFromValueSuit(14, "s")]
        fake._deck_type_changed("beta")
        fake._ensure_replayer_assets()  # what the paint path does with cardImages None
        images = fake.cardImages
        assert images is not None  # re-populated for the new deck
        ace = images[Card.cardFromValueSuit(14, "s")]
        assert _count_near(ace.toImage(), FACE_BETA) > 0  # board and private cards: new deck
        assert _count_near(old_face.toImage(), FACE_ALPHA) > 0  # the old pixmap was the old deck
        back = images[0]
        # Artwork, not object identity: the switch path resolves the default
        # back04 for both decks (the replayer has no per-deck back preference
        # yet; #1187 phase 2 wires the back as an independent preference
        # aspect), and the bounded render cache (#1185) legitimately returns
        # the same QPixmap object when the back is re-sourced, so
        # "is not old_back" cannot hold here.
        assert _count_near(back.toImage(), BACK_COLOR) > 0  # the back artwork is the default back
        assert back is fake.deck_inst.back()  # the back is re-sourced through the current deck
        preview = fake.deckPreview.pixmap().toImage()
        assert _count_near(preview, FACE_BETA) > 0  # the preview followed
        assert fake.canvas_updates == 1

    def test_switch_is_remembered_for_the_next_reopening(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake._deck_type_changed("beta")
        assert fake.saved_decks == ["beta"]
        assert fake.conf.ui.deck_type == "beta"
        # reopening reads the remembered preference, as GuiReplayer does at construction
        reopened = _SwitchFake(gfx_two_decks, getattr(fake.conf.ui, "deck_type", "simple"))
        assert reopened.deck_inst.deck_type == "beta"


class TestDistinctDeckBacks:
    """Each gfx_two_decks deck has its own back file, hence its own cache identity."""

    def test_the_two_decks_resolve_distinct_back_pixmaps(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """Distinct back files are distinct entries of the #1185 render cache.

        With one shared back file the cache legitimately returned the same
        QPixmap for both decks, which made any identity-based staleness
        assertion meaningless. With each deck's own back file the asset
        identity in the cache key differs, so the pixmaps — and their
        artwork — are distinct, and repeat requests still hit the cache.
        """
        inventory = Deck.scan_deck_inventory(gfx_two_decks / "cards")
        assert set(inventory.backs) == {"back04", BACK_BETA_NAME}
        config = _config(gfx_two_decks)
        alpha = Deck.Deck(config, deck_type="alpha", card_back="back04", height=CARD_HEIGHT, width=CARD_WIDTH)
        beta = Deck.Deck(config, deck_type="beta", card_back=BACK_BETA_NAME, height=CARD_HEIGHT, width=CARD_WIDTH)
        alpha_back = alpha.back()
        beta_back = beta.back()
        assert alpha_back is not beta_back  # distinct asset identities, distinct cache entries
        assert alpha_back.cacheKey() != beta_back.cacheKey()
        assert _count_near(alpha_back.toImage(), BACK_COLOR) > 0
        assert _count_near(beta_back.toImage(), BACK_BETA_COLOR) > 0
        # repeat requests of the same back still hit the cache
        assert alpha.back() is alpha_back
        assert beta.back() is beta_back


@pytest.fixture
def make_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    """A real offscreen replayer on one imported hand, as the other replay tests build it."""

    def build() -> GuiReplayer:
        source = FIXTURES / CASH_HAND
        copy = tmp_path / "cash_nl_6max.txt"
        copy.write_bytes(source.read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT MAX(id) FROM Hands")
        hand_id = int(cursor.fetchone()[0])
        widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        return widget

    yield build


class TestRealReplayerSwitch:
    def test_paused_switch_repaints_the_canvas_and_survives_reopening(
        self, qtbot, make_replayer, legacy_config, fresh_db, monkeypatch
    ) -> None:
        monkeypatch.setattr(legacy_config, "save", lambda *args, **kwargs: None)  # never write the real file
        replayer = make_replayer()
        replayer.show()
        QApplication.processEvents()
        decks = replayer._available_deck_types()
        assert len(decks) >= 2, decks
        other = next(deck for deck in decks if deck != replayer.deckType)
        canvas_updates: list[int] = []
        monkeypatch.setattr(replayer.canvas, "update", lambda: canvas_updates.append(1))
        frame_before = replayer.frame_index
        hand_before = replayer.shared_hand
        preview_before = replayer.deckPreview.pixmap().cacheKey()

        # the user's click, while paused — the combo shows localized names,
        # so the pick goes through the raw id held in userData (#1187)
        index = replayer.deckTypeCombo.findData(other)
        assert index >= 0
        replayer.deckTypeCombo.setCurrentIndex(index)
        QApplication.processEvents()

        assert canvas_updates, "the paused table was not asked to repaint"
        assert replayer.deck_inst.deck_type == other
        assert replayer.frame_index == frame_before  # no seek
        assert replayer.shared_hand is hand_before  # no hand change
        assert replayer.deckPreview.pixmap().cacheKey() != preview_before
        # the repaint rebuilt the table's images from the new deck
        ace = Card.cardFromValueSuit(14, "s")
        assert replayer.cardImages is not None
        assert replayer.cardImages[ace] is replayer.deck_inst.card("s", 14)

        # reopening the replayer on the same configuration keeps the choice
        hand_id = replayer.shared_hand.handid
        reopened = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
        qtbot.addWidget(reopened)
        assert reopened.deckType == other
