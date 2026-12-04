"""Chip stacks drawn beside the replayer's bets and pot, and the dealer button (#948).

Real hands, replayed frame by frame at the replayer's default and minimum sizes:
every group of stacks sits on the felt, beside its own amount, and clear of the
other amounts, the cards, the seats and the other groups. The dealer button is
placed the same way, and stays by its seat.
"""

# pylint: disable=protected-access,redefined-outer-name,too-many-arguments,too-many-positional-arguments  # pytest fixtures

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QPointF, QRectF, QSizeF

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.replayer_chip_painter import inside_ellipse, place_group, place_marker
from fpdb_3_legacy.replayer_chips import composition_text

pytestmark = pytest.mark.qt

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars" / "holdem"
DEFAULT_SIZE = (1800, 1080)
MINIMUM_SIZE = (900, 620)


@pytest.fixture
def config(legacy_config, monkeypatch):
    """The test configuration, with saving recorded instead of written over HUD_config.xml."""
    monkeypatch.setattr(legacy_config, "save", lambda *args, **kwargs: None)
    legacy_config.general.pop("replayer_amounts", None)
    return legacy_config


def _replayer(qtbot, config, importer, fresh_db, tmp_path, name: str) -> GuiReplayer:
    copy = tmp_path / name
    copy.write_bytes((FIXTURES / name).read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    replayer = GuiReplayer(config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.show()
    replayer.play_hand(0)
    return replayer


def _paint(replayer: GuiReplayer) -> None:
    replayer.canvas.grab()  # a real paint of the canvas


def _bet_and_pot_pills(replayer: GuiReplayer) -> list[QRectF]:
    """Every amount drawn this frame: the obstacles' bet pills, plus each group's own pill."""
    return [pill for _place, pill, _stacks in replayer.chips.groups]


@pytest.mark.parametrize("size", [DEFAULT_SIZE, MINIMUM_SIZE], ids=["default", "minimum"])
@pytest.mark.parametrize(
    "hand", ["cash_nl_6max.txt", "multi_pot.txt", "tournament_ko.txt", "cash_nl_3way_allin.txt", "run_it_twice.txt"]
)
def test_stacks_never_overlap_anything_at_any_frame(qtbot, config, importer, fresh_db, tmp_path, hand, size) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, hand)
    replayer.resize(*size)
    qtbot.wait(20)
    drawn = 0
    for frame in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(frame)
        _paint(replayer)
        groups = replayer.chips.groups
        drawn += len(groups)
        pills = _bet_and_pot_pills(replayer)
        for index, (place, pill, stacks) in enumerate(groups):
            assert inside_ellipse(place, replayer.chips.felt), f"frame {frame}: a group leaves the felt"
            assert not place.intersects(pill), f"frame {frame}: a group covers its own amount"
            for other_place, other_pill, _ in groups[index + 1 :]:
                assert not place.intersects(other_place), f"frame {frame}: two groups overlap"
                assert not place.intersects(other_pill) or other_pill == pill
            assert all(not place.intersects(other) for other in pills if other != pill)
            assert sum((stack.value for stack in stacks), Decimal(0)) > 0
    assert drawn, "no chips were drawn in the whole hand"


@pytest.mark.parametrize("size", [DEFAULT_SIZE, MINIMUM_SIZE], ids=["default", "minimum"])
@pytest.mark.parametrize("hand", ["cash_nl_6max.txt", "multi_pot.txt", "tournament_ko.txt", "cash_nl_3way_allin.txt"])
def test_the_dealer_button_stays_clear_and_by_its_seat(qtbot, config, importer, fresh_db, tmp_path, hand, size) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, hand)
    replayer.resize(*size)
    qtbot.wait(20)
    button = replayer.replay_model.hand.buttonpos
    for frame_index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(frame_index)
        _paint(replayer)
        chips = replayer.chips
        dealer = chips.dealer_rect
        assert dealer is not None
        frame = replayer._frame_from_state(replayer.states[frame_index])
        seats = chips.layout.seats
        bets = [seats[p.name].bet_rect for p in frame.players if p.chips and p.action != "collected"]
        taken = [rect for seat in seats.values() for rect in (seat.cards_rect, seat.panel_rect)]
        taken += bets + [place for place, _pill, _stacks in chips.groups]
        assert all(not dealer.intersects(rect) for rect in taken), f"frame {frame_index}: the button covers something"
        own = next(seats[p.name] for p in frame.players if p.seat == button)
        others = [seat for name, seat in seats.items() if seat is not own]
        mine = (dealer.center() - own.panel_rect.center()).manhattanLength()
        assert all(mine < (dealer.center() - seat.panel_rect.center()).manhattanLength() for seat in others)


def test_stacks_stay_clear_of_cards_and_seats(qtbot, config, importer, fresh_db, tmp_path) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    replayer.resize(*MINIMUM_SIZE)
    qtbot.wait(20)
    for frame in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(frame)
        _paint(replayer)
        layout_rects = [
            rect for seat in replayer.chips.layout.seats.values() for rect in (seat.cards_rect, seat.panel_rect)
        ]
        for place, _pill, _stacks in replayer.chips.groups:
            assert all(not place.intersects(rect) for rect in layout_rects)


def test_the_bb_toggle_changes_the_amounts_not_the_chips(qtbot, config, importer, fresh_db, tmp_path) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    replayer.stateSlider.setValue(replayer.stateSlider.maximum() - 1)

    _paint(replayer)
    in_money = [composition_text(stacks) for _place, _pill, stacks in replayer.chips.groups]
    replayer.bb_amounts_box.setChecked(True)
    _paint(replayer)
    in_blinds = [composition_text(stacks) for _place, _pill, stacks in replayer.chips.groups]

    assert in_money and in_money == in_blinds
    assert replayer._amount(Decimal(20)).endswith("BB")


def test_a_stack_tells_what_it_is_made_of(qtbot, config, importer, fresh_db, tmp_path) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, "tournament_ko.txt")
    replayer.stateSlider.setValue(5)
    _paint(replayer)

    rect, text = replayer.chips.hits[0]

    assert replayer.chip_tooltip_at(rect.center().toPoint()) == text
    assert "×" in text
    assert replayer.chip_tooltip_at(QPointF(-50, -50).toPoint()) == ""


def test_tournament_chips_are_whole_chips(qtbot, config, importer, fresh_db, tmp_path) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, "tournament_ko.txt")
    replayer.stateSlider.setValue(5)
    _paint(replayer)

    values = {stack.denomination for _place, _pill, stacks in replayer.chips.groups for stack in stacks}
    assert values and all(value == value.to_integral_value() for value in values)


# --------------------------------------------------------------------------- #
# Placement alone                                                              #
# --------------------------------------------------------------------------- #
FELT = QRectF(0, 0, 1000, 600)
SIZE = QSizeF(60, 30)


def test_a_group_goes_toward_the_middle_of_the_table_first() -> None:
    left_bet = QRectF(200, 285, 80, 26)
    right_bet = QRectF(720, 285, 80, 26)

    assert place_group(SIZE, left_bet, FELT.center(), FELT, []).left() > left_bet.right()
    assert place_group(SIZE, right_bet, FELT.center(), FELT, []).right() < right_bet.left()


def test_a_blocked_side_falls_back_to_another() -> None:
    bet = QRectF(200, 285, 80, 26)
    blocker = QRectF(285, 270, 80, 60)  # on the side toward the middle

    place = place_group(SIZE, bet, FELT.center(), FELT, [blocker], clearance=10)

    assert place is not None and not place.intersects(blocker) and place.right() < bet.left()


def test_no_room_means_no_stacks() -> None:
    bet = QRectF(470, 285, 60, 26)
    walls = [QRectF(0, 0, 1000, 280), QRectF(0, 315, 1000, 300), QRectF(0, 0, 465, 600), QRectF(535, 0, 465, 600)]

    assert place_group(SIZE, bet, FELT.center(), FELT, walls) is None


def test_a_group_never_leaves_the_oval_felt() -> None:
    corner_bet = QRectF(60, 40, 80, 26)  # inside the bounding box, outside the oval's corner

    place = place_group(SIZE, corner_bet, FELT.center(), FELT, [])

    assert place is None or inside_ellipse(place, FELT)


def test_the_button_keeps_its_spot_when_clear() -> None:
    spot = QPointF(300, 300)

    assert place_marker(24, spot, FELT, []).center() == spot


def test_the_button_moves_off_a_bet_but_stays_close() -> None:
    spot = QPointF(300, 300)
    bet = QRectF(280, 290, 80, 26)

    place = place_marker(24, spot, FELT, [bet], clearance=4)

    assert not place.intersects(bet)
    assert (place.center() - spot).manhattanLength() <= 2 * 24 * 1.5


def test_with_no_room_nearby_the_button_goes_beside_its_seat() -> None:
    spot = QPointF(500, 560)
    crowd = [QRectF(400, 480, 200, 120)]  # the felt around the spot is taken
    panel = QRectF(440, 610, 120, 40)  # the seat, below the felt

    place = place_marker(24, spot, FELT, crowd, seat_panel=panel, bounds=QRectF(0, 0, 1000, 700))

    assert not place.intersects(crowd[0]) and not place.intersects(panel)
    assert abs(place.center().y() - panel.center().y()) < 1  # left or right of the panel


def test_with_nowhere_to_go_the_button_keeps_its_spot() -> None:
    spot = QPointF(500, 300)

    assert place_marker(24, spot, FELT, [FELT]).center() == spot
