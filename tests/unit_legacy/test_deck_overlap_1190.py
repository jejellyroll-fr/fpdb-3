"""On-demand Qt checks for overlapping faces and hidden cards (#1190)."""

import os
import platform
import subprocess  # nosec B404 - records the local checkout revision
from functools import lru_cache
from math import ceil, floor
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect, QRectF, qVersion
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

from fpdb_3_legacy import Card, Deck
from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions

pytestmark = [
    pytest.mark.qt,
    pytest.mark.skipif(os.environ.get("FPDB_RUN_DECK_OVERLAP_QA") != "1", reason="on-demand visual QA"),
]
GFX = Path(__file__).resolve().parents[2] / "gfx"
FACES = ("As", "Kh", "Qd", "Jc", "Ts", "Th")


@lru_cache(maxsize=1)
def revision():
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=GFX.parent, capture_output=True,  # nosec B603
                            text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else "unavailable"


@pytest.fixture(autouse=True)
def rendering_environment(qapp, record_property):
    """Include environment details when a local run produces JUnit XML."""
    record_property("os", platform.platform())
    record_property("qt", qVersion())
    record_property("qpa", QGuiApplication.platformName())
    record_property("font", qapp.font().toString())
    record_property("revision", revision())
    record_property("theme", "synthetic green background")


def image(dpr):
    canvas = QImage(round(400 * dpr), round(150 * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    canvas.setDevicePixelRatio(dpr)
    canvas.fill(QColor("#14452f"))
    return canvas


def assets(deck_name, width, height, dpr):
    deck = Deck.Deck(SimpleNamespace(graphics_path=str(GFX)), deck_type=deck_name,
                     width=width, height=height, dpr=dpr)
    cards = [deck.back()] * 53
    for token in FACES:
        cards[Card.encodeCard(token)] = deck.card(token[1], "23456789TJQKA".index(token[0]) + 2)
    return cards


def render(cards, tokens, width, height, dpr):
    spacing = width * 0.52
    scene = ReplayScenePainter(SceneOptions(card_images=cards, render_card_width=width,
                                            render_card_height=height, render_card_spacing=spacing))
    canvas = image(dpr)
    painter = QPainter(canvas)
    try:
        scene._draw_cards(painter, tokens, QRectF(0, 20, 400, height))
    finally:
        painter.end()
    return canvas


@pytest.mark.parametrize("deck_name", ["simple_4color", "orbit_4c", "prism_4c", "pop_4c"])
@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize(("width", "height"), [(30, 42), (41, 52), (70, 90)])
@pytest.mark.parametrize("dpr", [1.0, 1.5, 2.0, 3.0])
def test_plo6_exposed_strip_matches_single_face(deck_name, width, height, dpr):
    cards = assets(deck_name, width, height, dpr)
    combined = render(cards, FACES, width, height, dpr)
    spacing = width * 0.52
    start = 200 - (width + spacing * 5) / 2
    # Earlier cards may show through transparent artwork. Include them in
    # the reference, then compare the strip before the next card is drawn.
    prefix = image(dpr)
    for index, face in enumerate(FACES):
        x = start + spacing * index
        painter = QPainter(prefix)
        try:
            pixmap = cards[Card.encodeCard(face)]
            box = QRectF(x, 20, width, height)
            painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), box).toRect(), pixmap)
        finally:
            painter.end()
        exposed_width = width if index == len(FACES) - 1 else spacing
        left, right = ceil((x + 2) * dpr), floor((x + exposed_width - 2) * dpr)
        top, bottom = ceil(22 * dpr), floor((20 + height - 2) * dpr)
        assert right > left
        strip = QRect(left, top, right - left, bottom - top)
        assert combined.copy(strip) == prefix.copy(strip), (deck_name, face, dpr)


@pytest.mark.usefixtures("qapp")
def test_hidden_cards_and_wrong_face_control():
    cards = assets("orbit_4c", 41, 52, 1.0)
    hidden = render(cards, ["As", "0x"], 41, 52, 1.0)
    changed = list(cards)
    changed[Card.encodeCard("As")] = cards[Card.encodeCard("Kh")]
    assert render(changed, ["As", "0x"], 41, 52, 1.0) != hidden
    # Unknown cards always use the back, regardless of the face replacement.
    assert render(changed, ["0x", "0x"], 41, 52, 1.0) == render(cards, ["0x", "0x"], 41, 52, 1.0)
    assert render(cards, ["0x", "0x"], 41, 52, 1.0) != image(1.0)
    deck = Deck.Deck(SimpleNamespace(graphics_path=str(GFX)), deck_type="orbit_4c", width=41, height=52, dpr=1.0)
    back = deck.back()
    expected = image(1.0)
    painter = QPainter(expected)
    try:
        rect = Deck.aspect_fit_rect(back.width(), back.height(), QRectF(179.5, 20, 41, 52)).toRect()
        painter.drawPixmap(rect, back)
    finally:
        painter.end()
    assert render(cards, ["0x"], 41, 52, 1.0) == expected


@pytest.mark.usefixtures("qapp")
def test_two_boards_keep_their_own_faces_and_backs():
    cards = assets("pop_4c", 41, 52, 1.0)
    scene = ReplayScenePainter(SceneOptions(card_images=cards, render_card_width=41,
                                            render_card_height=52, render_card_spacing=41 * 0.52))
    canvas = image(1.0)
    painter = QPainter(canvas)
    try:
        scene._draw_cards(painter, ["As", "Kh", "0x"], QRectF(0, 10, 400, 52), overlap=False)
        scene._draw_cards(painter, ["Qd", "Jc", "0x"], QRectF(0, 85, 400, 52), overlap=False)
    finally:
        painter.end()
    assert canvas.copy(QRect(0, 10, 400, 52)) != canvas.copy(QRect(0, 85, 400, 52))
    # Both unknown cards use the back, including when a face is replaced.
    changed = list(cards)
    changed[Card.encodeCard("As")] = cards[Card.encodeCard("Ts")]
    other = image(1.0)
    painter = QPainter(other)
    try:
        ReplayScenePainter(SceneOptions(card_images=changed, render_card_width=41,
                                       render_card_height=52))._draw_cards(
            painter, ["As", "Kh", "0x"], QRectF(0, 10, 400, 52), overlap=False
        )
    finally:
        painter.end()
    # Compare the interior of the last card, away from rounded edges.
    assert canvas.copy(QRect(227, 12, 35, 48)) == other.copy(QRect(227, 12, 35, 48))
