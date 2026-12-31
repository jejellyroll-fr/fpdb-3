"""Bets in front of their owner, pots in the middle (#949).

Hands of 2 to 10 players, replayed frame by frame at the default and a large
size, in money and in big blinds: every amount drawn sits on the felt and
touches no card, seat, dealer button, board or other amount, and each seat's
money is nearer its owner than any other seat. A hand with a side pot and an
uncalled bet shows the right pots, returned bet and winnings at every frame,
and no frame counts a bet both in front of a player and in the pot.

After thecrawler1's fork (thecrawler1/fpdb-3, branch ``personal``,
``tests/qt/test_replayer_chip_placement.py``).
"""

# pylint: disable=protected-access,redefined-outer-name,too-many-arguments,too-many-positional-arguments,too-many-locals  # pytest fixtures

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QPointF, QRectF, QSizeF
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.replay_skin_renderer import load_skin_renderer
from fpdb_3_legacy.replayer_chip_painter import inside_ellipse, place_along, place_row
from fpdb_3_legacy.replayer_money import table_money
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools.replayer_certification import skins

pytestmark = pytest.mark.qt

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars" / "holdem"
DEFAULT_SIZE = (1800, 1080)
LARGE_SIZE = (2560, 1440)


@pytest.fixture
def config(legacy_config, monkeypatch):
    """The test configuration, with saving recorded instead of written over HUD_config.xml."""
    monkeypatch.setattr(legacy_config, "save", lambda *args, **kwargs: None)
    legacy_config.general.pop("replayer_amounts", None)
    return legacy_config


def _crowded_hand(players: int) -> str:
    """Everyone raises or calls preflop, then bets or calls the flop: every seat has a bet in front."""
    names = [f"Player{seat}" for seat in range(1, players + 1)]
    lines = [
        f"PokerStars Hand #9490000001{players:02d}:  Hold'em No Limit ($50/$100 USD) - 2026/12/04 21:00:00 CET",
        f"Table 'Crowd {players}' 10-max Seat #1 is the button",
        *(f"Seat {seat}: {name} ($10000 in chips)" for seat, name in enumerate(names, start=1)),
    ]
    small, big = (0, 1) if players == 2 else (1, 2)
    lines += [f"{names[small]}: posts small blind $50", f"{names[big]}: posts big blind $100", "*** HOLE CARDS ***"]
    lines.append("Dealt to Player1 [As Ks]")
    preflop = [names[(big + 1 + step) % players] for step in range(players)]
    posted = {names[small]: Decimal(50), names[big]: Decimal(100)}
    for index, name in enumerate(preflop):
        if index == 0:
            lines.append(f"{name}: raises $1134.56 to $1234.56")
        else:
            lines.append(f"{name}: calls ${Decimal('1234.56') - posted.get(name, 0)}")
    lines.append("*** FLOP *** [2c 7d 9h]")
    postflop = [names[1], names[0]] if players == 2 else [names[(small + step) % players] for step in range(players)]
    for index, name in enumerate(postflop):
        lines.append(f"{name}: bets $2500.25" if index == 0 else f"{name}: calls $2500.25")
    total = Decimal("3734.81") * players
    lines += [
        "*** TURN *** [2c 7d 9h] [Jc]",
        "*** RIVER *** [2c 7d 9h Jc] [3s]",
        "*** SHOW DOWN ***",
        *(f"{name}: shows [{cards}] (high card)" for name, cards in zip(names, _hole_cards(players), strict=True)),
        f"Player1 collected ${total} from pot",
        "*** SUMMARY ***",
        f"Total pot ${total} | Rake $0",
        "Board [2c 7d 9h Jc 3s]",
    ]
    return "\n".join(lines) + "\n"


def _hole_cards(players: int) -> list[str]:
    deck = ["As Ks", "Qh Qd", "Jh Td", "8s 8c", "6d 5d", "4h 4c", "Ah Kd", "Qs Js", "Th 9c", "6h 6c"]
    return deck[:players]


def _replayer(qtbot, config, importer, fresh_db, path: Path) -> GuiReplayer:
    importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    replayer = GuiReplayer(config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.show()
    replayer.play_hand(0)
    return replayer


def _fixture(tmp_path: Path, name: str) -> Path:
    copy = tmp_path / name
    copy.write_bytes((FIXTURES / name).read_bytes())
    return copy


def _seat_body(seat) -> QPointF:
    return seat.cards_rect.united(seat.panel_rect).center()


def _check_frame(replayer: GuiReplayer, where: str) -> int:
    """Every amount of the frame on the felt, clear of everything else, and by its owner."""
    replayer.canvas.grab()
    chips = replayer.chips
    seats = chips.layout.seats
    lift = chips.layout.card_height * 0.2
    taken = [seat.cards_rect.adjusted(0, -lift, 0, lift) for seat in seats.values()]
    taken += [seat.panel_rect for seat in seats.values()]
    if chips.dealer_rect is not None:
        taken.append(chips.dealer_rect)
    if not chips.board.isNull():
        taken.append(chips.board)
    for index, pill in enumerate(chips.pills):
        assert inside_ellipse(pill.rect, chips.felt), f"{where}: {pill.text} leaves the felt"
        assert all(not pill.rect.intersects(rect) for rect in taken), f"{where}: {pill.text} covers the table"
        for other in chips.pills[index + 1 :]:
            assert not pill.rect.intersects(other.rect), f"{where}: {pill.text} covers {other.text}"
        if pill.owner:
            mine = (pill.rect.center() - _seat_body(seats[pill.owner])).manhattanLength()
            nearest = min((pill.rect.center() - _seat_body(seat)).manhattanLength() for seat in seats.values())
            assert mine == nearest, f"{where}: {pill.text} sits nearer another seat than {pill.owner}"
    return sum(1 for pill in chips.pills if pill.owner)


@pytest.mark.parametrize("players", range(2, 11))
def test_every_amount_stays_clear_for_every_seat_count(qtbot, config, importer, fresh_db, tmp_path, players) -> None:
    path = tmp_path / f"crowd_{players}.txt"
    path.write_text(_crowded_hand(players), encoding="utf-8")
    replayer = _replayer(qtbot, config, importer, fresh_db, path)
    assert len(replayer.states[0].players) == players

    most = 0
    for size in (DEFAULT_SIZE, LARGE_SIZE):
        replayer.resize(*size)
        qtbot.wait(20)
        for big_blinds in (False, True):
            replayer.bb_amounts_box.setChecked(big_blinds)
            for frame in range(replayer.stateSlider.maximum() + 1):
                replayer.stateSlider.setValue(frame)
                where = f"{players} players, {size}, {'BB' if big_blinds else 'money'}, frame {frame}"
                most = max(most, _check_frame(replayer, where))
    assert most == players, "the crowded frame did not show every seat's bet"


@pytest.mark.parametrize("players", [2, 6, 9])
def test_half_screen_canvas_with_themes_and_artwork(qtbot, config, importer, fresh_db, tmp_path, players):
    """Render populated tables at constrained heights in both palettes and table looks."""
    path = tmp_path / f"compact_{players}.txt"
    path.write_text(_crowded_hand(players), encoding="utf-8")
    look = skins.synthetic(tmp_path)
    with application_state():
        theme = ThemeManager()
        replayer = _replayer(qtbot, config, importer, fresh_db, path)
        try:
            for palette in ("dark_teal.xml", "light_blue.xml"):
                theme.set_qt_material_theme(palette, QApplication.instance())
                for folder in (None, look.folder):
                    replayer._replay_skin_renderer = load_skin_renderer(folder) if folder else None
                    replayer._replay_skin_loaded = True
                    for width, height in ((960, 1040), (900, 620), (768, 540), (683, 500), (640, 480)):
                        replayer.resize(width, height)
                        QApplication.processEvents()
                        assert (replayer.width(), replayer.height()) == (width, height)
                        assert replayer.canvas.width() >= 560
                        assert replayer.canvas.height() >= 300
                        replayer.stateSlider.setValue(min(4, replayer.stateSlider.maximum()))
                        assert not replayer.canvas.grab().isNull()
                        assert len(replayer.states[0].players) == players
        finally:
            replayer.close()


def _frames(replayer: GuiReplayer) -> list[tuple[list[str], list[str]]]:
    """Each frame's pots and seat amounts, as drawn."""
    frames = []
    for frame in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(frame)
        replayer.canvas.grab()
        pills = replayer.chips.pills
        frames.append(
            (
                [pill.text for pill in pills if not pill.owner],
                [f"{pill.owner} {pill.text}" for pill in pills if pill.owner],
            )
        )
    return frames


def test_a_side_pot_hand_shows_each_pot_the_returned_bet_and_the_winnings(
    qtbot, config, importer, fresh_db, tmp_path
) -> None:
    """Alice all-in for 80, Carol for 100, Bob bets 40 on the flop: 20 of it comes back."""
    replayer = _replayer(qtbot, config, importer, fresh_db, _fixture(tmp_path, "side_pot_returned.txt"))
    replayer.resize(*DEFAULT_SIZE)

    frames = _frames(replayer)

    preflop_done = frames[6]
    assert preflop_done == ([], ["Alice $80.00", "Bob $80.00", "Carol $80.00"])
    flop_called = frames[9]
    assert flop_called == (["Pot: $240.00"], ["Bob $40.00", "Carol $20.00"])
    turn = frames[10]
    assert turn == (["Main: $240.00", "Side 1: $40.00"], ["Bob Returned $20.00"])
    river = frames[11]
    assert river == (["Main: $240.00", "Side 1: $40.00"], [])
    assert frames[-1] == ([], ["Carol Won $280.00"])


def test_the_returned_bet_goes_back_to_the_stack_once(qtbot, config, importer, fresh_db, tmp_path) -> None:
    """The history lists it as uncalled too; it was already handed back when the turn came."""
    replayer = _replayer(qtbot, config, importer, fresh_db, _fixture(tmp_path, "side_pot_returned.txt"))

    final = replayer.states[-1]

    assert final.players["Bob"].stack == Decimal(100)


@pytest.mark.parametrize(
    "hand", ["side_pot_returned.txt", "multi_pot.txt", "cash_nl_6max.txt", "tournament_ko.txt", "run_it_twice.txt"]
)
def test_no_bet_is_counted_twice(qtbot, config, importer, fresh_db, tmp_path, hand) -> None:
    """Pots and bets in front add up to what left the stacks, until the winners take it."""
    replayer = _replayer(qtbot, config, importer, fresh_db, _fixture(tmp_path, hand))
    for state in replayer.states[:-1]:
        money = table_money(state)
        on_felt = sum((pot.amount for pot in money.pots), Decimal(0))
        on_felt += sum((item.amount for item in money.seats if item.kind == "bet"), Decimal(0))
        committed = sum((p.startStack - p.stack for p in state.players.values()), Decimal(0))
        assert on_felt == committed


def test_the_dealer_button_is_placed_before_the_bets(qtbot, config, importer, fresh_db, tmp_path) -> None:
    """A bet moves off the button rather than the button off the bet."""
    replayer = _replayer(qtbot, config, importer, fresh_db, _fixture(tmp_path, "cash_nl_6max.txt"))
    replayer.resize(*DEFAULT_SIZE)
    QApplication.processEvents()  # the rows under the canvas take their height before it is measured
    replayer.stateSlider.setValue(0)
    replayer.canvas.grab()
    empty = QRectF(replayer.chips.dealer_rect)

    for frame in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(frame)
        replayer.canvas.grab()
        assert replayer.chips.dealer_rect == empty


# --------------------------------------------------------------------------- #
# Placement alone                                                              #
# --------------------------------------------------------------------------- #
FELT = QRectF(0, 0, 1000, 600)
PILL = QSizeF(90, 26)


def test_a_bet_sits_as_near_its_seat_as_the_felt_allows() -> None:
    seat = QPointF(500, 640)  # below the felt
    place = place_along(PILL, seat, FELT.center(), FELT, [])

    assert place is not None and inside_ellipse(place, FELT)
    assert place.bottom() > 540  # at the near edge of the felt, not in the middle
    assert abs(place.center().x() - 500) < 1


def test_a_bet_slides_past_what_is_in_its_way() -> None:
    seat = QPointF(500, 640)
    cards = QRectF(440, 500, 120, 90)

    place = place_along(PILL, seat, FELT.center(), FELT, [cards], clearance=4)

    assert place is not None and not place.intersects(cards.adjusted(-4, -4, 4, 4))
    assert place.bottom() <= cards.top()


def test_a_blocked_line_moves_the_bet_beside_it() -> None:
    seat = QPointF(500, 640)
    wall = QRectF(470, 0, 60, 600)  # the whole line to the middle

    place = place_along(PILL, seat, FELT.center(), FELT, [wall])

    assert place is not None and not place.intersects(wall)
    assert abs(place.center().x() - 500) <= 2 * PILL.width() + 1


def test_nowhere_clear_means_none() -> None:
    assert place_along(PILL, QPointF(500, 640), FELT.center(), FELT, [FELT]) is None


def test_pots_share_a_row_below_the_board() -> None:
    board = QRectF(380, 230, 240, 80)
    sizes = [QSizeF(110, 26), QSizeF(110, 26), QSizeF(110, 26)]

    rects = place_row(sizes, QPointF(500, 340), FELT, [board])

    assert rects is not None and len(rects) == 3
    assert len({rect.top() for rect in rects}) == 1
    assert all(not rect.intersects(board) for rect in rects)
    assert all(left.right() < right.left() for left, right in zip(rects, rects[1:], strict=False))


def test_pots_too_wide_for_one_row_take_two() -> None:
    narrow = QRectF(0, 0, 400, 600)
    sizes = [QSizeF(110, 26)] * 4

    rects = place_row(sizes, narrow.center(), narrow, [])

    assert rects is not None and len({rect.top() for rect in rects}) == 2
