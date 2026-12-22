# Deck.py
# PokerStats, an online poker statistics tracking software for Linux
# Copyright (C) 2007-2011 Mika Boström <bostik@iki.fi>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
"""Deck.py.

Helper class for mucked card display. Loads specified deck from SVG
images and returns it as a dict of pixbufs.

Issue #1183: the selector and the loader share one inventory scan of the
cards artwork directory. Only complete sets (52 faces present, readable
and valid SVG) are selectable; an incomplete or corrupt request falls
back to a complete deck with a diagnostic listing the bad faces, and an
explicit placeholder is used when even the fallback is broken. A hidden
card is never revealed: the placeholders are an "unknown" face and a
face-down pattern, never real artwork.

Issue #1184: every render clears the pixmap to transparent, aspect-fits
and centers the face in the allocated box, and ends the painter reliably,
so rounded corners and transparent margins get deterministic pixels and
card proportions are preserved in every target.

Issue #1185: the deck accepts a logical size and a device pixel ratio,
renders at the corresponding physical size with the DPR recorded, and
serves faces and backs on demand through a bounded cache keyed by asset
identity/revision, kind, logical size, DPR and presentation settings.
Constructing a deck rasterizes nothing; QPixmap work stays on the GUI
thread.

Issue #1192: below 36 logical pixels a face is drawn without the group its
pack marks as decoration, so texture never competes with rank and suit.
"""

from __future__ import annotations

import os
import re
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QRectF, Qt, QThread
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("deck")

SUITS = ("s", "h", "d", "c")
#: Rank tokens as they appear in face filenames, with their card value.
FACE_RANKS = (
    ("2", 2),
    ("3", 3),
    ("4", 4),
    ("5", 5),
    ("6", 6),
    ("7", 7),
    ("8", 8),
    ("9", 9),
    ("10", 10),
    ("j", 11),
    ("q", 12),
    ("k", 13),
    ("a", 14),
)
#: The 52 face filenames a complete deck must provide.
FACE_FILENAMES = tuple(f"{suit}_{token}.svg" for suit in SUITS for token, _rank in FACE_RANKS)
#: Rank lookup for rank(); tokens are upper-cased before the lookup.
RANK_LOOKUP = {
    "2": 2,
    "3": 3,
    "4": 4,
    "5": 5,
    "6": 6,
    "7": 7,
    "8": 8,
    "9": 9,
    "T": 10,
    "J": 11,
    "Q": 12,
    "K": 13,
    "A": 14,
}
#: Rank values a card() request may ask for; anything else raises KeyError.
VALID_RANKS = frozenset(rank for _token, rank in FACE_RANKS)
_RANK_TOKEN = {rank: token for token, rank in FACE_RANKS}
#: Entries of the cards directory that are not deck sets.
NON_DECK_ENTRIES = frozenset({"backs", "readme"})
DEFAULT_DECK_TYPE = "simple"
DEFAULT_CARD_BACK = "back04"
#: Name of the explicit placeholder used when no complete deck exists.
PLACEHOLDER_DECK_TYPE = "unknown"
#: Fill colors of the explicit placeholders; never a real face or back.
UNKNOWN_FACE_FILL = "#40464d"
FACE_DOWN_FILL = "#1f3a5f"

#: Presentation settings baked into the render; bump when they change so
#: cached pixmaps are not served across presentation revisions (#1185).
RENDER_PRESENTATION = "aspect-fit-v1"

#: A face drawn narrower than this, in logical pixels, leaves its decoration out (#1192).
COMPACT_BELOW = 36
#: The decoration a generated pack marks as removable. Artwork without this group is drawn as it is.
_DETAIL_GROUP = re.compile(rb'<g id="fpdb-detail">.*?</g>', re.DOTALL)

#: Bound of the shared render cache, in physical bytes (ARGB32 estimate).
#: 32 MiB holds several deck/size/DPR combinations; older entries are
#: evicted least-recently-used when the bound is exceeded (#1185).
MAX_CACHE_BYTES = 32 * 1024 * 1024

#: Cache key: asset path, mtime_ns, file size, logical w, logical h, DPR,
#: presentation revision, kind ("face" or "back").
CacheKey = tuple[str, int, int, int, int, float, str, str]


@dataclass
class DeckInventory:
    """One scan of the cards artwork directory, shared by selector and loader.

    Attributes:
        decks: Complete sets (all 52 faces present, readable and valid SVG), sorted.
        rejected_decks: Set name -> face filenames missing, unreadable or invalid.
        backs: Usable card back names (without the .svg suffix), sorted.
        rejected_backs: Back name -> why it was rejected.
    """

    decks: tuple[str, ...] = ()
    rejected_decks: dict[str, tuple[str, ...]] = field(default_factory=dict)
    backs: tuple[str, ...] = ()
    rejected_backs: dict[str, str] = field(default_factory=dict)


def _is_readable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.R_OK)


def _is_valid_svg(path: Path) -> bool:
    return QSvgRenderer(str(path)).isValid()


def _face_problems(deck_dir: Path) -> tuple[str, ...]:
    """Face filenames of a set that are missing, unreadable or invalid SVG."""
    problems = []
    for filename in FACE_FILENAMES:
        face = deck_dir / filename
        if not _is_readable_file(face) or not _is_valid_svg(face):
            problems.append(filename)
    return tuple(problems)


def _scan_backs(backs_dir: Path) -> tuple[tuple[str, ...], dict[str, str]]:
    """Usable back names and the rejected ones with their reason."""
    usable: list[str] = []
    rejected: dict[str, str] = {}
    try:
        names = sorted(os.listdir(backs_dir))
    except OSError:
        return (), {}
    for name in names:
        path = backs_dir / name
        if not name.endswith(".svg") or not path.is_file():
            continue
        back = name[: -len(".svg")]
        if not _is_readable_file(path):
            rejected[back] = "unreadable"
        elif not _is_valid_svg(path):
            rejected[back] = "invalid SVG"
        else:
            usable.append(back)
    return tuple(usable), rejected


def scan_deck_inventory(cards_path: str | Path) -> DeckInventory:
    """Scan the cards artwork directory once; selector and loader share it.

    Only complete sets are listed. Incomplete or corrupt sets are rejected
    with the list of their bad faces. Backs are checked separately;
    unrelated extras and source entries (backs, readme, loose files) are
    ignored.
    """
    root = Path(cards_path)
    decks: list[str] = []
    rejected_decks: dict[str, tuple[str, ...]] = {}
    backs: tuple[str, ...] = ()
    rejected_backs: dict[str, str] = {}
    try:
        entries = sorted(os.listdir(root))
    except OSError as exc:
        log.warning("Card artwork directory %s cannot be listed: %s", root, exc)
        return DeckInventory()
    for name in entries:
        path = root / name
        if name == "backs":
            if path.is_dir():
                backs, rejected_backs = _scan_backs(path)
            continue
        if name in NON_DECK_ENTRIES or not path.is_dir():
            continue
        problems = _face_problems(path)
        if problems:
            rejected_decks[name] = problems
            log.debug("Deck '%s' rejected, missing or invalid faces: %s", name, ", ".join(problems))
        else:
            decks.append(name)
    return DeckInventory(tuple(decks), rejected_decks, backs, rejected_backs)


def available_deck_types(inventory: DeckInventory) -> list[str]:
    """Deck types the selector may offer: complete sets, or the placeholder name."""
    return list(inventory.decks) or [PLACEHOLDER_DECK_TYPE]


def _fallback_deck_type(inventory: DeckInventory) -> str:
    if DEFAULT_DECK_TYPE in inventory.decks:
        return DEFAULT_DECK_TYPE
    if inventory.decks:
        return inventory.decks[0]
    return PLACEHOLDER_DECK_TYPE


def resolve_deck_type(inventory: DeckInventory, requested: str) -> str:
    """Resolve a requested deck to a complete one, with a diagnostic.

    Falls back to the default deck, then to the first complete set, then
    to the explicit placeholder name when nothing complete exists.
    """
    if requested in inventory.decks:
        return requested
    if requested in inventory.rejected_decks:
        log.warning(
            "Deck '%s' is incomplete or corrupt (missing or invalid faces: %s)",
            requested,
            ", ".join(inventory.rejected_decks[requested]),
        )
    else:
        log.warning("Deck '%s' is not installed", requested)
    fallback = _fallback_deck_type(inventory)
    if fallback == PLACEHOLDER_DECK_TYPE:
        log.warning("No complete deck is available; using the explicit '%s' placeholder", PLACEHOLDER_DECK_TYPE)
    else:
        log.warning("Falling back to deck '%s'", fallback)
    return fallback


def resolve_card_back(inventory: DeckInventory, requested: str) -> str | None:
    """Resolve a requested card back to a usable one.

    Returns None when no back is usable: the loader then shows the
    explicit face-down placeholder rather than any card face.
    """
    if requested in inventory.backs:
        return requested
    reason = inventory.rejected_backs.get(requested)
    if reason is not None:
        log.warning("Card back '%s' was rejected: %s", requested, reason)
    else:
        log.warning("Card back '%s' is not installed", requested)
    if DEFAULT_CARD_BACK in inventory.backs:
        fallback: str | None = DEFAULT_CARD_BACK
    elif inventory.backs:
        fallback = inventory.backs[0]
    else:
        log.warning("No usable card back; using the explicit face-down placeholder")
        return None
    log.warning("Falling back to card back '%s'", fallback)
    return fallback


def aspect_fit_rect(content_width: float, content_height: float, box: QRectF) -> QRectF:
    """The largest rect inside ``box`` keeping the content's aspect ratio, centered.

    Painting a face into this rect preserves its proportions whatever the
    allocated box, and drawing a pixmap into it never re-stretches the
    pixmap (#1184). Degenerate content or box falls back to the box itself.
    """
    if content_width <= 0 or content_height <= 0 or box.width() <= 0 or box.height() <= 0:
        return QRectF(box)
    scale = min(box.width() / content_width, box.height() / content_height)
    width = content_width * scale
    height = content_height * scale
    return QRectF(
        box.x() + (box.width() - width) / 2,
        box.y() + (box.height() - height) / 2,
        width,
        height,
    )


def _asset_revision(path: Path) -> tuple[int, int]:
    """The (mtime_ns, size) revision of an asset file; (0, 0) when unreadable."""
    try:
        stat = path.stat()
    except OSError:
        return (0, 0)
    return (stat.st_mtime_ns, stat.st_size)


def _pixmap_bytes(pm: QPixmap) -> int:
    """Physical memory estimate of a pixmap (ARGB32)."""
    return pm.width() * pm.height() * 4


def _current_screen_dpr() -> float:
    """The device pixel ratio of the primary screen, 1.0 when unknown (#1185)."""
    app = QGuiApplication.instance()
    if app is None:
        return 1.0
    screen = app.primaryScreen()
    if screen is None:
        return 1.0
    return float(screen.devicePixelRatio())


def _require_gui_thread() -> None:
    """QPixmap operations must stay on the GUI thread (#1185)."""
    app = QGuiApplication.instance()
    if app is not None and QThread.currentThread() is not app.thread():
        raise RuntimeError("Deck pixmap operations must stay on the GUI thread (#1185)")


class _RenderCache:
    """Bounded LRU cache of physical-resolution card renders (#1185).

    The DPR is part of the key, so a higher-DPR request can never be served
    a lower-DPR entry that would have to be upscaled. A loader that refuses
    the asset (None, #1183 semantics) yields the caller's explicit
    placeholder. Eviction is least-recently-used and always keeps at least
    one entry.
    """

    def __init__(self) -> None:
        self._entries: OrderedDict[CacheKey, QPixmap] = OrderedDict()
        self.bytes = 0
        self.high_water_bytes = 0
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get_or_render(
        self, key: CacheKey, render: Callable[[], QPixmap | None], blank: Callable[[], QPixmap]
    ) -> QPixmap:
        """Serve a render from the cache, rendering on miss (#1185)."""
        _require_gui_thread()
        hit = self._entries.get(key)
        if hit is not None:
            self.hits += 1
            self._entries.move_to_end(key)
            return hit
        self.misses += 1
        pm = render()
        if pm is None:
            pm = blank()
        self._entries[key] = pm
        self.bytes += _pixmap_bytes(pm)
        self.high_water_bytes = max(self.high_water_bytes, self.bytes)
        while self.bytes > MAX_CACHE_BYTES and len(self._entries) > 1:
            _, evicted = self._entries.popitem(last=False)
            self.bytes -= _pixmap_bytes(evicted)
            self.evictions += 1
        return pm

    def clear(self) -> None:
        """Drop every cached render and reset the monitoring counters."""
        self._entries.clear()
        self.bytes = 0
        self.high_water_bytes = 0
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def stats(self) -> dict[str, int]:
        """Monitoring snapshot (#1185)."""
        return {
            "entries": len(self._entries),
            "bytes": self.bytes,
            "high_water_bytes": self.high_water_bytes,
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
        }


_cache: _RenderCache = _RenderCache()


def cache_stats() -> dict[str, int]:
    """Monitoring snapshot of the shared render cache (#1185)."""
    return _cache.stats()


def clear_cache() -> None:
    """Drop every cached render and reset the monitoring counters (#1185)."""
    _cache.clear()


def _without_detail(artwork: bytes, renderer: QSvgRenderer) -> QSvgRenderer:
    """The face without its marked decoration, or the given renderer when it marks none (#1192)."""
    plain, removed = _DETAIL_GROUP.subn(b"", artwork)
    if not removed:
        return renderer
    compact = QSvgRenderer(QByteArray(plain))
    return compact if compact.isValid() else renderer


class Deck:
    """Card deck for mucked card display.

    The requested set is resolved against the shared inventory scan
    (#1183): an incomplete or corrupt request falls back to a complete
    deck, and explicit placeholders are used when even the fallback is
    broken. Rendering is on demand through the shared bounded cache
    (#1185): constructing a deck rasterizes nothing, and the first
    card()/back() access renders at the physical resolution (logical size
    x DPR) with the DPR recorded.
    """

    def __init__(
        self,
        config: Any,
        deck_type: str = DEFAULT_DECK_TYPE,
        card_back: str = DEFAULT_CARD_BACK,
        width: int = 30,
        height: int = 42,
        dpr: float | None = None,
    ) -> None:
        """Initialize the deck; render nothing yet (#1183, #1185).

        Args:
            config: Configuration object with graphics path
            deck_type: Type of deck to load (default: "simple"); resolved to a
                complete set, with a diagnostic when it is not one
            card_back: Card back design name (default: "back04"); resolved to
                a usable back, or None for the face-down placeholder
            width: Logical card width in pixels (default: 30)
            height: Logical card height in pixels (default: 42)
            dpr: Device pixel ratio to render at; when None the deck follows
                the primary screen's DPR and re-syncs on screen changes
                (default: None)
        """
        self.__width = width
        self.__height = height
        graphics_path = Path(config.graphics_path)
        inventory = scan_deck_inventory(graphics_path / "cards")
        #: The deck actually loaded, which may differ from the request.
        self.deck_type: str = resolve_deck_type(inventory, deck_type or DEFAULT_DECK_TYPE)
        #: The back actually loaded, or None when the face-down placeholder is used.
        self.card_back: str | None = resolve_card_back(inventory, card_back or DEFAULT_CARD_BACK)
        self.__cardspath = graphics_path / "cards" / self.deck_type
        self.__backs_path = graphics_path / "cards" / "backs"
        self.__rank_vals: dict[str, int] = dict(RANK_LOOKUP)
        self.__dpr_locked = dpr is not None
        self.__dpr = float(dpr) if dpr is not None else _current_screen_dpr()
        # Placeholders are built lazily, only when a fallback actually needs
        # them, at the current physical size, so the normal path pays nothing
        # for them.
        self.__unknown_face: QPixmap | None = None
        self.__unknown_face_dpr = 0.0
        self.__face_down: QPixmap | None = None
        self.__face_down_dpr = 0.0
        #: True when any explicit placeholder (unknown face or face-down back) is in use.
        self.placeholders_used: bool = self.deck_type == PLACEHOLDER_DECK_TYPE or self.card_back is None
        # No eager rasterization (#1185): faces and the back render on first
        # use, through the shared bounded cache, at physical resolution.

    @property
    def dpr(self) -> float:
        """The device pixel ratio this deck renders at (#1185)."""
        return self.__dpr

    def set_device_pixel_ratio(self, dpr: float) -> None:
        """Pin a new device DPR (#1185).

        The DPR is part of the cache key, so subsequent card()/back() calls
        render at the new DPR instead of upscaling the old entries, which
        stay cached (bounded) for screens that move back. An explicitly set
        DPR is pinned: later screen changes no longer auto-sync this deck.
        """
        self.__dpr_locked = True
        self.__dpr = float(dpr)

    def __sync_dpr(self) -> None:
        """Follow the screen DPR unless it was pinned explicitly (#1185).

        The DPR is part of the cache key, so a changed screen DPR simply
        produces fresh cache keys: the next access re-renders at the new
        DPR rather than upscaling a cached lower-DPR pixmap.
        """
        if self.__dpr_locked:
            return
        self.__dpr = _current_screen_dpr()

    def __physical_size(self) -> tuple[int, int]:
        """The physical pixel size to render at: logical size x DPR (#1185)."""
        return (max(1, round(self.__width * self.__dpr)), max(1, round(self.__height * self.__dpr)))

    def __unknown(self) -> QPixmap:
        if self.__unknown_face is None or self.__unknown_face_dpr != self.__dpr:
            self.__unknown_face = self.__make_unknown_face()
            self.__unknown_face_dpr = self.__dpr
        return self.__unknown_face

    def __facedown(self) -> QPixmap:
        if self.__face_down is None or self.__face_down_dpr != self.__dpr:
            self.__face_down = self.__make_face_down()
            self.__face_down_dpr = self.__dpr
        return self.__face_down

    def __make_unknown_face(self) -> QPixmap:
        """The explicit 'unknown' face: no rank, no suit, no font needed.

        A framed card with a ring and a dot -- an abstract question mark --
        so it can never be mistaken for a real card or reveal a hidden one.
        Rendered at the physical size with the DPR recorded, and painted in
        logical coordinates, which the painter scales (#1185).
        """
        pm = QPixmap(*self.__physical_size())
        pm.setDevicePixelRatio(self.__dpr)
        pm.fill(QColor(UNKNOWN_FACE_FILL))
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ink = QColor("#e8e8e8")
        painter.setPen(ink)
        width, height = self.__width, self.__height  # logical: the painter applies the DPR
        painter.drawRect(1, 1, width - 3, height - 3)
        side = max(width, height)
        ring = QRectF(width / 2 - side / 8, height / 5, side / 4, side / 4)
        painter.drawEllipse(ring)
        painter.setBrush(QBrush(ink))
        dot = QRectF(width / 2 - side / 20, height * 3 / 5, side / 10, side / 10)
        painter.drawEllipse(dot)
        painter.end()
        return pm

    def __make_face_down(self) -> QPixmap:
        """The explicit face-down placeholder for a missing back.

        A framed cross pattern: it reads as a card back and never as a
        face, so a hidden card is never revealed. Rendered at the physical
        size with the DPR recorded, and painted in logical coordinates,
        which the painter scales (#1185).
        """
        pm = QPixmap(*self.__physical_size())
        pm.setDevicePixelRatio(self.__dpr)
        pm.fill(QColor(FACE_DOWN_FILL))
        painter = QPainter(pm)
        painter.setPen(QColor("#9db8d2"))
        width, height = self.__width, self.__height  # logical: the painter applies the DPR
        painter.drawRect(2, 2, width - 5, height - 5)
        painter.drawLine(2, 2, width - 3, height - 3)
        painter.drawLine(2, height - 3, width - 3, 2)
        painter.end()
        return pm

    def __load_svg(self, path: Path, kind: str, scale: float = 1.0) -> QPixmap | None:
        """Render one SVG at physical resolution, or None when not renderable.

        The pixmap is cleared to transparent before painting, the face is
        aspect-fitted and centered in the allocated box, the DPR is
        recorded, and the painter is always ended, so rounded corners and
        transparent margins get deterministic pixels (#1184, #1185).
        Painting happens in LOGICAL coordinates: a painter opened on a
        DPR-tagged pixmap already scales by the DPR, so a physical-size
        target would apply it twice, zooming and clipping the artwork
        (#1185 review). Returns None for an invalid asset (#1183); callers
        fall back to the explicit placeholders.
        """
        try:
            artwork = path.read_bytes()
        except OSError:
            return None
        renderer = QSvgRenderer(QByteArray(artwork))
        if not renderer.isValid():
            return None
        physical_w, physical_h = self.__physical_size()
        pm = QPixmap(physical_w, physical_h)
        pm.setDevicePixelRatio(self.__dpr)
        pm.fill(Qt.GlobalColor.transparent)
        target = self.__target_rect(renderer)
        if kind == "face" and target.width() * scale < COMPACT_BELOW:
            renderer = _without_detail(artwork, renderer)
        painter = QPainter(pm)
        try:
            renderer.render(painter, target)
        finally:
            painter.end()
        return pm

    def __target_rect(self, renderer: QSvgRenderer) -> QRectF:
        """The aspect-fitted, centered rect to paint a face into, in logical pixels.

        The painter opened on the DPR-tagged pixmap applies the DPR itself,
        so the box is the deck's logical size (#1184, #1185).
        """
        box = QRectF(0, 0, self.__width, self.__height)
        view_box = renderer.viewBoxF()
        if not view_box.isEmpty():
            return aspect_fit_rect(view_box.width(), view_box.height(), box)
        size = renderer.defaultSize()
        return aspect_fit_rect(size.width(), size.height(), box)

    def __drawn_width(self, box_width: float | None = None) -> float:
        """Width of a 14:19 face in this deck's box, once the box is scaled to ``box_width``."""
        fitted = aspect_fit_rect(140, 190, QRectF(0, 0, self.__width, self.__height)).width()
        return fitted if box_width is None else fitted * box_width / self.__width

    def __cached(self, path: Path, kind: str, blank: Callable[[], QPixmap], scale: float = 1.0) -> QPixmap:
        """The cached render of one asset at this deck's size and DPR (#1185).

        A refused render (None, #1183) is replaced by the caller's explicit
        placeholder and flags ``placeholders_used``.
        """
        mtime_ns, size = _asset_revision(path)
        key: CacheKey = (
            str(path),
            mtime_ns,
            size,
            self.__width,
            self.__height,
            self.__dpr,
            RENDER_PRESENTATION,
            kind if scale == 1.0 else f"{kind}-compact",
        )

        def render() -> QPixmap | None:
            pm = self.__load_svg(path, kind, scale)
            if pm is None:
                log.warning("%s %s could not be rendered; using the explicit placeholder", kind, path.name)
                self.placeholders_used = True
            return pm

        return _cache.get_or_render(key, render, blank)

    def card(self, suit: str, rank: int = 0, *, drawn_width: float | None = None) -> QPixmap:
        """Get card pixmap for specified suit and rank, rendered on demand.

        Every access goes through the shared bounded cache, so repeated
        seeks and sibling decks share the same physical render (#1185).

        Args:
            suit: Suit character (s, h, d, c)
            rank: Card rank (2-14)
            drawn_width: Logical width the caller scales the pixmap to, when it is not this
                deck's own: a card that ends up small leaves its decoration out (#1192)

        Returns:
            QPixmap of the requested card at physical resolution

        Raises:
            KeyError: unknown suit or rank (unchanged behavior)
        """
        _require_gui_thread()
        self.__sync_dpr()
        if suit not in SUITS:
            raise KeyError(suit)
        if rank not in VALID_RANKS:
            raise KeyError(rank)
        if self.deck_type == PLACEHOLDER_DECK_TYPE:
            return self.__unknown()
        path = self.__cardspath / f"{suit}_{_RANK_TOKEN[rank]}.svg"
        # Only "small or not" matters: every small width shares one render.
        small = drawn_width is not None and self.__drawn_width(drawn_width) < COMPACT_BELOW <= self.__drawn_width()
        return self.__cached(path, "face", self.__unknown, scale=0.0 if small else 1.0)

    def back(self) -> QPixmap:
        """Get card back pixmap, rendered on demand at physical resolution.

        Returns:
            QPixmap of the card back, or the explicit face-down placeholder
            when no back is usable (#1183)
        """
        _require_gui_thread()
        self.__sync_dpr()
        if self.card_back is None:
            return self.__facedown()
        path = self.__backs_path / f"{self.card_back}.svg"
        return self.__cached(path, "back", self.__facedown)

    def rank(self, token: str) -> int:
        """Convert rank token to numeric value.

        Args:
            token: Rank string (2-9, T, J, Q, K, A)

        Returns:
            Numeric rank value (2-14)
        """
        key = token.upper()
        return self.__rank_vals[key]

    def get_all_card_images(self) -> dict[str | int, dict[int, QPixmap] | QPixmap]:
        """Get all card images as a dictionary.

        Returns:
            Dictionary with suit keys containing rank dictionaries of QPixmaps,
            plus key 0 for card back
        """
        # returns a 4x13-element dictionary of every card image +
        # index-0 = card back each element is a QPixmap
        card_images: dict[str | int, dict[int, QPixmap] | QPixmap] = {}

        for suit in ("s", "h", "d", "c"):
            suit_images: dict[int, QPixmap] = {}
            for rank in (14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2):
                suit_images[rank] = self.card(suit, rank)
            card_images[suit] = suit_images

        # This is a nice trick. We put the card back image behind key 0,
        # which allows the old code to work. A dict[0] looks like first
        # index of an array.
        card_images[0] = self.back()
        return card_images
