"""Tests for issue #1184: initialized pixmaps and preserved card proportions.

Deck.__load_svg used to paint into an uninitialized QPixmap and stretch the
SVG over the whole target rect, so rounded corners and transparent margins
showed garbage pixels and faces were distorted whenever the target ratio
differed from the artwork's. These tests pin the fixed behavior: transparent
clear, aspect-fitted and centered faces, reliably ended painters, backs
included, at every target size (30x42 viewer, 41x52 OFC replayer, 70x90
replay) and for both the simple (140x190) and goodall (212x329) artwork.
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from fpdb_3_legacy import Deck

pytestmark = pytest.mark.qt

REPO_GFX = Path(__file__).resolve().parents[2] / "gfx"

FACE_TOKENS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")
FACE_NAMES = tuple(f"{suit}_{token}.svg" for suit in "shdc" for token in FACE_TOKENS)

# A circle in a 100x200 viewBox: aspect-fitted into a 70x90 box it must stay
# round (36x36) with transparent side bands, not stretch into an ellipse.
CIRCLE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="200" viewBox="0 0 100 200">'
    '<circle cx="50" cy="100" r="40" fill="#ff0000"/></svg>'
)
CIRCLE_NO_ASPECT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="200" viewBox="0 0 100 200"'
    ' preserveAspectRatio="none"><circle cx="50" cy="100" r="40" fill="#ff0000"/></svg>'
)
# A white rounded rect filling its 100x140 viewBox: at the matching 70x98
# target only the rounded corners stay transparent.
ROUNDED_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="140" viewBox="0 0 100 140">'
    '<rect x="0" y="0" width="100" height="140" rx="12" ry="12" fill="#ffffff"/></svg>'
)


def _make_deck(graphics_root: Path, name: str, svg: str) -> None:
    """A complete synthetic deck (52 faces + back04) sharing one SVG."""
    deck_dir = graphics_root / "cards" / name
    deck_dir.mkdir(parents=True)
    for face in FACE_NAMES:
        (deck_dir / face).write_text(svg, encoding="utf-8")
    backs = graphics_root / "cards" / "backs"
    backs.mkdir(parents=True, exist_ok=True)
    (backs / "back04.svg").write_text(svg, encoding="utf-8")


def _config(graphics_root: Path) -> types.SimpleNamespace:
    return types.SimpleNamespace(graphics_path=str(graphics_root))


def _red_bbox(img) -> tuple[int, int, int, int]:
    """Bounding box of the opaque red pixels of an image."""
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


def _reference_face(svg_path: Path, width: int, height: int, dpr: float = 1.0) -> QPixmap:
    """Independent golden render: transparent clear + aspect-fitted center."""
    renderer = QSvgRenderer(str(svg_path))
    pm = QPixmap(round(width * dpr), round(height * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    view_box = renderer.viewBoxF()
    if view_box.isEmpty():
        size = renderer.defaultSize()
        content_w, content_h = size.width(), size.height()
    else:
        content_w, content_h = view_box.width(), view_box.height()
    scale = min(width / content_w, height / content_h)
    fitted_w, fitted_h = content_w * scale, content_h * scale
    target = QRectF((width - fitted_w) / 2, (height - fitted_h) / 2, fitted_w, fitted_h)
    before, marker, rest = svg_path.read_text(encoding="utf-8").partition('<g id="fpdb-detail">')
    if marker and fitted_w < 36:
        # Compact cards leave the marked decoration out (#1192).
        renderer = QSvgRenderer((before + rest.partition("</g>")[2]).encode("utf-8"))
    painter = QPainter(pm)
    try:
        renderer.render(painter, target)
    finally:
        painter.end()
    return pm


class TestAspectFitRect:
    """The shared geometry helper used by the loader and the draw sites."""

    def test_matching_ratio_fills_the_box(self) -> None:
        box = QRectF(10, 20, 70, 90)
        assert Deck.aspect_fit_rect(70, 90, box) == box

    def test_wider_box_letterboxes_side_bands(self) -> None:
        fit = Deck.aspect_fit_rect(140, 190, QRectF(0, 0, 70, 90))
        assert fit.height() == pytest.approx(90)
        assert fit.width() / fit.height() == pytest.approx(140 / 190)
        assert fit.x() == pytest.approx((70 - fit.width()) / 2)
        assert fit.y() == pytest.approx(0)

    def test_taller_box_letterboxes_top_and_bottom(self) -> None:
        fit = Deck.aspect_fit_rect(100, 200, QRectF(0, 0, 70, 90))
        assert fit.width() == pytest.approx(45)
        assert fit.height() == pytest.approx(90)
        assert fit.x() == pytest.approx(12.5)

    def test_offset_box_stays_centered_inside_it(self) -> None:
        box = QRectF(82.5, 7, 35, 90)
        fit = Deck.aspect_fit_rect(70, 90, box)
        assert fit.width() / fit.height() == pytest.approx(70 / 90)
        assert fit.x() >= box.x()
        assert fit.y() >= box.y()
        assert fit.x() + fit.width() <= box.x() + box.width()
        assert fit.y() + fit.height() <= box.y() + box.height()
        assert fit.center().x() == pytest.approx(box.center().x())
        assert fit.center().y() == pytest.approx(box.center().y())

    def test_degenerate_content_falls_back_to_the_box(self) -> None:
        box = QRectF(1, 2, 70, 90)
        assert Deck.aspect_fit_rect(0, 90, box) == box
        assert Deck.aspect_fit_rect(70, 0, box) == box


class TestTransparentInitialization:
    """Rounded corners and transparent margins get deterministic pixels."""

    def test_rounded_corners_are_transparent(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        _make_deck(tmp_path, "round", ROUNDED_SVG)
        deck = Deck.Deck(_config(tmp_path), deck_type="round", width=70, height=98)
        img = deck.card("s", 14).toImage()
        for x, y in ((0, 0), (69, 0), (0, 97), (69, 97)):
            assert img.pixelColor(x, y).alpha() == 0
        # the face itself fills the box at a matching ratio
        assert img.pixelColor(35, 0).alpha() == 255
        assert img.pixelColor(0, 49).alpha() == 255

    @pytest.mark.parametrize("background", ["#ffffff", "#101418"])
    def test_transparent_insets_over_light_and_dark_backgrounds(self, qapp, tmp_path, background) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        _make_deck(tmp_path, "round", ROUNDED_SVG)
        deck = Deck.Deck(_config(tmp_path), deck_type="round", width=70, height=98)
        canvas = QPixmap(70, 98)
        canvas.fill(QColor(background))
        painter = QPainter(canvas)
        painter.drawPixmap(0, 0, deck.card("s", 14))
        painter.end()
        img = canvas.toImage()
        for x, y in ((0, 0), (69, 0), (0, 97), (69, 97)):
            assert img.pixelColor(x, y) == QColor(background)
        assert img.pixelColor(35, 49) == QColor("#ffffff")

    def test_back_is_cleared_and_fitted_too(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        _make_deck(tmp_path, "round", ROUNDED_SVG)
        deck = Deck.Deck(_config(tmp_path), deck_type="round", width=70, height=98)
        back = deck.back()
        assert (back.width(), back.height()) == (70, 98)
        img = back.toImage()
        assert img.pixelColor(0, 0).alpha() == 0
        assert img.pixelColor(35, 0).alpha() == 255


class TestAspectFittedFaces:
    """Faces keep their proportions whatever the allocated box."""

    @pytest.mark.parametrize("svg", [CIRCLE_SVG, CIRCLE_NO_ASPECT_SVG])
    def test_synthetic_circle_keeps_its_shape(self, qapp, tmp_path, svg) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        _make_deck(tmp_path, "circ", svg)
        deck = Deck.Deck(_config(tmp_path), deck_type="circ", width=70, height=90)
        img = deck.card("s", 14).toImage()
        min_x, min_y, max_x, max_y = _red_bbox(img)
        width = max_x - min_x + 1
        height = max_y - min_y + 1
        assert abs(width - height) <= 3  # round, not stretched into an ellipse
        assert (min_x + max_x) / 2 == pytest.approx(34.5, abs=2)  # centered
        # the side bands are really transparent
        for x in (0, 1, 2, 67, 68, 69):
            for y in range(0, 90, 5):
                assert img.pixelColor(x, y).alpha() == 0

    def test_repeated_renders_agree_at_same_size_and_dpr(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        _make_deck(tmp_path, "circ", CIRCLE_SVG)
        first = Deck.Deck(_config(tmp_path), deck_type="circ", width=70, height=90).card("s", 14)
        second = Deck.Deck(_config(tmp_path), deck_type="circ", width=70, height=90).card("s", 14)
        assert first.size() == second.size()
        assert first.devicePixelRatio() == second.devicePixelRatio()
        assert first.toImage() == second.toImage()
        # deterministic pixels: the band is transparent, not leftover memory
        assert first.toImage().pixelColor(0, 45).alpha() == 0


class TestRealArtworkAtEveryTarget:
    """Render every face in the shipped decks at viewer and replay sizes."""

    @pytest.mark.parametrize(
        "deck_type",
        [
            "simple",
            "simple_4color",
            "simple_flat_4color",
            "colour",
            "goodall",
            "pro_4c",
            "solid_4c",
            "jumbo_4c",
            "eclipse_4c",
            "circuit_4c",
            "carbon_4c",
            "riviera_4c",
            "sundae_4c",
            "tempo_4c",
            "orbit_4c",
            "prism_4c",
            "pop_4c",
            "kyoto_4c",
            "vitrail_4c",
            "rodeo_4c",
        ],
    )
    @pytest.mark.parametrize(("width", "height"), [(30, 42), (41, 52), (70, 90), (140, 180)])
    @pytest.mark.parametrize("dpr", [1.0, 2.0])
    def test_every_face_matches_its_aspect_fitted_source(
        self, qapp, deck_type, width, height, dpr
    ) -> None:
        assert qapp is not None  # a pixmap needs a live application
        deck = Deck.Deck(
            types.SimpleNamespace(graphics_path=str(REPO_GFX)),
            deck_type=deck_type,
            width=width,
            height=height,
            dpr=dpr,
        )
        for suit in "shdc":
            for rank in range(2, 15):
                card = deck.card(suit, rank)
                assert card.devicePixelRatio() == dpr
                assert card.width() == round(width * dpr)
                assert card.height() == round(height * dpr)
                token = {11: "j", 12: "q", 13: "k", 14: "a"}.get(rank, str(rank))
                reference = _reference_face(
                    REPO_GFX / "cards" / deck_type / f"{suit}_{token}.svg",
                    width,
                    height,
                    dpr,
                )
                assert card.toImage() == reference.toImage(), (
                    f"{deck_type} {suit}_{token} at {width}x{height} DPR {dpr}"
                )

    @pytest.mark.parametrize(("width", "height"), [(41, 52), (70, 90)])
    def test_simple_side_bands_are_transparent(self, qapp, width, height) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        # simple's 140x190 artwork is narrower than these boxes, so the
        # aspect fit leaves transparent side bands (goodall's artwork
        # bleeds past its viewBox and is pinned by the reference test above).
        deck = Deck.Deck(
            types.SimpleNamespace(graphics_path=str(REPO_GFX)),
            deck_type="simple",
            width=width,
            height=height,
        )
        img = deck.card("s", 14).toImage()
        for y in range(height):
            assert img.pixelColor(0, y).alpha() == 0
            assert img.pixelColor(width - 1, y).alpha() == 0

    def test_back_matches_the_aspect_fitted_reference(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(
            types.SimpleNamespace(graphics_path=str(REPO_GFX)),
            deck_type="simple",
            card_back="back04",
            width=70,
            height=90,
        )
        reference = _reference_face(REPO_GFX / "cards" / "backs" / "back04.svg", 70, 90)
        assert deck.back().toImage() == reference.toImage()
