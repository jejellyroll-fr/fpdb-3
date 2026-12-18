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
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPixmap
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
#: Entries of the cards directory that are not deck sets.
NON_DECK_ENTRIES = frozenset({"backs", "readme"})
DEFAULT_DECK_TYPE = "simple"
DEFAULT_CARD_BACK = "back04"
#: Name of the explicit placeholder used when no complete deck exists.
PLACEHOLDER_DECK_TYPE = "unknown"
#: Fill colors of the explicit placeholders; never a real face or back.
UNKNOWN_FACE_FILL = "#40464d"
FACE_DOWN_FILL = "#1f3a5f"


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


class Deck:
    """Card deck for mucked card display.

    Loads SVG card images and provides access to card pixmaps. The requested
    set is resolved against the shared inventory scan: an incomplete or
    corrupt request falls back to a complete deck, and explicit placeholders
    are used when even the fallback is broken.
    """

    def __init__(
        self,
        config: Any,
        deck_type: str = DEFAULT_DECK_TYPE,
        card_back: str = DEFAULT_CARD_BACK,
        width: int = 30,
        height: int = 42,
    ) -> None:
        """Initialize the deck with card images.

        Args:
            config: Configuration object with graphics path
            deck_type: Type of deck to load (default: "simple"); resolved to a
                complete set, with a diagnostic when it is not one
            card_back: Card back design name (default: "back04"); resolved to
                a usable back, or None for the face-down placeholder
            width: Card width in pixels (default: 30)
            height: Card height in pixels (default: 42)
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
        self.__cards: dict[str, dict[int, QPixmap]] = {suit: {} for suit in SUITS}
        self.__rank_vals: dict[str, int] = dict(RANK_LOOKUP)
        # Placeholders are built lazily, only when a fallback actually needs
        # them, so the normal path pays nothing for them.
        self.__unknown_face: QPixmap | None = None
        self.__face_down: QPixmap | None = None
        #: True when any explicit placeholder (unknown face or face-down back) is in use.
        self.placeholders_used: bool = self.deck_type == PLACEHOLDER_DECK_TYPE or self.card_back is None
        for suit in SUITS:
            self.__load_suit(suit)
        self.__back_pixmap = self.__load_back()

    def __unknown(self) -> QPixmap:
        if self.__unknown_face is None:
            self.__unknown_face = self.__make_unknown_face()
        return self.__unknown_face

    def __facedown(self) -> QPixmap:
        if self.__face_down is None:
            self.__face_down = self.__make_face_down()
        return self.__face_down

    def __make_unknown_face(self) -> QPixmap:
        """The explicit 'unknown' face: no rank, no suit, no font needed.

        A framed card with a ring and a dot -- an abstract question mark --
        so it can never be mistaken for a real card or reveal a hidden one.
        """
        pm = QPixmap(self.__width, self.__height)
        pm.fill(QColor(UNKNOWN_FACE_FILL))
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ink = QColor("#e8e8e8")
        painter.setPen(ink)
        painter.drawRect(1, 1, self.__width - 3, self.__height - 3)
        side = max(self.__width, self.__height)
        ring = QRectF(self.__width / 2 - side / 8, self.__height / 5, side / 4, side / 4)
        painter.drawEllipse(ring)
        painter.setBrush(QBrush(ink))
        dot = QRectF(self.__width / 2 - side / 20, self.__height * 3 / 5, side / 10, side / 10)
        painter.drawEllipse(dot)
        painter.end()
        return pm

    def __make_face_down(self) -> QPixmap:
        """The explicit face-down placeholder for a missing back.

        A framed cross pattern: it reads as a card back and never as a
        face, so a hidden card is never revealed.
        """
        pm = QPixmap(self.__width, self.__height)
        pm.fill(QColor(FACE_DOWN_FILL))
        painter = QPainter(pm)
        painter.setPen(QColor("#9db8d2"))
        painter.drawRect(2, 2, self.__width - 5, self.__height - 5)
        painter.drawLine(2, 2, self.__width - 3, self.__height - 3)
        painter.drawLine(2, self.__height - 3, self.__width - 3, 2)
        painter.end()
        return pm

    def __load_svg(self, path: Path) -> QPixmap | None:
        """Load an SVG file as a QPixmap, or None when it is not renderable.

        The pixmap is cleared to transparent before painting, the face is
        aspect-fitted and centered in the allocated box, and the painter is
        always ended, so rounded corners and transparent margins get
        deterministic pixels (#1184). Returns None for an invalid asset
        (#1200); callers fall back to the explicit placeholders.
        """
        renderer = QSvgRenderer(str(path))
        if not renderer.isValid():
            return None
        pm = QPixmap(self.__width, self.__height)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        try:
            renderer.render(painter, self.__target_rect(renderer))
        finally:
            painter.end()
        return pm

    def __target_rect(self, renderer: QSvgRenderer) -> QRectF:
        """The aspect-fitted, centered rect to paint a face into (#1184)."""
        box = QRectF(0, 0, self.__width, self.__height)
        view_box = renderer.viewBoxF()
        if not view_box.isEmpty():
            return aspect_fit_rect(view_box.width(), view_box.height(), box)
        size = renderer.defaultSize()
        return aspect_fit_rect(size.width(), size.height(), box)

    def __load_face(self, suit_key: str, token: str) -> QPixmap:
        if self.deck_type == PLACEHOLDER_DECK_TYPE:
            return self.__unknown()
        filename = f"{suit_key}_{token}.svg"
        pixmap = self.__load_svg(self.__cardspath / filename)
        if pixmap is None:
            log.warning(
                "Face %s of deck '%s' could not be rendered; using the 'unknown' placeholder",
                filename,
                self.deck_type,
            )
            self.placeholders_used = True
            return self.__unknown()
        return pixmap

    def __load_suit(self, suit_key: str) -> None:
        """Load all cards for a specific suit.

        Args:
            suit_key: Single character suit key (s, h, d, c)
        """
        sd: dict[int, QPixmap] = {}
        for token, rank in FACE_RANKS:
            sd[rank] = self.__load_face(suit_key, token)
        self.__cards[suit_key] = sd

    def __load_back(self) -> QPixmap:
        if self.card_back is None:
            return self.__facedown()
        pixmap = self.__load_svg(self.__backs_path / f"{self.card_back}.svg")
        if pixmap is None:
            log.warning("Card back '%s' could not be rendered; using the face-down placeholder", self.card_back)
            self.placeholders_used = True
            return self.__facedown()
        return pixmap

    def card(self, suit: str, rank: int = 0) -> QPixmap:
        """Get card pixmap for specified suit and rank.

        Args:
            suit: Suit character (s, h, d, c)
            rank: Card rank (2-14)

        Returns:
            QPixmap of the requested card
        """
        return self.__cards[suit][rank]

    def back(self) -> QPixmap:
        """Get card back pixmap.

        Returns:
            QPixmap of the card back
        """
        return self.__back_pixmap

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
