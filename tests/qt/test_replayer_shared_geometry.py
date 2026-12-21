"""What every look of the replayer's table shares: whole hands, whole stacks, amounts by their owner (#1110).

The certification of #1116 found three faults on the built-in table and on a plain
skin alike. A stud hand grows from three cards to seven, and only three had a place:
the next seat covered the hero's first cards, cards left the canvas and amounts were
drawn over them. A long name pushed the stack out of both ends of its panel. With two
boards on the felt, an amount went beside somebody else's seat.

The frames are invented and painted without a window, a database or card pictures:
only the rectangles and the texts given to the painter are read.
"""

# pylint: disable=protected-access  # the painter's own steps are what is tested

from __future__ import annotations

from decimal import Decimal
from math import hypot
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontMetrics, QImage, QPainter

from fpdb_3_legacy import GuiReplayer as replayer_module
from fpdb_3_legacy.GuiReplayer import ReplayFrame, ReplayLayout, ReplayPlayer, build_replay_layout
from fpdb_3_legacy.replay_felt import ELLIPSE, STADIUM
from fpdb_3_legacy.replay_scene import SEAT_LINE_MIN_POINT_SIZE, ReplayScenePainter, SceneOptions
from fpdb_3_legacy.replayer_money import BET, POT, WON, Pot, SeatMoney, TableMoney

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]

NAMES = ["alice", "bob", "carol", "dave", "erin", "frank", "grace", "heidi"]
CANVAS = (1280, 800)
#: The built-in table, then a skin's felt of each shape.
TABLES = [(ELLIPSE, False), (ELLIPSE, True), (STADIUM, True)]
TWO_BOARDS = {
    "FLOP1": ["Tc", "9h", "2h"],
    "TURN1": ["8d"],
    "RIVER1": ["3c"],
    "FLOP2": ["Ks", "Kd", "4c"],
    "TURN2": ["7s"],
    "RIVER2": ["5d"],
}


def _player(name: str, seat: int, **more) -> ReplayPlayer:
    values = {"stack": Decimal(100), "chips": Decimal(0), "action": None, "justacted": False, "holecards": []}
    return ReplayPlayer(name=name, seat=seat, **(values | more))


def _layout(seats: int, category: str, shape: str, skin: bool) -> ReplayLayout:
    return build_replay_layout(
        *CANVAS,
        NAMES[:seats],
        "alice",
        category,
        timeline=False,
        reserved_bottom=0,
        felt_shape=shape,
        skin_felt=skin,
    )


def _paint(
    layout: ReplayLayout, frame: ReplayFrame, money: TableMoney, *, final: bool, button: int = 0
) -> ReplayScenePainter:
    """Paint the frame on an image of its own, and return the painter with its placed amounts."""
    width, height = CANVAS
    dealer = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
    dealer.fill(Qt.GlobalColor.white)
    scene = ReplayScenePainter(
        SceneOptions(
            canvas_width=width,
            canvas_height=height,
            canvas_rect=QRectF(0, 0, width, height),
            render_card_width=layout.card_width,
            render_card_height=layout.card_height,
            render_card_spacing=layout.card_spacing,
            felt_rect=layout.felt_rect,
            gametype={"category": frame.category, "base": frame.base},
            is_final_frame=final,
            heroes="alice",
            currency_code="USD",
            button_seat=button,
            dealer_image=dealer,
        )
    )
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    scene.paint(painter, layout, frame, money)
    painter.end()
    return scene


def test_canvas_layout_is_reused_until_its_geometry_inputs_change(monkeypatch) -> None:
    build = Mock(wraps=build_replay_layout)
    monkeypatch.setattr(replayer_module, "build_replay_layout", build)
    width = 1280
    replayer = SimpleNamespace(
        _replay_skin=lambda: None,
        _canvas_width=lambda: width,
        _canvas_height=lambda: 800,
        _reserved_bottom=lambda: 0,
        replay_model=SimpleNamespace(hand=SimpleNamespace(gametype={"category": "holdem"})),
        Heroes="alice",
    )
    frame = ReplayFrame(
        players=[_player("alice", 1), _player("bob", 2)],
        street="PREFLOP",
        board={},
        render_board=set(),
        pot=Decimal(0),
    )

    first = replayer_module.GuiReplayer._canvas_layout(replayer, frame)
    second = replayer_module.GuiReplayer._canvas_layout(replayer, frame)

    assert second is first
    assert build.call_count == 1, "an unchanged repaint repeated the expensive seat search"

    width += 1
    third = replayer_module.GuiReplayer._canvas_layout(replayer, frame)
    assert third is not first
    assert build.call_count == 2, "a resize reused geometry from the old canvas size"


# -- seven cards -----------------------------------------------------------------------------------------------


def _seven_cards(layout: ReplayLayout, name: str) -> QRectF:
    """Where the seven cards of a stud player are drawn at the end of the hand."""
    rect = layout.seats[name].cards_rect
    width = layout.card_width + 6 * layout.card_spacing
    return QRectF(rect.center().x() - width / 2, rect.y(), width, layout.card_height)


@pytest.mark.parametrize("category", ["studhi", "studhilo", "razz"])
@pytest.mark.parametrize(("shape", "skin"), TABLES)
@pytest.mark.parametrize("kind", [BET, WON])
def test_no_amount_covers_a_hand_of_seven_cards(kind: str, shape: str, skin: bool, category: str) -> None:
    layout = _layout(8, category, shape, skin)
    players = [_player(name, seat) for seat, name in enumerate(NAMES, 1)]
    frame = ReplayFrame(
        players=players,
        board={},
        render_board=set(),
        pot=Decimal(0),
        street="SEVENTH",
        category=category,
        base="stud",
    )
    money = TableMoney(seats=tuple(SeatMoney(name, kind, Decimal("12.40")) for name in NAMES))

    pills = _paint(layout, frame, money, final=kind == WON).chips.pills

    expected_owners = NAMES
    if shape == ELLIPSE and skin:
        # The skin's inner ellipse leaves no owner-preserving slot for these
        # two amounts without covering a seven-card hand, so the painter omits
        # them rather than placing them over another player's cards.
        expected_owners = [name for name in NAMES if name not in {"carol", "grace"}]
    assert [pill.owner for pill in pills] == expected_owners
    for pill in pills:
        for name in NAMES:
            assert not pill.rect.intersects(_seven_cards(layout, name)), f"{pill.text} of {pill.owner} covers {name}"


# -- long names ------------------------------------------------------------------------------------------------


def _drawn_seat_line(name: str, stack: str) -> tuple[str, QRectF, QFont]:
    """The text of the first line of a seat as it is drawn, the room it has and the font it is drawn in."""
    layout = _layout(8, "holdem", ELLIPSE, False)
    player = _player("alice", 1, stack=Decimal(stack))
    player.name = name
    scene = ReplayScenePainter(SceneOptions(canvas_width=CANVAS[0], canvas_height=CANVAS[1]))
    painter = Mock()
    scene._draw_player(painter, player, layout.seats["alice"], layout, "PREFLOP", False)
    rect, _flags, text = painter.drawText.call_args_list[0].args
    return text, rect, painter.setFont.call_args_list[0].args[0]


def _seat_line(name: str, stack: str) -> tuple[str, QRectF, QFontMetrics]:
    """The same line, with the metrics of its font."""
    text, rect, font = _drawn_seat_line(name, stack)
    return text, rect, QFontMetrics(font)


LONG_NAME = "TheLongestNicknameAtTheWholeTable42"


def test_a_long_name_is_shortened_and_the_stack_stays_whole() -> None:
    text, rect, metrics = _seat_line(LONG_NAME, "2338000")

    assert text.endswith("  2,338,000.00")
    shortened = text.split("…  ")[0]
    assert shortened and LONG_NAME.startswith(shortened)
    assert len(shortened) < len(LONG_NAME)
    assert metrics.horizontalAdvance(text) <= rect.width()


def test_a_name_that_fits_in_a_smaller_font_is_whole() -> None:
    """The font gives way before the name does, and the line is drawn in that font (#1380)."""
    full = "TheLongestNickname42  2,338,000.00"
    _text, rect, base = _seat_line("alice", "1")
    assert base.horizontalAdvance(full) > rect.width(), "the case needs a line too long at the panel's own size"

    text, rect, metrics = _seat_line("TheLongestNickname42", "2338000")

    assert text == full
    assert metrics.horizontalAdvance(text) <= rect.width()


def test_a_name_that_fits_is_whole() -> None:
    assert _seat_line("alice", "100")[0] == "alice  100.00"


def test_a_stack_that_fills_the_panel_is_written_without_the_name() -> None:
    """A cut name is a loss; a cut stack is a wrong number."""
    _text, _rect, font = _drawn_seat_line("alice", "1")
    # The font gives way first, so the stack has to fill the panel at the smallest size too.
    smallest = QFont(font)
    smallest.setPointSize(SEAT_LINE_MIN_POINT_SIZE)
    metrics = QFontMetrics(smallest)
    stack = "2,338,000.00"
    width = metrics.horizontalAdvance(f"…  {stack}") - 1
    assert metrics.horizontalAdvance(stack) <= width
    player = _player("alice", 1, stack=Decimal("2338000"))
    player.name = "TheLongestNickname42"
    scene = ReplayScenePainter(SceneOptions(canvas_width=CANVAS[0], canvas_height=CANVAS[1]))

    assert scene.seat_line(player, width, QFont(font)) == stack


# -- amounts by their owner ------------------------------------------------------------------------------------


def _gap(point: QPointF, rect: QRectF) -> float:
    across = max(rect.left() - point.x(), 0.0, point.x() - rect.right())
    down = max(rect.top() - point.y(), 0.0, point.y() - rect.bottom())
    return hypot(across, down)


@pytest.mark.parametrize("button", [1, 2, 3, 6])
@pytest.mark.parametrize(("shape", "skin"), TABLES)
@pytest.mark.parametrize("kind", [BET, WON])
def test_two_boards_leave_every_amount_by_its_owner(kind: str, shape: str, skin: bool, button: int) -> None:
    """Two rows of cards fill the felt in front of the hero and leave little at the sides."""
    names = NAMES[:6]
    layout = _layout(6, "omahahi", shape, skin)
    players = [_player(name, seat, holecards=["0"] * 4) for seat, name in enumerate(names, 1)]
    frame = ReplayFrame(
        players=players,
        board=TWO_BOARDS,
        render_board=set(TWO_BOARDS),
        pot=Decimal(0),
        street="RIVER2",
        category="omahahi",
        base="hold",
        board_mode="double",
    )
    pots = () if kind == WON else (Pot(POT, Decimal(30)),)
    money = TableMoney(pots, tuple(SeatMoney(name, kind, Decimal("130.00")) for name in names))

    chips = _paint(layout, frame, money, final=kind == WON, button=button).chips

    seats = {name: seat.panel_rect.united(seat.cards_rect) for name, seat in layout.seats.items()}
    canvas = QRectF(0, 0, *CANVAS)
    for number, pill in enumerate(chips.pills):
        assert canvas.contains(pill.rect)
        assert not any(pill.rect.intersects(other.rect) for other in chips.pills[number + 1 :])
        assert not pill.rect.intersects(chips.board)
        assert not pill.rect.intersects(chips.dealer_rect)
        assert not any(pill.rect.intersects(seat.panel_rect) for seat in layout.seats.values())
        assert not any(pill.rect.intersects(seat.cards_rect) for seat in layout.seats.values())
        if pill.owner:
            gaps = {name: _gap(pill.rect.center(), rect) for name, rect in seats.items()}
            assert min(gaps, key=gaps.get) == pill.owner, f"{pill.text} of {pill.owner}: {gaps}"
