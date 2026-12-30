"""One invented hand, drawn twice: with and without a skin, or with two versions of it (#1352, #1116).

Two screenshots of the replayer are not comparable: the hand, the step, the window and
the animation phase all have to be the same. This renders both sides in one process
through the offscreen scene (:mod:`fpdb_3_legacy.replay_render`), from the same
synthetic hand, step, deck, size, pixel ratio and theme, so that what differs is the
artwork.

Each side loads its skin afresh, so editing an SVG and rendering again never shows the
previous version. The ``FPDB_REPLAY_SKIN`` variable is ignored here: the two sides are
the ones asked for. Nothing is uploaded, and the hands hold no real player.
"""

from __future__ import annotations

import hashlib
import json
import platform
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import QRect, QRectF, Qt, qVersion
from PySide6.QtGui import QColor, QFont, QFontInfo, QImage, QPainter

from fpdb_3_legacy import __version__
from fpdb_3_legacy.replay_context import STEP_ACTION
from fpdb_3_legacy.replay_render import RenderOptions, build_replay_model, render_frame_image
from fpdb_3_legacy.replay_skin_renderer import LAYER_FILES, SKIN_METADATA_FILE, load_skin_renderer

BUILTIN = "Built-in table"
#: The strip above each rendering that says what it is, and the gap between the two.
LABEL_HEIGHT = 34
GAP = 12


# -- the hands ---------------------------------------------------------------------------------------------------


class SyntheticHand(SimpleNamespace):
    """The part of a parsed hand the replay model reads, with invented players."""

    def __init__(self, **fields: Any) -> None:
        # All synthetic board games deal their private cards preflop.
        fields.setdefault("holeStreets", ["PREFLOP"])
        super().__init__(**fields)

    # The name of the real hand's argument: the replay model passes it.
    def join_holecards(
        self,
        player: str,
        asList: bool = False,  # noqa: N803  # pylint: disable=invalid-name
        street: str | None = None,
    ) -> Any:
        """The player's cards; face-down ones for a player who never showed any."""
        del street  # these games deal once
        cards = list(self.cards.get(player, ["0x"] * self.dealt))
        return cards if asList else " ".join(cards)


def _hand(**fields: Any) -> SyntheticHand:
    streets = ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"]
    base = {
        "allStreets": streets,
        "actionStreets": streets,
        "handid": "1",
        "sitename": "Synthetic",
        "hero": "alice",
        "collectees": {},
        "dealt": 2,
        "pot": SimpleNamespace(returned={}, stp=0, pots=[]),
        "cards": {"alice": ["Ah", "Kh"]},
    }
    base.update(fields)
    return SyntheticHand(**base)


def _gametype(kind: str, category: str, blinds: tuple[str, str], currency: str, limit: str = "nl") -> dict[str, str]:
    return {
        "type": kind,
        "base": "hold",
        "category": category,
        "limitType": limit,
        "sb": blinds[0],
        "bb": blinds[1],
        "currency": currency,
    }


def _money(value: str) -> Decimal:
    return Decimal(value)


def _cash_6max() -> SyntheticHand:
    names = ["alice", "bob", "carol", "dave", "erin", "frank"]
    return _hand(
        gametype=_gametype("ring", "holdem", ("0.50", "1.00"), "USD"),
        maxseats=6,
        buttonpos=4,
        players=[(seat, name, "100.00", None, None) for seat, name in enumerate(names, 1)],
        board={"FLOP": ["2h", "Th", "9c"], "TURN": ["Qd"], "RIVER": []},
        actions={
            "BLINDSANTES": [("erin", "small blind", _money("0.50")), ("frank", "big blind", _money("1.00"))],
            "PREFLOP": [
                ("alice", "raises", _money("2.00")),
                ("bob", "folds"),
                ("carol", "calls", _money("3.00")),
                ("dave", "folds"),
                ("erin", "folds"),
                ("frank", "calls", _money("2.00")),
            ],
            "FLOP": [
                ("frank", "checks"),
                ("alice", "bets", _money("6.50")),
                ("carol", "calls", _money("6.50")),
                ("frank", "folds"),
            ],
            "TURN": [("alice", "bets", _money("18.00"))],
            "RIVER": [],
        },
    )


def _tournament_9max() -> SyntheticHand:
    """A full table, with the long names and long stacks that crowd a seat panel."""
    names = [
        "alice",
        "TheLongestNickname42",
        "bob",
        "carol",
        "dave_the_grinder_88",
        "erin",
        "frank",
        "grace",
        "heidi",
    ]
    antes: list[tuple[Any, ...]] = [(name, "ante", _money("2500")) for name in names]
    return _hand(
        gametype=_gametype("tour", "holdem", ("10000", "20000"), "T$"),
        maxseats=9,
        buttonpos=1,
        players=[
            (seat, name, str(stack), None, None)
            for seat, (name, stack) in enumerate(
                zip(
                    names,
                    (1245000, 2350500, 410000, 98500, 1875250, 640000, 305750, 1120000, 75000),
                    strict=True,
                ),
                1,
            )
        ],
        board={"FLOP": ["As", "7d", "7c"], "TURN": [], "RIVER": []},
        actions={
            "BLINDSANTES": [
                *antes,
                ("TheLongestNickname42", "small blind", _money("10000")),
                ("bob", "big blind", _money("20000")),
            ],
            "PREFLOP": [
                ("carol", "folds"),
                ("dave_the_grinder_88", "raises", _money("25000")),
                ("erin", "folds"),
                ("frank", "calls", _money("45000")),
                ("grace", "folds"),
                ("heidi", "folds"),
                ("alice", "calls", _money("45000")),
                ("TheLongestNickname42", "folds"),
                ("bob", "calls", _money("25000")),
            ],
            "FLOP": [
                ("bob", "checks"),
                ("dave_the_grinder_88", "bets", _money("115000")),
                ("frank", "folds"),
                ("alice", "raises", _money("185000")),
            ],
            "TURN": [],
            "RIVER": [],
        },
    )


def _side_pots_10max() -> SyntheticHand:
    """Ten PLO seats, three players all-in for different amounts: the main pot and two side pots."""
    names = ["alice", "bob", "carol", "dave", "erin", "frank", "grace", "heidi", "ivan", "judy"]
    stacks = ("400", "60", "150", "400", "200", "200", "200", "200", "200", "200")
    return _hand(
        gametype=_gametype("ring", "omahahi", ("1.00", "2.00"), "EUR", "pl"),
        maxseats=10,
        buttonpos=8,
        dealt=4,
        cards={"alice": ["Ah", "Kh", "Qs", "Js"]},
        players=[
            (seat, name, stack, None, None) for seat, (name, stack) in enumerate(zip(names, stacks, strict=True), 1)
        ],
        board={"FLOP": ["Tc", "9h", "2h"], "TURN": ["5d"], "RIVER": []},
        actions={
            "BLINDSANTES": [("ivan", "small blind", _money("1")), ("judy", "big blind", _money("2"))],
            "PREFLOP": [
                ("alice", "raises", _money("5")),
                ("bob", "raises", _money("53")),
                ("carol", "raises", _money("90")),
                ("dave", "calls", _money("150")),
                *[(name, "folds") for name in ("erin", "frank", "grace", "heidi", "ivan", "judy")],
                ("alice", "calls", _money("143")),
            ],
            "FLOP": [("alice", "bets", _money("100")), ("dave", "calls", _money("100"))],
            "TURN": [("alice", "bets", _money("50"))],
            "RIVER": [],
        },
    )


@dataclass(frozen=True)
class Scenario:
    """A synthetic hand, what it is there to show, and the step rendered: the last action."""

    build: Callable[[], SyntheticHand]
    shows: str


SCENARIOS: dict[str, Scenario] = {
    "cash-6max": Scenario(_cash_6max, "six seats, a four-card board, the hero who just bet"),
    "side-pots-10max": Scenario(_side_pots_10max, "ten seats, four-card hands, a main pot and side pots"),
    "tournament-9max": Scenario(
        _tournament_9max, "nine seats, long names and stacks, the tournament header, the hero who just raised"
    ),
}


# -- the renderings ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CaptureSettings:
    """Everything both sides share."""

    scenario: str = "tournament-9max"
    width: int = 1280
    height: int = 800
    dpr: float = 1.0
    theme: str = "dark_teal.xml"
    deck_type: str = "simple"


@dataclass
class Capture:
    """One side: its image, its label and the artwork it was drawn with."""

    label: str
    image: QImage
    #: The first 12 hex digits of each file's SHA-256: which version of the artwork this was.
    layers: dict[str, str] = field(default_factory=dict)


@dataclass
class Comparison:
    """The two sides and what changed between them."""

    before: Capture
    after: Capture
    settings: CaptureSettings
    frame_index: int
    changed_pixels: int
    #: The box of what changed, as (x, y, width, height) in pixels, or None when nothing did.
    changed_area: tuple[int, int, int, int] | None

    @property
    def identical(self) -> bool:
        return self.changed_pixels == 0

    def summary(self) -> str:
        if self.identical:
            return "The two renderings are identical, pixel for pixel."
        total = self.after.image.width() * self.after.image.height()
        x, y, width, height = self.changed_area or (0, 0, 0, 0)
        share = 100 * self.changed_pixels / total
        return f"{share:.1f} % of the pixels differ, within {width} x {height} at {x}, {y}."

    def record(self) -> dict[str, Any]:
        """What is needed to render this again; no path and nothing about the user."""
        return {
            "settings": asdict(self.settings),
            "shows": SCENARIOS[self.settings.scenario].shows,
            "frame_index": self.frame_index,
            "before": {"label": self.before.label, "layers": self.before.layers},
            "after": {"label": self.after.label, "layers": self.after.layers},
            "changed_pixels": self.changed_pixels,
            "changed_area": self.changed_area,
            "fpdb": __version__,
            "qt": qVersion(),
            "system": platform.system(),
            "font": QFontInfo(QFont("Helvetica")).family(),
        }


def _layer_digests(folder: Path) -> dict[str, str]:
    digests = {}
    for filename in (*LAYER_FILES.values(), SKIN_METADATA_FILE):
        path = folder / filename
        if path.is_file():
            digests[filename] = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    return digests


def capture(skin_folder: str | Path | None, settings: CaptureSettings) -> tuple[Capture, int]:
    """Render the scenario's last action with a skin folder, or with the built-in table for ``None``.

    Returns the capture and the step it shows. A folder with no usable layer renders the
    built-in table, as the replayer does, and its label says so.
    """
    hand = SCENARIOS[settings.scenario].build()
    folder = Path(skin_folder) if skin_folder is not None else None
    skin = load_skin_renderer(folder)
    label = BUILTIN
    if folder is not None:
        label = folder.resolve().name if skin is not None else f"{folder.resolve().name} (no usable layer)"
    frame_index = _last_action(hand)
    result = render_frame_image(
        hand,
        frame_index,
        RenderOptions(
            logical_width=settings.width,
            logical_height=settings.height,
            dpr=settings.dpr,
            theme=settings.theme,
            deck_type=settings.deck_type,
            hero_name=hand.hero,
            skin=skin,
            skin_from_env=False,
            header_info=f"Synthetic hand: {settings.scenario}",
        ),
    )
    return Capture(label, result.image, _layer_digests(folder) if folder is not None else {}), frame_index


def _last_action(hand: SyntheticHand) -> int:
    """The step of the hand's last action, before the streets an all-in runs out."""
    steps = build_replay_model(hand, info="").steps
    return max(index for index, step in enumerate(steps) if step.kind == STEP_ACTION)


def _difference(first: QImage, second: QImage) -> tuple[int, tuple[int, int, int, int] | None]:
    """How many pixels differ, and the box they are in."""
    import numpy as np

    if first.size() != second.size():
        return second.width() * second.height(), (0, 0, second.width(), second.height())
    arrays = []
    for image in (first, second):
        converted = image.convertToFormat(QImage.Format.Format_ARGB32)
        data = np.frombuffer(bytes(converted.constBits()), dtype=np.uint32)
        arrays.append(data.reshape(converted.height(), converted.bytesPerLine() // 4)[:, : converted.width()])
    changed = arrays[0] != arrays[1]
    count = int(changed.sum())
    if not count:
        return 0, None
    rows, columns = np.flatnonzero(changed.any(axis=1)), np.flatnonzero(changed.any(axis=0))
    left, top = int(columns[0]), int(rows[0])
    return count, (left, top, int(columns[-1]) - left + 1, int(rows[-1]) - top + 1)


def compare_skins(
    before: str | Path | None, after: str | Path | None, settings: CaptureSettings | None = None
) -> Comparison:
    """Render the same step twice; ``None`` is the built-in table."""
    settings = settings or CaptureSettings()
    first, frame_index = capture(before, settings)
    second, _same = capture(after, settings)
    if first.label == second.label:
        first.label, second.label = f"{first.label} (before)", f"{second.label} (after)"
    changed, area = _difference(first.image, second.image)
    return Comparison(first, second, settings, frame_index, changed, area)


def side_by_side(comparison: Comparison) -> QImage:
    """Both renderings at full size next to each other, each under its label."""
    ratio = comparison.settings.dpr
    captures = (comparison.before, comparison.after)
    label_height, gap = round(LABEL_HEIGHT * ratio), round(GAP * ratio)
    width = sum(item.image.width() for item in captures) + gap
    height = max(item.image.height() for item in captures) + label_height
    sheet = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    sheet.fill(QColor("#101418"))
    painter = QPainter(sheet)
    font = QFont("Helvetica", weight=QFont.Weight.Bold)
    font.setPixelSize(round(16 * ratio))
    painter.setFont(font)
    painter.setPen(QColor("#f5f8fa"))
    x = 0
    for item in captures:
        strip = QRect(x + gap, 0, item.image.width() - 2 * gap, label_height)
        text = painter.fontMetrics().elidedText(item.label, Qt.TextElideMode.ElideRight, strip.width())
        painter.drawText(strip, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.drawImage(QRectF(x, label_height, item.image.width(), item.image.height()), item.image)
        x += item.image.width() + gap
    painter.end()
    return sheet


def record_path_of(image_path: Path) -> Path:
    """Where a comparison's record goes: beside the picture, and never over a skin's own ``skin.json``."""
    record_path = image_path.with_suffix(".json")
    if record_path.name.lower() == SKIN_METADATA_FILE:
        return image_path.with_suffix(".preview.json")
    return record_path


def save_comparison(comparison: Comparison, path: str | Path) -> tuple[Path, Path]:
    """Save the sheet as a PNG and how it was made as a JSON file beside it."""
    image_path = Path(path)
    if image_path.suffix.lower() != ".png":
        image_path = image_path.with_name(image_path.name + ".png")
    image_path.parent.mkdir(parents=True, exist_ok=True)
    if not side_by_side(comparison).save(str(image_path), "PNG"):
        raise OSError(f"could not write {image_path.name}")
    record_path = record_path_of(image_path)
    record_path.write_text(json.dumps(comparison.record(), indent=2) + "\n", encoding="utf-8")
    return image_path, record_path
