"""The skin's tournament header is painted behind the live header text (#1353).

The renderer could draw a ``tournament_header.svg`` but the shared scene never asked
it to: a valid layer changed nothing on screen. These tests use a synthetic
high-contrast header and check the pixels of the scene itself, then of whole
offscreen frames for a tournament hand and a cash one.
"""

# pylint: disable=redefined-outer-name  # pytest fixtures

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.GuiReplayer import HEADER_HEIGHT, GuiReplayer
from fpdb_3_legacy.replay_render import RenderOptions, render_frame_image
from fpdb_3_legacy.replay_scene import HEADER_ART_MARGIN, ReplayScenePainter, SceneOptions
from fpdb_3_legacy.replay_skin_renderer import ReplaySkinRenderer, load_skin_renderer

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "hands" / "pokerstars" / "holdem"
GROUND = "#20262b"
HEADER_COLOUR = "#b000b0"


def _header_svg(colour: str = HEADER_COLOUR) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 116">'
        f'<rect width="680" height="116" fill="{colour}"/></svg>'
    )


def _skin(folder: Path, content: str, layer: str = "tournament_header") -> ReplaySkinRenderer | None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{layer}.svg").write_text(content, encoding="utf-8")
    return load_skin_renderer(folder)


def _lines(title: str, colour: str = "#eef3f7", width: int = 1224) -> list:
    """The header's draw commands as the replayer prepares them, tournament figures included."""
    title_font = QFont("Helvetica", 14, QFont.Weight.Bold)
    sub_font = QFont("Helvetica", 10, QFont.Weight.DemiBold)
    return [
        (title, QRectF(28, 18, width, 28), title_font, colour),
        ("HORSE  ·  RIVER  ·  action 12/20", QRectF(28, 48, width, 24), sub_font, "#9aa5ad"),
        ("#1  ·  Buy-in $10  ·  Tournament time: 01h 05m", QRectF(28, 70, width, 20), sub_font, "#9aa5ad"),
    ]


def _paint_header(skin: ReplaySkinRenderer | None, *, tournament: bool = True, width: int = 1280, **lines) -> QImage:
    options = SceneOptions(
        skin=skin,
        is_tournament=tournament,
        background_color=GROUND,
        canvas_rect=QRectF(0, 0, width, 400),
        header_lines=_lines(lines.get("title", "Hand"), lines.get("colour", "#eef3f7"), width - 56),
    )
    image = QImage(width, 400, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(GROUND))
    painter = QPainter(image)
    ReplayScenePainter(options)._draw_header(painter)
    painter.end()
    return image


def _extent(image: QImage, colour: str) -> QRectF:
    """The bounding box of the pixels of one exact colour."""
    wanted = QColor(colour).rgb()
    xs, ys = [], []
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixel(x, y) == wanted:
                xs.append(x)
                ys.append(y)
    return QRectF(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1) if xs else QRectF()


def test_the_header_layer_is_painted_behind_the_text(tmp_path: Path) -> None:
    image = _paint_header(_skin(tmp_path, _header_svg()))

    area = _extent(image, HEADER_COLOUR)
    assert area.left() <= 28 and area.top() <= 18, "the artwork starts before the text"
    assert area.bottom() <= HEADER_HEIGHT, "the artwork stays above the seats"
    # The text is on top: the area is not the artwork's colour alone.
    inside = {image.pixel(x, y) for y in range(20, 44) for x in range(28, 90)}
    assert len(inside) > 1


def test_no_tournament_decoration_in_cash_play(tmp_path: Path) -> None:
    skin = _skin(tmp_path, _header_svg())

    assert _paint_header(skin, tournament=False) == _paint_header(None, tournament=False)


@pytest.mark.parametrize("content", ["<svg this is not xml", '<svg xmlns="http://www.w3.org/2000/svg"></svg>'])
def test_a_broken_header_keeps_the_built_in_drawing(tmp_path: Path, content: str) -> None:
    broken = _skin(tmp_path, content)
    other_layer = _skin(tmp_path / "other", _header_svg(), layer="table_felt")

    assert _paint_header(broken) == _paint_header(None)
    assert _paint_header(other_layer) == _paint_header(None)


def test_the_header_is_clamped_to_a_narrow_canvas(tmp_path: Path) -> None:
    image = _paint_header(_skin(tmp_path, _header_svg()), width=560, title="A very long tournament name " * 8)

    area = _extent(image, HEADER_COLOUR)
    assert area.right() <= 560 - HEADER_ART_MARGIN


def test_a_longer_street_name_does_not_resize_the_header(tmp_path: Path) -> None:
    skin = _skin(tmp_path, _header_svg())
    title = "Tournament 1, $10 HORSE, a title wider than the line under it"

    assert _extent(_paint_header(skin, title=title), HEADER_COLOUR) == _extent(
        _paint_header(skin, title=title + "."), HEADER_COLOUR
    )


@pytest.mark.parametrize(("artwork", "ink"), [("#101420", "#17202a"), ("#f4f4f4", "#eef3f7"), ("#101420", "#eef3f7")])
def test_the_text_reads_on_the_artwork_in_both_themes(tmp_path: Path, artwork: str, ink: str) -> None:
    """A dark header under a light theme's dark ink, and the reverse, both stay readable."""
    image = _paint_header(_skin(tmp_path, _header_svg(artwork)), colour=ink, title="MMMMMMMM")

    pixels = {image.pixelColor(x, y).name() for y in range(20, 44) for x in range(28, 120)}
    best = max(color_contrast.contrast_ratio(pixel, artwork) for pixel in pixels)
    assert best >= color_contrast.TEXT_MIN


@pytest.mark.parametrize("tournament", [False, True])
@pytest.mark.parametrize(("artwork", "ink"), [("#06080e", "#17202a"), ("#f4f4f4", "#eef3f7"), ("#06080e", "#eef3f7")])
def test_the_text_reads_on_the_background_of_the_skin(
    tmp_path: Path, artwork: str, ink: str, tournament: bool, monkeypatch
) -> None:
    """A cash game has no header artwork: its title is written straight on the skin's background (#1354)."""
    skin = _skin(
        tmp_path,
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 9">'
        f'<rect width="16" height="9" fill="{artwork}"/></svg>',
        layer="background",
    )
    used: list[str] = []
    readable = color_contrast.readable_on
    monkeypatch.setattr(
        "fpdb_3_legacy.replay_scene.readable_on", lambda *args: used.append(readable(*args)) or used[-1]
    )

    _paint_header(skin, colour=ink, tournament=tournament)

    assert len(used) == 3
    assert all(color_contrast.contrast_ratio(colour, artwork) >= color_contrast.TEXT_MIN for colour in used)
    if ink == "#eef3f7" and artwork == "#06080e":
        assert used[0] == ink, "a colour that already reads is left alone"


def test_each_line_is_read_on_its_own_band(tmp_path: Path, monkeypatch) -> None:
    """A light band under the title and a dark one under the rest: one average would suit neither."""
    bands = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 116"><rect width="680" height="116" fill="#06080e"/>'
        '<rect width="680" height="55" fill="#f4f4f4"/></svg>'
    )
    used: list[str] = []
    readable = color_contrast.readable_on
    monkeypatch.setattr(
        "fpdb_3_legacy.replay_scene.readable_on", lambda *args: used.append(readable(*args)) or used[-1]
    )

    _paint_header(_skin(tmp_path, bands), colour="#eef3f7")

    assert color_contrast.contrast_ratio(used[0], "#f4f4f4") >= color_contrast.TEXT_MIN
    assert all(color_contrast.contrast_ratio(line, "#06080e") >= color_contrast.TEXT_MIN for line in used[1:])


def test_a_cut_title_is_read_on_the_part_that_shows(tmp_path: Path, monkeypatch) -> None:
    """The rest of a long title is off the canvas, where there is no artwork to read it on."""
    used: list[str] = []
    readable = color_contrast.readable_on
    monkeypatch.setattr(
        "fpdb_3_legacy.replay_scene.readable_on", lambda *args: used.append(readable(*args)) or used[-1]
    )

    title = "A very long tournament name " * 8
    _paint_header(_skin(tmp_path, _header_svg("#ffffff")), width=560, title=title, colour="#eef3f7")

    assert color_contrast.contrast_ratio(used[0], "#ffffff") >= color_contrast.TEXT_MIN


def test_the_ground_is_measured_where_the_text_is(tmp_path: Path) -> None:
    """Light at the top and dark below, the theme showing through."""
    half = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="3" fill="#ffffff"/></svg>'
    )
    skin = _skin(tmp_path, half, layer="background")

    assert skin is not None
    under = [("background", QRectF(0, 0, 1000, 1000))]
    assert skin.ground(under, QRectF(10, 10, 400, 100), GROUND) == "#ffffff"
    assert skin.ground(under, QRectF(10, 700, 400, 100), GROUND) == GROUND
    assert skin.ground(under, QRectF(), GROUND) in {GROUND, "#ffffff"}
    assert skin.ground([], QRectF(10, 10, 400, 100), GROUND) == GROUND


def _hand(qtbot, legacy_config, importer, fresh_db, tmp_path, name: str):
    copy = tmp_path / name
    copy.write_bytes((FIXTURES / name).read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT MAX(id) FROM Hands")
    (hand_id,) = cursor.fetchone()
    replayer = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.play_hand(0)
    return replayer


@pytest.mark.parametrize(("name", "decorated"), [("tournament_ko.txt", True), ("cash_nl_6max.txt", False)])
@pytest.mark.parametrize("dpr", [1.0, 2.0])
def test_offscreen_frames_of_a_tournament_and_a_cash_hand(
    qtbot, legacy_config, importer, fresh_db, tmp_path, name, decorated, dpr
) -> None:
    replayer = _hand(qtbot, legacy_config, importer, fresh_db, tmp_path, name)
    hand = replayer.replay_model.hand
    skin = _skin(tmp_path / "skin", _header_svg())
    options = {"logical_width": 800, "logical_height": 600, "dpr": dpr, "graphics_path": str(ROOT / "gfx")}

    plain = render_frame_image(hand, 0, RenderOptions(**options, skin_from_env=False)).image
    skinned = render_frame_image(hand, 0, RenderOptions(**options, skin=skin)).image

    assert (plain != skinned) is decorated
    # Nothing below the header moves: the seats, the cards and the table are the same pixels.
    top = int(HEADER_HEIGHT * dpr)
    below = (0, top, plain.width(), plain.height() - top)
    assert plain.copy(*below) == skinned.copy(*below)


def test_the_desktop_canvas_paints_the_header(qtbot, legacy_config, importer, fresh_db, tmp_path, monkeypatch) -> None:
    folder = tmp_path / "skin"
    _skin(folder, _header_svg())
    monkeypatch.setenv("FPDB_REPLAY_SKIN", str(folder))
    replayer = _hand(qtbot, legacy_config, importer, fresh_db, tmp_path, "tournament_ko.txt")
    replayer.resize(1280, 800)

    image = replayer.canvas.grab().toImage()

    assert image.pixelColor(int(12 * image.devicePixelRatio()), int(40 * image.devicePixelRatio())) == QColor(
        HEADER_COLOUR
    )


def test_an_offscreen_layer_is_rendered_at_the_painter_scale(tmp_path: Path) -> None:
    """A 2x frame scales its painter: the layer is rendered in those pixels, not enlarged from 1x."""
    skin = _skin(tmp_path, _header_svg())
    assert skin is not None
    image = QImage(400, 200, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.scale(2, 2)
    assert skin.draw_header(painter, QRectF(0, 0, 200, 100))
    painter.end()

    (layer,) = skin._cache.values()
    assert (layer.width(), layer.height()) == (400, 200)
