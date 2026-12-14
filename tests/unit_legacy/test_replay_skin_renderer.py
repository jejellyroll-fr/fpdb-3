from pathlib import Path

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from fpdb_3_legacy.replay_skin_renderer import (
    CACHE_LIMIT,
    ReplaySkin,
    ReplaySkinRenderer,
    load_skin_renderer,
)

_RED_DISC = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
    '<ellipse cx="50" cy="25" rx="50" ry="25" fill="#ff0000"/></svg>'
)
_BLUE_BAR = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
    '<rect x="0" y="0" width="100" height="50" fill="#0000ff"/></svg>'
)
# A clip-path and a mask, the two features Qt documents differently: the skin must not depend on either failing.
_CLIPPED = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
    '<clipPath id="c"><ellipse cx="50" cy="25" rx="50" ry="25"/></clipPath>'
    '<g clip-path="url(#c)"><rect width="100" height="50" fill="#00ff00"/></g></svg>'
)


def _skin_dir(tmp_path: Path, **files: str) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (tmp_path / f"{name}.svg").write_text(content, encoding="utf-8")
    return tmp_path


def _canvas(width: int = 200, height: int = 100) -> tuple[QImage, QPainter]:
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    return image, QPainter(image)


def test_missing_folder_or_empty_folder_gives_no_renderer(tmp_path: Path) -> None:
    assert load_skin_renderer(None) is None
    assert load_skin_renderer("") is None
    assert load_skin_renderer(tmp_path / "nope") is None
    assert load_skin_renderer(tmp_path) is None


def test_only_the_layers_present_are_loaded(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_RED_DISC))

    assert renderer is not None
    assert renderer.draws_table
    assert not renderer.draws_player_frame
    assert not renderer.draws_header
    assert set(renderer.skin.layers) == {"table_felt"}


def test_a_broken_layer_is_skipped_and_the_others_kept(tmp_path: Path) -> None:
    folder = _skin_dir(tmp_path, table_felt=_RED_DISC, table_frame="<svg this is not xml")

    skin = ReplaySkin.from_directory(folder)

    assert set(skin.layers) == {"table_felt"}


def test_a_layer_without_a_viewbox_size_is_skipped(tmp_path: Path) -> None:
    folder = _skin_dir(tmp_path, player_frame='<svg xmlns="http://www.w3.org/2000/svg"></svg>')

    assert not ReplaySkin.from_directory(folder)


def test_the_layer_is_stretched_to_the_rectangle(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_RED_DISC))
    assert renderer is not None
    image, painter = _canvas()

    assert renderer.draw_table(painter, QRectF(20, 10, 160, 80))
    painter.end()

    assert image.pixelColor(100, 50) == QColor("#ff0000")
    # The corner of the rectangle lies outside the ellipse: the layer's transparency is kept.
    assert image.pixelColor(21, 11).alpha() == 0
    # Outside the rectangle nothing is painted.
    assert image.pixelColor(2, 2).alpha() == 0


def test_the_frame_is_drawn_over_the_felt(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_RED_DISC, table_frame=_BLUE_BAR))
    assert renderer is not None
    image, painter = _canvas()

    renderer.draw_table(painter, QRectF(0, 0, 200, 100))
    painter.end()

    assert image.pixelColor(100, 50) == QColor("#0000ff")


def test_a_layer_with_a_clip_path_still_loads_and_paints(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_CLIPPED))
    assert renderer is not None
    image, painter = _canvas()

    assert renderer.draw_table(painter, QRectF(0, 0, 200, 100))
    painter.end()

    assert image.pixelColor(100, 50) == QColor("#00ff00")


@pytest.mark.xfail(
    reason="QtSvg ignores clipPath (checked on PySide6 6.11.1): artwork must stay inside its shape", strict=False
)
def test_clip_path_is_not_relied_on(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_CLIPPED))
    assert renderer is not None
    image, painter = _canvas()

    renderer.draw_table(painter, QRectF(0, 0, 200, 100))
    painter.end()

    assert image.pixelColor(1, 1).alpha() == 0


def test_the_active_frame_falls_back_on_the_plain_one(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, player_frame=_RED_DISC))
    assert renderer is not None
    image, painter = _canvas()

    assert renderer.draw_player_frame(painter, QRectF(0, 0, 200, 100), active=True)
    painter.end()

    assert image.pixelColor(100, 50) == QColor("#ff0000")


def test_the_active_frame_is_used_when_the_skin_has_one(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, player_frame=_RED_DISC, player_active_frame=_BLUE_BAR))
    assert renderer is not None
    plain, plain_painter = _canvas()
    active, active_painter = _canvas()

    renderer.draw_player_frame(plain_painter, QRectF(0, 0, 200, 100))
    renderer.draw_player_frame(active_painter, QRectF(0, 0, 200, 100), active=True)
    plain_painter.end()
    active_painter.end()

    assert plain.pixelColor(100, 50) == QColor("#ff0000")
    assert active.pixelColor(100, 50) == QColor("#0000ff")


def test_table_layers_are_reported_independently(tmp_path: Path) -> None:
    felt_only = load_skin_renderer(_skin_dir(tmp_path / "a", table_felt=_RED_DISC))
    frame_only = load_skin_renderer(_skin_dir(tmp_path / "b", table_frame=_BLUE_BAR))
    assert felt_only is not None
    assert frame_only is not None

    assert (felt_only.draws_table_felt, felt_only.draws_table_frame) == (True, False)
    assert (frame_only.draws_table_felt, frame_only.draws_table_frame) == (False, True)


def test_an_active_only_skin_has_a_player_frame_but_only_for_the_active_seat(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, player_active_frame=_BLUE_BAR))
    assert renderer is not None
    image, painter = _canvas()

    assert renderer.draws_player_frame
    assert not renderer.draw_player_frame(painter, QRectF(0, 0, 200, 100))
    assert renderer.draw_player_frame(painter, QRectF(0, 0, 200, 100), active=True)
    painter.end()

    assert image.pixelColor(100, 50) == QColor("#0000ff")


def test_a_layer_the_skin_lacks_draws_nothing(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_RED_DISC))
    assert renderer is not None
    image, painter = _canvas()

    assert not renderer.draw_background(painter, QRectF(0, 0, 200, 100))
    assert not renderer.draw_header(painter, QRectF(0, 0, 200, 100))
    assert not renderer.draw_player_frame(painter, QRectF(0, 0, 200, 100))
    painter.end()

    assert image.pixelColor(100, 50).alpha() == 0


@pytest.mark.parametrize("rect", [QRectF(), QRectF(0, 0, 0, 50), QRectF(0, 0, 50, 0), QRectF(0, 0, 100000, 100)])
def test_an_empty_or_absurd_rectangle_is_ignored(tmp_path: Path, rect: QRectF) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_RED_DISC))
    assert renderer is not None
    _image, painter = _canvas()

    assert not renderer.draw_table(painter, rect)
    painter.end()


def test_a_layer_is_rendered_once_per_size(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_RED_DISC))
    assert renderer is not None
    layer = renderer.skin.layers["table_felt"]

    first = renderer._image("table_felt", layer, QRectF(0, 0, 160, 80).size().toSize())
    again = renderer._image("table_felt", layer, QRectF(5, 5, 160, 80).size().toSize())
    other = renderer._image("table_felt", layer, QRectF(0, 0, 161, 80).size().toSize())

    assert first is again
    assert other is not first


def test_the_cache_is_bounded(tmp_path: Path) -> None:
    renderer = load_skin_renderer(_skin_dir(tmp_path, table_felt=_RED_DISC))
    assert isinstance(renderer, ReplaySkinRenderer)
    layer = renderer.skin.layers["table_felt"]

    for width in range(10, 10 + CACHE_LIMIT + 10):
        renderer._image("table_felt", layer, QRectF(0, 0, width, 10).size().toSize())

    assert len(renderer._cache) == CACHE_LIMIT
