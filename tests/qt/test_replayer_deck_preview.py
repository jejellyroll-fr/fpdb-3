"""Tests for issues #1186 and #1820: unclipped deck previews and immediate deck switching.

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

Since #1820 the switch is made in Configure → Cards and table, whose previews
are drawn by ``render_deck_preview``, and reaches the Replayer through
``appearance_changed``: the guarantees are pinned on those two paths.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import Card, Deck, appearance_settings, deck_preferences
from fpdb_3_legacy.cards_table_dialog import CardsTableDialog, choice_data
from fpdb_3_legacy.deck_picker import CARD_H, CARD_W, GAP, MARGIN, ROW_GAP, render_deck_preview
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


#: The preview strip's logical size: five faces and the back over a six-card hand.
PREVIEW_SIZE = (MARGIN * 2 + 6 * CARD_W + 5 * GAP, MARGIN * 2 + 2 * CARD_H + ROW_GAP)


class TestPreviewBounds:
    """The deck preview of Cards and table: each card aspect-fitted, never clipped (#1186)."""

    def test_canvas_is_the_strip_at_logical_size(self, qapp, gfx_marked) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        pixmap = render_deck_preview(_config(gfx_marked), "marked", "back04")
        assert (pixmap.width(), pixmap.height()) == PREVIEW_SIZE
        assert pixmap.devicePixelRatio() == pytest.approx(1.0)

    def test_tall_face_keeps_all_four_edges_and_corners(self, qapp, gfx_marked) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """The bottom of a tall face is not cut off: every marker survives, symmetric."""
        counts = _marker_counts(render_deck_preview(_config(gfx_marked), "marked", "back04").toImage())
        assert all(count > 0 for count in counts.values()), counts
        assert counts["bottom"] >= 0.6 * counts["top"], counts
        assert counts["right"] >= 0.6 * counts["left"], counts
        assert counts["corner_bl"] >= 0.6 * counts["corner_tl"], counts
        assert counts["corner_br"] >= 0.6 * counts["corner_tr"], counts

    def test_the_back_has_its_own_slot(self, qapp, gfx_marked) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        image = render_deck_preview(_config(gfx_marked), "marked", "back04").toImage()
        back_slot = image.copy(MARGIN + 5 * (CARD_W + GAP), MARGIN, CARD_W, CARD_H)
        assert _count_near(back_slot, BACK_COLOR) > 0
        assert _count_near(back_slot, "#ff0000") == 0  # no face bleeds into it

    def test_missing_back_still_previews(self, qapp, gfx_no_backs) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        image = render_deck_preview(_config(gfx_no_backs), "marked", "back04").toImage()  # must not raise
        assert _count_near(image, Deck.FACE_DOWN_FILL) > 0  # the explicit face-down placeholder
        assert _count_near(image, "#ff0000") > 0  # the face still paints

    def test_dpr_two_renders_at_physical_resolution(self, qapp, gfx_marked) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        canvas = render_deck_preview(_config(gfx_marked), "marked", "back04", dpr=2.0)
        assert canvas.devicePixelRatio() == pytest.approx(2.0)
        assert (canvas.width(), canvas.height()) == (PREVIEW_SIZE[0] * 2, PREVIEW_SIZE[1] * 2)
        counts = _marker_counts(canvas.toImage())
        assert counts["bottom"] >= 0.6 * counts["top"], counts
        assert counts["corner_bl"] >= 0.6 * counts["corner_tl"], counts


class _SwitchFake:
    """A minimal stand-in carrying only what the switch and the paint path touch."""

    # pylint: disable=invalid-name,too-many-instance-attributes  # names mirror GuiReplayer's (borrowed methods require them)

    appearance_changed = GuiReplayer.appearance_changed
    _apply_deck_choice = GuiReplayer._apply_deck_choice
    _ensure_replayer_assets = GuiReplayer._ensure_replayer_assets

    def __init__(self, gfx: Path, deck_type: str) -> None:
        self.conf = SimpleNamespace(graphics_path=str(gfx), general={})
        self.deckType = deck_type
        self.deckBack = "back04"
        self.deck_inst = Deck.Deck(self.conf, deck_type=deck_type, height=CARD_HEIGHT, width=CARD_WIDTH)
        self.cardImages: list | None = None
        self.canvas_updates = 0
        self.canvas = SimpleNamespace(update=self._count_canvas_update)
        self.window_updates = 0
        self.resized = 0

    def _count_canvas_update(self) -> None:
        self.canvas_updates += 1

    def update(self) -> None:
        self.window_updates += 1

    def canvas_resized(self) -> None:
        self.resized += 1

    def switch(self, face: str, back: str | None = None) -> None:
        """What an Apply does: the configuration holds the choice, then the change is announced."""
        self.conf.general["replayer_deck_type"] = face
        if back:
            self.conf.general["replayer_card_back"] = back
        self.appearance_changed(
            appearance_settings.AppearanceChange(
                general={}, hud_ui={}, screens=(deck_preferences.REPLAYER,), source=self.conf
            )
        )


class TestDeckSwitch:
    def test_switch_while_paused_repaints_the_table_immediately(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake.switch("beta")
        # the table is a child widget: the switch must request its repaint
        # itself, not wait for a seek or the play loop
        assert fake.canvas_updates == 1
        assert fake.window_updates == 1
        assert fake.cardImages is None
        assert fake.deckType == "beta"
        assert fake.deck_inst.deck_type == "beta"
        assert fake.resized == 0  # cards only: the felt and its seats are left alone

    def test_switch_while_playing_repaints_without_waiting_for_the_next_frame(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake._ensure_replayer_assets()  # mid-play: the frame loop already rendered
        assert fake.cardImages is not None
        fake.switch("beta")
        assert fake.canvas_updates == 1  # the switch itself asked, no frame tick simulated
        assert fake.cardImages is None

    def test_switch_updates_board_private_cards_and_back_together(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake._ensure_replayer_assets()
        images = fake.cardImages
        assert images is not None
        old_face = images[Card.cardFromValueSuit(14, "s")]
        fake.switch("beta", BACK_BETA_NAME)
        fake._ensure_replayer_assets()  # what the paint path does with cardImages None
        images = fake.cardImages
        assert images is not None
        ace = images[Card.cardFromValueSuit(14, "s")]
        assert _count_near(ace.toImage(), FACE_BETA) > 0  # board and private cards: new deck
        assert _count_near(old_face.toImage(), FACE_ALPHA) > 0  # the old pixmap was the old deck
        assert _count_near(images[0].toImage(), BACK_BETA_COLOR) > 0  # the new back
        assert images[0] is fake.deck_inst.back()

    def test_a_change_for_another_screen_leaves_the_replayer_alone(self, qapp, gfx_two_decks) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(gfx_two_decks, "alpha")
        fake.conf.general["hand_viewer_deck_type"] = "beta"
        fake.appearance_changed(
            appearance_settings.AppearanceChange(
                general={}, hud_ui={}, screens=(deck_preferences.HAND_VIEWER,), source=fake.conf
            )
        )
        assert fake.deckType == "alpha"
        assert fake.canvas_updates == 0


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

    def build(config=None) -> GuiReplayer:
        source = FIXTURES / CASH_HAND
        copy = tmp_path / "cash_nl_6max.txt"
        copy.write_bytes(source.read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT MAX(id) FROM Hands")
        hand_id = int(cursor.fetchone()[0])
        widget = GuiReplayer(config or legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        return widget

    yield build


@pytest.fixture
def saved_config(legacy_config, tmp_path):
    """The shared configuration, saved to a copy: these tests write it."""
    import shutil

    copy = tmp_path / "HUD_config.xml"
    shutil.copyfile(legacy_config.file, copy)
    legacy_config.file = str(copy)
    legacy_config._loaded_file_fingerprint = None
    legacy_config.save()
    return legacy_config


class TestRealReplayerSwitch:
    def test_paused_switch_repaints_the_canvas_and_survives_reopening(
        self, qtbot, make_replayer, saved_config, fresh_db, monkeypatch
    ) -> None:
        replayer = make_replayer()
        replayer.show()
        replayer.select_frame(3)
        QApplication.processEvents()
        decks = Deck.available_deck_types(replayer._deck_inventory)
        other = next(deck for deck in decks if deck != replayer.deckType)
        canvas_updates: list[int] = []
        monkeypatch.setattr(replayer.canvas, "update", lambda: canvas_updates.append(1))
        hand_before = replayer.shared_hand

        def pick(dialog: CardsTableDialog) -> int:
            assert dialog.current_section() == deck_preferences.REPLAYER
            combo = dialog.editors[deck_preferences.REPLAYER].combos[deck_preferences.FACE]
            combo.setCurrentIndex(combo.findData(choice_data(deck_preferences.MODE_CUSTOM, other)))
            dialog.apply_button.click()
            return dialog.result()

        with patch.object(CardsTableDialog, "exec", pick):
            replayer.cardsTableButton.click()
        QApplication.processEvents()

        assert canvas_updates, "the paused table was not asked to repaint"
        assert replayer.deck_inst.deck_type == other
        assert replayer._frame_on_screen() == 3  # no seek
        assert replayer.shared_hand is hand_before  # no hand change
        replayer.canvas.repaint()
        ace = Card.cardFromValueSuit(14, "s")
        replayer._ensure_replayer_assets()
        assert replayer.cardImages[ace] is replayer.deck_inst.card("s", 14)

        # reopening the replayer on the same file keeps the choice
        from fpdb_3_legacy import Configuration

        reopened = make_replayer(Configuration.Config(file=saved_config.file))
        assert reopened.deckType == other

    def test_a_stale_face_starts_on_the_deck_actually_loaded(self, make_replayer, saved_config) -> None:
        saved_config.set_deck_override(deck_preferences.REPLAYER, face="deck_that_is_gone")
        replayer = make_replayer()
        assert replayer.deckType in Deck.available_deck_types(replayer._deck_inventory)
        assert replayer.deck_inst.deck_type == replayer.deckType
