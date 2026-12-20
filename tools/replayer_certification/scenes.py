"""Render one step of a hand offscreen, and measure where everything went (#1116).

Two kinds of answers are kept apart. :func:`geometry_problems` is strict: it reads the
rectangles and the cards the scene painter was really given, so no font or antialiasing
can change them. :func:`faint_texts` reads pixels, and depends on the machine's fonts.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import combinations
from math import hypot
from typing import Any
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QFont, QFontMetrics, QImage

from fpdb_3_legacy import replay_render
from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, contrast_ratio
from fpdb_3_legacy.GuiReplayer import HEADER_HEIGHT, MIN_CARD_SCALE, TABLE_MARGIN
from fpdb_3_legacy.replay_context import STEP_ACTION
from fpdb_3_legacy.replay_scene import DOWN_CARD_DROP, ReplayScenePainter
from fpdb_3_legacy.replay_skin_renderer import load_skin_renderer
from fpdb_3_legacy.replayer_money import table_money
from tools.replayer_certification.hands import BUSY, END, LAST_ACTION, Scenario
from tools.replayer_certification.skins import Look

#: Two rectangles share an edge, or a rounded pixel, without covering each other.
OVERLAP_TOLERANCE = 1.0
#: A bet belongs to another seat for the eye when that seat is nearer by a quarter or more.
CLEARLY_NEARER = 0.75
HIDDEN = "0"


class Recorder(ReplayScenePainter):  # pylint: disable=too-many-instance-attributes  # what one table was given
    """The scene painter itself, keeping what it was given and where it drew the cards."""

    last: Recorder

    def __init__(self, options: Any) -> None:
        super().__init__(options)
        self.layout: Any = None
        self.frame: Any = None
        self.money: Any = None
        self.faces: dict[str, list[str]] = {}
        self.card_areas: dict[str, QRectF] = {}
        self.board_areas: list[QRectF] = []
        self._seat = ""
        self._folded = False
        Recorder.last = self

    def paint(self, painter: Any, layout: Any, frame: Any, money: Any) -> None:
        self.layout, self.frame, self.money = layout, frame, money
        super().paint(painter, layout, frame, money)

    def _draw_player(self, painter: Any, player: Any, *args: Any) -> None:
        # A folded hand is a ghost sliding to the middle: it hides nothing, so its place is not kept.
        self._seat = "" if player.action == "folds" else player.name
        self._folded = player.action == "folds"
        super()._draw_player(painter, player, *args)
        self._seat, self._folded = "", False

    def _visible_cards(self, player: Any, *args: Any) -> list[str]:
        faces = super()._visible_cards(player, *args)
        if player.action != "folds":
            self.faces[player.name] = faces
        return faces

    def _draw_cards(  # pylint: disable=arguments-differ  # the other arguments pass through
        self, painter: Any, cards: list[str], rect: QRectF, overlap: bool = True, **kwargs: Any
    ) -> None:
        if cards:
            options = self.options
            spacing = options.render_card_spacing if overlap else options.render_card_width + 4
            card_height = options.render_card_height
            width = options.render_card_width + spacing * (len(cards) - 1)
            y = rect.y()
            highlight = kwargs.get("highlight") or frozenset()
            down_indices = kwargs.get("down_indices", frozenset())
            lift = int(card_height * 0.18) * (-1 if kwargs.get("lift_up", True) else 1)
            offsets = [
                lift
                if card in highlight and card not in {"0", "0x", None} and kwargs.get("lift_highlight", True)
                else (int(card_height * DOWN_CARD_DROP) if index in down_indices else 0)
                for index, card in enumerate(cards)
            ]
            top = y + min(offsets)
            bottom = y + max(offsets) + card_height
            area = QRectF(rect.center().x() - width / 2, top, width, bottom - top)
            if self._seat:
                self.card_areas[self._seat] = area
            elif not self._folded:
                self.board_areas.append(area)
        super()._draw_cards(painter, cards, rect, overlap, **kwargs)

    def _draw_cards_multi_outline(self, painter: Any, cards: list[str], rect: QRectF, card_colors: Any, lift_up: bool = True) -> None:
        """Record winning hole cards in run-it-twice hands as well as ordinary hands."""
        if cards and self._seat:
            spacing = self.options.render_card_spacing
            width = self.options.render_card_width + spacing * (len(cards) - 1)
            lift = int(self.options.render_card_height * 0.18) * (-1 if lift_up else 1)
            offsets = [lift if card_colors.get(card) and card not in {"0", "0x", None} else 0 for card in cards]
            top = rect.y() + min(offsets)
            bottom = rect.y() + max(offsets) + self.options.render_card_height
            self.card_areas[self._seat] = QRectF(
                rect.center().x() - width / 2,
                top,
                width,
                bottom - top,
            )
        super()._draw_cards_multi_outline(painter, cards, rect, card_colors, lift_up)


@dataclass
class View:
    """The canvas a step is rendered on."""

    width: int = 1280
    height: int = 800
    dpr: float = 1.0
    theme: str = "dark_teal.xml"

    @property
    def label(self) -> str:
        theme = "dark" if self.theme.startswith("dark") else "light"
        return f"{self.width}x{self.height}@{self.dpr:g}-{theme}"


@dataclass
class Shot:
    """One rendered step and what was measured on it."""

    image: QImage
    frame_index: int
    frame_count: int
    scene: Recorder
    problems: list[dict[str, Any]] = field(default_factory=list)
    faint: list[dict[str, Any]] = field(default_factory=list)

    @property
    def pixels(self) -> str:
        """The digest of the picture itself, whatever file it is saved to."""
        return hashlib.sha256(rgb(self.image).tobytes()).hexdigest()

    @property
    def geometry(self) -> str:
        """The digest of every rectangle: the same for two skins with the same declared felt."""
        text = "\n".join(f"{name} {_box(rect)}" for name, rect in things(self.scene))
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def step_index(hand: Any, step: str) -> int:
    """The index of a named step: the busiest, the last action, or the end of the hand."""
    model = replay_render.build_replay_model(hand, info="")
    if step == END:
        return len(model.states) - 1
    actions = [index for index, item in enumerate(model.steps) if item.kind == STEP_ACTION]
    if step == LAST_ACTION:
        return max(actions)
    if step != BUSY:
        raise ValueError(f"unknown step {step}")

    def amounts(index: int) -> int:
        state = model.states[index]
        money = table_money(state)
        return sum(len(money.in_front_of(name)) for name in state.players)

    return max(actions, key=lambda index: (amounts(index), index))


def render(hand: Any, scenario: Scenario, step: str, look: Look, view: View) -> Shot:
    """Render a step with a look loaded afresh, and measure it."""
    index = step_index(hand, step)
    options = replay_render.RenderOptions(
        logical_width=view.width,
        logical_height=view.height,
        dpr=view.dpr,
        theme=view.theme,
        hero_name=hand.hero,
        skin=load_skin_renderer(look.folder),
        skin_from_env=False,
        # A draw throws its cards: shown half way, as the animation is at that instant.
        discard_progress=dict.fromkeys((player[1] for player in hand.players), 0.5),
    )
    with patch.object(replay_render, "ReplayScenePainter", Recorder):
        result = replay_render.render_frame_image(hand, index, options)
    shot = Shot(result.image, index, result.frame_count, Recorder.last)
    shot.problems = list(geometry_problems(shot.scene, scenario, step))
    shot.faint = list(faint_texts(shot, view))
    return shot


# -- strict geometry ---------------------------------------------------------------------------------------------


def _box(rect: QRectF) -> list[float]:
    return [round(value, 1) for value in (rect.x(), rect.y(), rect.width(), rect.height())]


def covered(first: QRectF, second: QRectF) -> float:
    """The area two rectangles share, ignoring a shared edge."""
    shared = first.intersected(second)
    if shared.width() <= OVERLAP_TOLERANCE or shared.height() <= OVERLAP_TOLERANCE:
        return 0.0
    return shared.width() * shared.height()


def things(scene: Recorder) -> Iterator[tuple[str, QRectF]]:
    """Everything drawn on the table, each with a name a reader can find on the picture."""
    for index, rect in enumerate(scene.board_areas, 1):
        yield f"board {index}", rect
    for name, seat in scene.layout.seats.items():
        yield f"panel of {name}", seat.panel_rect
        if name in scene.card_areas:
            yield f"cards of {name}", scene.card_areas[name]
    if scene.chips is not None:
        for pill in scene.chips.pills:
            yield f"amount {pill.text} of {pill.owner or 'the table'}", pill.rect
        if scene.chips.dealer_rect is not None:
            yield "dealer button", scene.chips.dealer_rect


def _owner(name: str) -> str:
    return name.split(" of ", 1)[1] if name.startswith(("panel", "cards")) else name


def geometry_problems(scene: Recorder, scenario: Scenario, step: str) -> Iterator[dict[str, Any]]:
    """What is wrong whatever the font: covered, outside, far from its owner, or showing a hidden card."""
    drawn = list(things(scene))
    canvas = QRectF(scene.options.canvas_rect)
    for name, rect in drawn:
        if not canvas.adjusted(-1, -1, 1, 1).contains(rect):
            yield {"check": "outside the canvas", "what": name, "box": _box(rect)}
    for (first, one), (second, other) in combinations(drawn, 2):
        if _owner(first) == _owner(second):
            continue  # a player's cards meet their own panel by design
        area = covered(one, other)
        if area:
            yield {"check": "covered", "what": f"{first} / {second}", "area": round(area)}
    yield from _bets_far_from_their_owner(scene)
    yield from _cards_wrongly_shown(scene, step)
    yield from _missing(scene, scenario, step)
    header = [QRectF(rect.topLeft(), rect.size()) for _text, rect, _font, _color in scene.options.header_lines]
    for name, rect in drawn:
        if any(covered(line, rect) for line in header):
            yield {"check": "header covered", "what": name}


def _missing(scene: Recorder, scenario: Scenario, step: str) -> Iterator[dict[str, Any]]:
    """The side pots and the boards the hand has and the table does not show."""
    pots = len([pill for pill in scene.chips.pills if not pill.owner]) if scene.chips else 0
    if step == LAST_ACTION and scenario.pots_at_end > 1 and pots < scenario.pots_at_end:
        yield {"check": "side pots missing", "what": f"{pots} of {scenario.pots_at_end}"}
    if step == END and len(scene.board_areas) < scenario.boards:
        yield {"check": "board missing", "what": f"{len(scene.board_areas)} of {scenario.boards}"}


def _gap(point: Any, rect: QRectF) -> float:
    """How far a point is from a rectangle; 0 inside it."""
    across = max(rect.left() - point.x(), 0.0, point.x() - rect.right())
    down = max(rect.top() - point.y(), 0.0, point.y() - rect.bottom())
    return hypot(across, down)


def _bets_far_from_their_owner(scene: Recorder) -> Iterator[dict[str, Any]]:
    """A bet must be nearer its owner's seat than any other, or the eye gives it to someone else."""
    seats = {
        name: seat.panel_rect.united(scene.card_areas.get(name, seat.cards_rect))
        for name, seat in scene.layout.seats.items()
    }
    for pill in scene.chips.pills if scene.chips else ():
        if not pill.owner:
            continue
        gaps = {name: _gap(pill.rect.center(), rect) for name, rect in seats.items()}
        distance, nearest = min((gap, name) for name, gap in gaps.items())
        if distance < CLEARLY_NEARER * gaps[pill.owner]:
            yield {
                "check": "bet nearer another seat",
                "what": f"{pill.text} of {pill.owner}, nearer {nearest}",
                "gaps": [round(gaps[pill.owner]), round(distance)],
            }


def _cards_wrongly_shown(scene: Recorder, step: str) -> Iterator[dict[str, Any]]:
    """Before the end the hero sees every card of theirs and only the up cards of the others."""
    stud = scene.options.gametype.get("base") == "stud"
    for name, faces in scene.faces.items():
        hidden = [card in {HIDDEN, "0x", ""} for card in faces]
        if name == scene.options.heroes:
            if any(hidden) or not faces:
                yield {"check": "hero card hidden", "what": f"{name}: {' '.join(faces)}"}
        elif step != END:
            down = [index for index in range(len(faces)) if not stud or index in {0, 1, 6}]
            if any(not hidden[index] for index in down):
                yield {"check": "hidden card shown", "what": f"{name}: {' '.join(faces)}"}
            if stud and any(hidden[index] for index in range(len(faces)) if index not in down):
                yield {"check": "up card hidden", "what": f"{name}: {' '.join(faces)}"}


# -- what depends on the fonts of the machine --------------------------------------------------------------------


def _texts(scene: Recorder) -> Iterator[tuple[str, str, QRectF, QFont]]:
    """Every text the scene writes: what it is, the text, the room it has and its font."""
    options, layout = scene.options, scene.layout
    for number, (text, rect, font, _color) in enumerate(options.header_lines, 1):
        yield f"header line {number}", text, rect, font
    room = max(300, options.canvas_height - options.reserved_bottom - HEADER_HEIGHT - TABLE_MARGIN)
    scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, room / 520))
    font = QFont("Helvetica", max(8, int(10 * scale)), QFont.Weight.Bold)
    for player in scene.frame.players:
        seat = layout.seats.get(player.name)
        if seat is None:
            continue
        panel = seat.panel_rect
        rect = QRectF(panel.x() + 6, panel.y() + 2, panel.width() - 12, panel.height() * 0.48)
        yield f"name of {player.name}", f"{player.name}  {scene._amount(player.stack)}", rect, font
    for pill in scene.chips.pills if scene.chips else ():
        yield f"amount of {pill.owner or 'the table'}", pill.text, pill.rect, font


def cut_texts(scene: Recorder) -> list[dict[str, Any]]:
    """The texts wider than the room they have, with this machine's fonts."""
    cut = []
    for what, text, rect, font in _texts(scene):
        width = QFontMetrics(font).horizontalAdvance(text)
        if width > rect.width() + OVERLAP_TOLERANCE:
            cut.append({"check": "text cut", "what": what, "text": text, "needs": width, "has": round(rect.width())})
    return cut


def rgb(image: QImage) -> np.ndarray:
    """The pixels of a picture, one row of red, green, blue per line."""
    converted = image.convertToFormat(QImage.Format.Format_RGB888)
    data = np.frombuffer(bytes(converted.constBits()), dtype=np.uint8)
    return data.reshape(converted.height(), converted.bytesPerLine())[:, : converted.width() * 3].reshape(
        converted.height(), converted.width(), 3
    )


def faint_texts(shot: Shot, view: View) -> Iterator[dict[str, Any]]:
    """The texts that stand out less than 3:1 from what is behind them, read on the pixels."""
    yield from cut_texts(shot.scene)
    pixels = rgb(shot.image)
    for what, text, rect, font in _texts(shot.scene):
        width = min(QFontMetrics(font).horizontalAdvance(text), rect.width())
        left = rect.x() if what.startswith("header") else rect.center().x() - width / 2
        box = [left, rect.y(), left + width, rect.bottom()]
        x0, y0, x1, y1 = (round(value * view.dpr) for value in box)
        region = pixels[max(0, y0) : y1, max(0, x0) : x1].reshape(-1, 3)
        if region.size == 0:
            continue
        ground = np.median(region, axis=0).astype(int)
        ink = region[np.abs(region.astype(int) - ground).sum(axis=1).argmax()]
        ratio = contrast_ratio(*(f"#{r:02x}{g:02x}{b:02x}" for r, g, b in (ground, ink)))
        if ratio < GRAPHIC_MIN:
            yield {"check": "faint text", "what": what, "text": text, "contrast": round(float(ratio), 2)}


def difference(first: QImage, second: QImage, tolerance: int = 0) -> int:
    """How many pixels differ by more than ``tolerance`` on one channel at least."""
    one, other = rgb(first), rgb(second)
    if one.shape != other.shape:
        return max(one.shape[0] * one.shape[1], other.shape[0] * other.shape[1])
    return int((np.abs(one.astype(int) - other.astype(int)).max(axis=2) > tolerance).sum())
