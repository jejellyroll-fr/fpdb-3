"""Draw-site tests for issue #1184: card pixmaps are never re-stretched and
the pixmaps they are assembled into are initialized.

The replayer draws its 70x90 card pixmaps into target rects whose ratio can
differ slightly (OFC rows, integer-rounded layout scales); each site must
aspect-fit instead of re-stretching. The hand viewers and the mucked cards
assemble card pixmaps into working pixmaps that must be cleared to
transparent, otherwise the transparent margins of the aspect-fitted faces
show leftover memory.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QLabel

from fpdb_3_legacy import Card, Deck, Mucked
from fpdb_3_legacy.GuiHandViewer import GuiHandViewer
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer
from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions

pytestmark = pytest.mark.qt

CARD_W = 70
CARD_H = 90


def _banded_card(width: int = 30, height: int = 42, inset: int = 3) -> QPixmap:
    """A card pixmap with transparent side bands and a red center."""
    pm = QPixmap(width, height)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.fillRect(QRectF(inset, 0, width - 2 * inset, height), QColor("#ff0000"))
    painter.end()
    return pm


def _circle_card(width: int = CARD_W, height: int = CARD_H, radius: int = 30) -> QPixmap:
    pm = QPixmap(width, height)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#ff0000"))
    painter.drawEllipse(QRectF(width / 2 - radius, height / 2 - radius, 2 * radius, 2 * radius))
    painter.end()
    return pm


def _red_bbox(img) -> tuple[int, int, int, int]:
    min_x, min_y, max_x, max_y = img.width(), img.height(), -1, -1
    for x in range(img.width()):
        for y in range(img.height()):
            color = img.pixelColor(x, y)
            if color.alpha() > 200 and color.red() > 200 and color.green() < 80 and color.blue() < 80:
                min_x = min(min_x, x)
                max_x = max(max_x, x)
                min_y = min(min_y, y)
                max_y = max(max_y, y)
    return min_x, min_y, max_x, max_y


def _replayer_images() -> list:
    images = [None] * 53
    images[Card.encodeCard("As")] = _circle_card()
    images[Card.encodeCard("Ks")] = _circle_card()
    images[0] = _circle_card()
    return images


class _FakeReplayer:
    """Minimal stand-in carrying only what the card drawing methods touch."""

    def __init__(self, card_images: list, render_width: int | None = None, render_height: int | None = None) -> None:
        self.cardwidth = CARD_W
        self.cardheight = CARD_H
        self.cardImages = card_images  # pylint: disable=invalid-name  # attribute imposed by the replayer API
        if render_width is not None:
            self.render_card_width = render_width
            self.render_card_height = render_height
            self.render_card_spacing = float(render_width + 4)


class TestReplayerDrawSites:
    def test_circle_stays_round_in_a_narrow_box(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _FakeReplayer(_replayer_images(), render_width=35, render_height=90)
        canvas = QPixmap(200, 200)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        GuiReplayer._draw_cards(fake, painter, ["As"], QRectF(0, 0, 200, 200), overlap=False)
        painter.end()
        min_x, min_y, max_x, max_y = _red_bbox(canvas.toImage())
        width = max_x - min_x + 1
        height = max_y - min_y + 1
        assert abs(width - height) <= 3  # not re-stretched into an ellipse
        assert height < 60  # aspect-fitted inside the 90px-tall box, not filling it

    def test_every_draw_site_routes_through_the_aspect_fit(self, qapp, monkeypatch) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        calls: list[tuple[float, float]] = []
        real_fit = Deck.aspect_fit_rect

        def spy(content_width: float, content_height: float, box: QRectF) -> QRectF:
            calls.append((content_width, content_height))
            return real_fit(content_width, content_height, box)

        monkeypatch.setattr(Deck, "aspect_fit_rect", spy)
        fake = _FakeReplayer(_replayer_images(), render_width=35, render_height=90)
        # The hand-path draw sites moved to the shared scene painter (#1112); it reads
        # the prepared options rather than the widget attributes.
        scene = ReplayScenePainter(
            SceneOptions(
                card_images=fake.cardImages,
                render_card_width=fake.render_card_width,
                render_card_height=fake.render_card_height,
                render_card_spacing=fake.render_card_spacing,
            )
        )
        canvas = QPixmap(400, 400)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        rect = QRectF(0, 0, 200, 200)
        GuiReplayer._draw_cards(fake, painter, ["As"], rect, overlap=False)
        GuiReplayer._draw_cards(fake, painter, ["As"], rect, overlap=False, highlight={"Ks"}, dim_others=True)
        scene._draw_cards_multi_outline(painter, ["As", "Ks"], rect, {"Ks": ["#ff0000"]})
        seat = SimpleNamespace(cards_rect=QRectF(50, 50, CARD_W, CARD_H))
        layout = SimpleNamespace(table_rect=QRectF(0, 0, 400, 300))
        scene._draw_discarded_cards(painter, ["As"], 1, seat, layout, 0.5)
        painter.end()
        # plain branch, dimmed branch, both outline branches, discarded cards
        assert len(calls) == 5
        assert all(content == (CARD_W, CARD_H) for content in calls)


class TestViewerCardStrips:
    """The viewers assemble cards into a working pixmap that must be cleared."""

    @pytest.mark.parametrize("viewer", [GuiHandViewer, TourHandViewer])
    def test_card_strip_bands_are_transparent(self, qapp, viewer) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        images = [None] * 53
        images[Card.encodeCard("As")] = _banded_card()
        fake = SimpleNamespace(cardImages=images)
        strip = viewer.render_cards(fake, "As As")
        assert (strip.width(), strip.height()) == (60, 42)
        img = strip.toImage()
        for x in (0, 1, 2, 27, 28, 29, 30, 31, 32, 57, 58, 59):
            for y in range(42):
                assert img.pixelColor(x, y).alpha() == 0
        assert img.pixelColor(15, 21).alpha() == 255


class TestMuckedScratch:
    @pytest.mark.parametrize("dpr", [1.0, 2.0], ids=["standard", "hidpi"])
    @pytest.mark.usefixtures("qapp")
    def test_multiple_board_rows_render_in_order_and_clear_on_single_board(
        self,
        dpr: float,
    ) -> None:  # pylint: disable=unused-argument
        images = {suit: {} for suit in "shdc"}
        red = QPixmap(round(30 * dpr), round(42 * dpr))
        red.setDevicePixelRatio(dpr)
        red.fill(QColor("#ff0000"))
        images["s"][14] = red  # As
        blue = QPixmap(round(30 * dpr), round(42 * dpr))
        blue.setDevicePixelRatio(dpr)
        blue.fill(QColor("#0000ff"))
        images["d"][13] = blue  # Kd
        images[0] = red
        hud = SimpleNamespace(
            cards={"common": (Card.encodeCard("As"), Card.encodeCard("Kd"))},
            common_boards=[
                (1, Card.encodeCard("As"), 0, 0, 0, 0),
                (2, Card.encodeCard("Kd"), 0, 0, 0, 0),
            ],
            layout=SimpleNamespace(hh_seats={}),
        )
        fake = SimpleNamespace(
            hud=hud,
            card_images=images,
            card_scale=1.0,
            card_width=30,
            card_height=42,
            displayed=False,
            _move_next_to_hud=lambda *args: None,
        )
        container = SimpleNamespace(seen_cards=QLabel(), adjustSize=lambda: None, show=lambda: None)
        # QLabel.pixmap() flattens the DPR on some Qt platform plugins. Keep
        # the scratch passed to setPixmap so this assertion covers its tag.
        captured: list[QPixmap] = []
        real_set_pixmap = container.seen_cards.setPixmap
        container.seen_cards.setPixmap = lambda pixmap: (captured.append(pixmap), real_set_pixmap(pixmap))

        Mucked.Flop_Mucked.update_contents(fake, container, "common")

        assert len(captured) == 1
        scratch = captured[0]
        assert scratch.devicePixelRatio() == pytest.approx(dpr)
        assert (scratch.width(), scratch.height()) == (round(150 * dpr), round(88 * dpr))
        image = scratch.toImage()
        assert _near_color(image.pixelColor(round(15 * dpr), round(20 * dpr)), "#ff0000")
        assert _near_color(image.pixelColor(round(15 * dpr), round(66 * dpr)), "#0000ff")
        assert image.pixelColor(round(15 * dpr), round(43 * dpr)).alpha() == 0

        hud.common_boards = []
        Mucked.Flop_Mucked.update_contents(fake, container, "common")
        assert len(captured) == 2
        scratch = captured[-1]
        assert scratch.devicePixelRatio() == pytest.approx(dpr)
        assert (scratch.width(), scratch.height()) == (
            round(60 * dpr),
            round(42 * dpr),
        )

    def test_scratch_bands_are_transparent(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        images = {suit: {} for suit in "shdc"}
        images["s"][14] = _banded_card()
        images["s"][13] = _banded_card()
        images[0] = _banded_card()
        hud = SimpleNamespace(
            cards={"common": (Card.encodeCard("As"), Card.encodeCard("Ks"))},
            layout=SimpleNamespace(hh_seats={}),
        )
        fake = SimpleNamespace(
            hud=hud,
            card_images=images,
            card_scale=1.0,
            card_width=30,
            card_height=42,
            displayed=False,
            _move_next_to_hud=lambda *args: None,
        )
        container = SimpleNamespace(seen_cards=QLabel(), adjustSize=lambda: None, show=lambda: None)
        Mucked.Flop_Mucked.update_contents(fake, container, "common")
        scratch = container.seen_cards.pixmap()
        assert (scratch.width(), scratch.height()) == (60, 42)
        img = scratch.toImage()
        for x in (0, 1, 2, 27, 28, 29, 30, 31, 32, 57, 58, 59):
            for y in range(42):
                assert img.pixelColor(x, y).alpha() == 0
        assert img.pixelColor(15, 21).alpha() == 255


def _near_color(pixel: QColor, hex_color: str, tol: int = 40) -> bool:
    """Whether a pixel is within ``tol`` per channel of the colour."""
    target = QColor(hex_color)
    return (
        abs(pixel.red() - target.red()) <= tol
        and abs(pixel.green() - target.green()) <= tol
        and abs(pixel.blue() - target.blue()) <= tol
    )


def _dpr_card(color: str, dpr: float, width: int = 70, height: int = 90) -> QPixmap:
    """A solid card pixmap at physical resolution with the DPR recorded."""
    pm = QPixmap(round(width * dpr), round(height * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(QColor(color))
    return pm


class TestMuckedScratchHiDPI:
    """Regression for the HiDPI review: the mucked-card composition must
    work in logical units. scaled() takes PHYSICAL pixels and keeps the
    source DPR, and px.width() is physical, so composing DPR-tagged cards
    with logical targets halves the cards and opens gaps (#1185 review).
    """

    def test_scratch_composes_dpr_tagged_cards_in_logical_units(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        dpr = 2.0
        images = {suit: {} for suit in "shdc"}
        images["s"][14] = _dpr_card("#ff0000", dpr)  # As -> red
        images["d"][13] = _dpr_card("#0000ff", dpr)  # Kd -> blue
        images[0] = _dpr_card("#336699", dpr)
        hud = SimpleNamespace(
            cards={"common": (Card.encodeCard("As"), Card.encodeCard("Kd"))},
            layout=SimpleNamespace(hh_seats={}),
        )
        moves: list[tuple[float, float]] = []
        fake = SimpleNamespace(
            hud=hud,
            card_images=images,
            card_scale=0.7,  # the default mucked_cards_size
            card_width=49,  # 70% of 70
            card_height=63,  # 70% of 90
            displayed=False,
            _move_next_to_hud=lambda container, i, w=None, h=None: moves.append((w, h)),
        )
        container = SimpleNamespace(seen_cards=QLabel(), adjustSize=lambda: None, show=lambda: None)
        # QLabel's pixmap() getter flattens the DPR: capture the scratch itself
        captured: list[QPixmap] = []
        real_set_pixmap = container.seen_cards.setPixmap
        container.seen_cards.setPixmap = lambda pm: (captured.append(pm), real_set_pixmap(pm))

        Mucked.Flop_Mucked.update_contents(fake, container, "common")

        assert len(captured) == 1
        scratch = captured[0]
        # physical resolution with the DPR recorded: 2 cards x 49 logical
        # wide and 63 logical high, at DPR 2
        assert scratch.devicePixelRatio() == pytest.approx(dpr)
        assert (scratch.width(), scratch.height()) == (196, 126)
        img = scratch.toImage()
        # card 1 (red) fills logical x 0..49 -> physical 0..98, full height
        assert _near_color(img.pixelColor(24, 60), "#ff0000")
        assert _near_color(img.pixelColor(60, 20), "#ff0000")  # still card 1, not a gap
        # card 2 (blue) fills logical x 49..98 -> physical 98..196
        blue = sum(
            1 for x in range(img.width()) for y in range(img.height()) if _near_color(img.pixelColor(x, y), "#0000ff")
        )
        assert blue >= 9000  # a full 98x126 slot; a half-size card gives ~800
        # window placement receives LOGICAL dimensions
        assert moves == [(98.0, 63.0)]
