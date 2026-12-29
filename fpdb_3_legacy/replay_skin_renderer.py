"""SVG skins for the replayer: layered artwork drawn in place of the built-in painting (#1013).

A skin is a folder of SVG files, one per layer. Every layer is optional: the
replayer keeps painting a layer itself when the skin does not provide it, so a
skin can be built up one file at a time.

========================  =====================  ===================================
File                      Reference size         Drawn by
========================  =====================  ===================================
``background.svg``        1920 x 1080            the whole canvas
``table_felt.svg``        1200 x 660             the table rectangle, under the frame
``table_frame.svg``       1200 x 660             the table rectangle, over the felt
``player_frame.svg``      368 x 100              a seat panel
``player_active_frame.svg``  368 x 100           the panel of the player who just acted
``tournament_header.svg``  680 x 116             behind the header text, in tournaments only
========================  =====================  ===================================

This module only paints. It receives the rectangles the replayer has already
computed and holds no poker logic, no database access and no state of the hand.

Each layer is rendered once per size, in the physical pixels of the screen, into
a ``QImage`` and the image is reused until the size changes, so stepping through the actions of a hand does not
re-run the vector renderer. Layers that share a coordinate system (felt and
frame) are stretched to the same rectangle and so stay aligned.
"""

from __future__ import annotations

import json
import logging
import math
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from fpdb_3_legacy.replay_felt import ELLIPSE, SHAPES

log = logging.getLogger(__name__)

#: Optional metadata file in a skin folder declaring the shape of its felt artwork.
SKIN_METADATA_FILE = "skin.json"

LAYER_FILES: dict[str, str] = {
    "background": "background.svg",
    "table_felt": "table_felt.svg",
    "table_frame": "table_frame.svg",
    "player_frame": "player_frame.svg",
    "player_active_frame": "player_active_frame.svg",
    "tournament_header": "tournament_header.svg",
}

#: The size each layer is designed at. A reference, not a requirement: a layer is stretched to
#: the rectangle the replayer gives it, so another size of the same proportions is as good.
#: The felt and the frame have the proportions of the table rectangle, whose height is always 0.55 of its width
#: (``build_replay_layout``): a page of other proportions is drawn taller or flatter, and the ends of a stadium no
#: longer match the contour the seats follow.
#: A seat is twice the replayer's full-size panel (``PLAYER_PANEL_WIDTH`` x ``PLAYER_PANEL_HEIGHT``, 184 x 50):
#: with its proportions, the artwork is not flattened. A small window narrows the panel a little more.
LAYER_REFERENCE_SIZES: dict[str, tuple[int, int]] = {
    "background": (1920, 1080),
    "table_felt": (1200, 660),
    "table_frame": (1200, 660),
    "player_frame": (368, 100),
    "player_active_frame": (368, 100),
    "tournament_header": (680, 116),
}

# The images kept at once. A layer is rendered at one size per canvas size, so a handful is enough; the limit only
# stops a window being dragged through many sizes from holding every one of them.
CACHE_LIMIT = 24
# A side longer than this is not rendered: it is a miscomputed rectangle, not a screen.
MAX_SIDE = 8192


class ReplaySkin:
    """The layers of one skin folder, loaded and validated."""

    def __init__(self, layers: dict[str, QSvgRenderer], source: Path | None = None, felt_shape: str = ELLIPSE) -> None:
        self.layers = layers
        self.source = source
        self.felt_shape = felt_shape if felt_shape in SHAPES else ELLIPSE

    @classmethod
    def from_directory(cls, directory: str | Path) -> ReplaySkin:
        """Load the layers found in ``directory``.

        A file that is missing is skipped silently: a layer is optional. A file that is there but is not a usable SVG
        is skipped with a warning, so one broken layer does not take the whole skin down. An optional ``skin.json``
        may declare the shape of the felt artwork (``{"felt_shape": "stadium"}``) so seat geometry can follow it
        (#1110); a missing or invalid declaration leaves the default ellipse.
        """
        folder = Path(directory)
        layers: dict[str, QSvgRenderer] = {}
        for name, filename in LAYER_FILES.items():
            path = folder / filename
            if not path.is_file():
                continue
            renderer = QSvgRenderer(str(path))
            if not renderer.isValid() or renderer.viewBoxF().isEmpty():
                log.warning("Replayer skin: %s is not a usable SVG, layer %s skipped", path, name)
                continue
            layers[name] = renderer
        return cls(layers, folder, cls._declared_felt_shape(folder))

    @staticmethod
    def _declared_felt_shape(folder: Path) -> str:
        """The felt shape declared in ``skin.json``, or the default ellipse."""
        metadata = folder / SKIN_METADATA_FILE
        if not metadata.is_file():
            return ELLIPSE
        try:
            declared = json.loads(metadata.read_text(encoding="utf-8")).get("felt_shape", ELLIPSE)
        except (OSError, ValueError, AttributeError):
            log.warning("Replayer skin: %s is not readable, felt shape defaults to ellipse", metadata)
            return ELLIPSE
        if declared not in SHAPES:
            log.warning("Replayer skin: %s declares unknown felt shape %r, using ellipse", metadata, declared)
            return ELLIPSE
        return declared

    def has(self, *names: str) -> bool:
        return all(name in self.layers for name in names)

    def __bool__(self) -> bool:
        return bool(self.layers)


class ReplaySkinRenderer:
    """Paints the layers of a skin into rectangles given by the replayer."""

    def __init__(self, skin: ReplaySkin) -> None:
        self.skin = skin
        self._cache: OrderedDict[tuple[str, int, int, float, int | None], QImage] = OrderedDict()
        self._grounds: OrderedDict[tuple[object, ...], str] = OrderedDict()

    # -- what the skin provides ------------------------------------------------------------------------------------

    @property
    def draws_table_felt(self) -> bool:
        return self.skin.has("table_felt")

    @property
    def felt_shape(self) -> str:
        """The shape of the skin's felt artwork, declared in ``skin.json`` (#1110)."""
        return self.skin.felt_shape

    @property
    def draws_table_frame(self) -> bool:
        return self.skin.has("table_frame")

    @property
    def draws_player_frame(self) -> bool:
        """Whether the skin has a seat panel, the plain one or the active one."""
        return self.skin.has("player_frame") or self.skin.has("player_active_frame")

    @property
    def draws_background(self) -> bool:
        return self.skin.has("background")

    @property
    def draws_header(self) -> bool:
        return self.skin.has("tournament_header")

    # -- painting --------------------------------------------------------------------------------------------------

    def draw_background(self, painter: QPainter, rect: QRectF) -> bool:
        return self._draw(painter, "background", rect)

    def draw_table_felt(self, painter: QPainter, rect: QRectF) -> bool:
        return self._draw(painter, "table_felt", rect)

    def draw_table_frame(self, painter: QPainter, rect: QRectF) -> bool:
        return self._draw(painter, "table_frame", rect)

    def draw_player_frame(
        self, painter: QPainter, rect: QRectF, *, active: bool = False, tint: QColor | None = None
    ) -> bool:
        """A seat panel; the active one falls back on the plain one when the skin has no active frame.

        ``tint`` colours the light lines of the artwork, whatever its shape, and leaves its dark parts dark, so that
        what is written over the panel stays readable.

        Returns False when the skin has nothing for this state (a plain panel asked of a skin that only has the active
        one), so that the caller paints its own.
        """
        if active and self._draw(painter, "player_active_frame", rect, tint):
            return True
        return self._draw(painter, "player_frame", rect, tint)

    def draw_header(self, painter: QPainter, rect: QRectF) -> bool:
        return self._draw(painter, "tournament_header", rect)

    def ground(self, layers: Sequence[tuple[str, QRectF]], spot: QRectF, backdrop: str) -> str:
        """The average colour behind ``spot``, as ``#rrggbb``: ``layers`` painted over ``backdrop``, each in its place.

        Measured on the artwork alone, before any text is written over it.
        """
        key = (tuple((name, rect.getRect()) for name, rect in layers), spot.getRect(), backdrop)
        known = self._grounds.get(key)
        if known is not None:
            self._grounds.move_to_end(key)
            return known
        size = spot.toAlignedRect().size()
        shown = QImage(max(1, size.width()), max(1, size.height()), QImage.Format.Format_ARGB32_Premultiplied)
        shown.fill(QColor(backdrop))
        painter = QPainter(shown)
        for name, rect in layers:
            renderer = self.skin.layers.get(name)
            image = None if renderer is None or rect.isEmpty() else self._image(name, renderer, rect.size())
            if image is not None:
                painter.drawImage(rect.topLeft() - spot.topLeft(), image)
        painter.end()
        average = shown.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._grounds[key] = average.pixelColor(0, 0).name()
        while len(self._grounds) > CACHE_LIMIT:
            self._grounds.popitem(last=False)
        return self._grounds[key]

    def clear_cache(self) -> None:
        self._cache.clear()
        self._grounds.clear()

    # -- internals -------------------------------------------------------------------------------------------------

    def _draw(self, painter: QPainter, name: str, rect: QRectF, tint: QColor | None = None) -> bool:
        renderer = self.skin.layers.get(name)
        if renderer is None or rect.isEmpty():
            return False
        # An offscreen frame at 2x scales its painter rather than its device (#1115): both count.
        ratio = painter.device().devicePixelRatio() * (abs(painter.worldTransform().m11()) or 1.0)
        image = self._image(name, renderer, rect.size(), ratio, tint)
        if image is None:
            return False
        painter.drawImage(rect.topLeft(), image)
        return True

    def _image(
        self, name: str, renderer: QSvgRenderer, size: QSizeF, ratio: float = 1.0, tint: QColor | None = None
    ) -> QImage | None:
        """The layer at ``size``, in logical pixels, with ``ratio`` physical pixels for each of them."""
        width, height = math.ceil(size.width() * ratio), math.ceil(size.height() * ratio)
        if width <= 0 or height <= 0 or max(width, height) > MAX_SIDE:
            return None
        key = (name, width, height, ratio, tint.rgba() if tint is not None else None)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # Stretched, not fitted: the layers of a table share one coordinate system, and the table rectangle of the
        # replayer is not always the aspect ratio of the artwork.
        renderer.setAspectRatioMode(Qt.AspectRatioMode.IgnoreAspectRatio)
        renderer.render(painter, QRectF(0, 0, width, height))
        painter.end()
        if tint is not None:
            shape = image.copy()
            painter = QPainter(image)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            painter.fillRect(image.rect(), tint)
            # Multiplying also fills what was transparent: cut the artwork's own shape out again.
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.drawImage(0, 0, shape)
            painter.end()
        # Set once painted: the painters above work in physical pixels.
        image.setDevicePixelRatio(ratio)
        self._cache[key] = image
        while len(self._cache) > CACHE_LIMIT:
            self._cache.popitem(last=False)
        return image


def load_skin_renderer(directory: str | Path | None) -> ReplaySkinRenderer | None:
    """The renderer for a skin folder, or ``None`` when there is no folder or nothing usable in it."""
    if not directory:
        return None
    folder = Path(directory)
    if not folder.is_dir():
        log.warning("Replayer skin: %s is not a folder", folder)
        return None
    skin = ReplaySkin.from_directory(folder)
    return ReplaySkinRenderer(skin) if skin else None
