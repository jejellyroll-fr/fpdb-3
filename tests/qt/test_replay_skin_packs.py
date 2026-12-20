"""The replayer skins shipped with fpdb are complete, credited and drawn as intended (#1354)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from fpdb_3_legacy.replay_felt import SHAPES, STADIUM, FeltContour
from fpdb_3_legacy.replay_skin_renderer import LAYER_FILES, ReplaySkinRenderer, load_skin_renderer

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]

ROOT = Path(__file__).resolve().parents[2]
PACKS = sorted(path for path in (ROOT / "gfx" / "replay-skins").iterdir() if path.is_dir())
OBSIDIAN = ROOT / "gfx" / "replay-skins" / "obsidian"
#: The felt as Obsidian draws it, on the 1200 x 620 page the felt and the frame share.
PAGE = QRectF(0, 0, 1200, 620)
FELT = FeltContour(QRectF(114, 84, 972, 452), STADIUM)

# What Qt ignores or draws in its own way, what would freeze a hand into the artwork, and what would reach outside it.
NOT_IN_A_LAYER = ("<clipPath", "clip-path", "<mask", "<filter", "mix-blend-mode", "<text", "<image", "href", "<script")


def _skin(folder: Path) -> ReplaySkinRenderer:
    skin = load_skin_renderer(folder)
    assert skin is not None
    return skin


def _painted(layer: str, width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    assert _skin(OBSIDIAN)._draw(painter, layer, QRectF(0, 0, width, height))
    painter.end()
    return image


@pytest.mark.parametrize("pack", PACKS, ids=lambda pack: pack.name)
def test_every_file_of_a_pack_is_used_and_usable(pack: Path) -> None:
    layers = {path.name for path in pack.glob("*.svg")}

    assert layers <= set(LAYER_FILES.values())
    assert {LAYER_FILES[name] for name in _skin(pack).skin.layers} == layers
    assert {"table_felt.svg", "table_frame.svg"} <= layers, "a table needs its felt and its matching frame"
    assert json.loads((pack / "skin.json").read_text(encoding="utf-8"))["felt_shape"] in SHAPES
    for name in layers:
        source = (pack / name).read_text(encoding="utf-8")
        assert not [item for item in NOT_IN_A_LAYER if item in source], name


@pytest.mark.parametrize("pack", PACKS, ids=lambda pack: pack.name)
def test_a_pack_says_who_drew_it_and_under_which_licence(pack: Path) -> None:
    readme = (pack / "README.md").read_text(encoding="utf-8")

    assert re.search(r"\*\*Drawn by .+\*\*", readme)
    assert "Affero General Public License" in readme
    assert not [path.name for path in pack.glob("*.svg") if f"`{path.name}`" not in readme]


def test_the_packs_are_packaged_with_their_metadata_and_credit() -> None:
    manifest = (ROOT / "pyoxidizer.bzl").read_text(encoding="utf-8")

    for pattern in ("/gfx/**/*.svg", "/gfx/replay-skins/**/*.json", "/gfx/replay-skins/**/*.md"):
        assert f'CWD + "{pattern}"' in manifest


def test_the_obsidian_frame_leaves_the_felt_clear() -> None:
    """The glows of the corners spilled over the felt, under the cards of four seats."""
    frame = _painted("table_frame", 1200, 620)
    # Two pixels inside, clear of the inner border of the rail.
    inner = FeltContour(FELT.rect.adjusted(2, 2, -2, -2), STADIUM)

    stained = [
        (x, y)
        for y in range(84, 536, 3)
        for x in range(114, 1086, 3)
        if inner.contains_point(QRectF(x, y, 1, 1).center()) and frame.pixelColor(x, y).alpha()
    ]
    assert stained == []
    assert frame.pixelColor(165, 94).alpha(), "the glow is still there outside the rail"


def test_the_obsidian_felt_and_frame_meet() -> None:
    """Nothing of the felt shows outside its contour, and the rail covers its edge."""
    felt, frame = _painted("table_felt", 1200, 620), _painted("table_frame", 1200, 620)
    edge = FeltContour(FELT.rect.adjusted(-2, -2, 2, 2), STADIUM)

    for y in range(0, 620, 5):
        for x in range(0, 1200, 5):
            inside = FELT.contains_point(QRectF(x, y, 1, 1).center())
            if not edge.contains_point(QRectF(x, y, 1, 1).center()):
                assert not felt.pixelColor(x, y).alpha(), (x, y)
            elif inside:
                assert felt.pixelColor(x, y).alpha() or frame.pixelColor(x, y).alpha(), (x, y)
    assert _skin(OBSIDIAN).felt_shape == STADIUM


@pytest.mark.parametrize("layer", ["player_frame", "player_active_frame"])
def test_the_obsidian_seats_hold_two_lines_of_text(layer: str) -> None:
    """The name and the action are written on the seat's own panel, not across its border."""
    seat = _painted(layer, 185, 50)
    middle = [seat.pixelColor(92, y) for y in range(7, 43)]

    assert all(colour.alpha() == 255 for colour in middle)
    # Where the glyphs are (the replayer centres the lines at 14 and 36): dark, without a bright line through them.
    assert max(seat.pixelColor(92, y).lightness() for y in (*range(9, 20), *range(31, 41))) < 70
