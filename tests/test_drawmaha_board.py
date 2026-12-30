"""Drawmaha's board is parsed, stored and replayed (#1157).

Drawmaha (and its Drawmaha-shaped siblings) deals a flop, a turn and a river on
its draw rounds: the cards printed in those street headers are community cards,
not part of anyone's holding. Before #1157 the converter read those streets as
``DRAWONE``/``DRAWTWO``/``DRAWTHREE`` only, so the board was dropped and
``Hands.boardcard1..5`` stayed empty -- leaving the HUD, the replayer and the
board statistics with nothing to show.

The draw rounds themselves must keep their own streets: the actions and the
discards stay exactly where they were.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from tests.helpers.parser_regression import file_snapshot, snapshot_digest

REGRESSION_CASH = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash"
KINGS_CLUB_DRAW = REGRESSION_CASH / "KingsClub" / "Draw"
SHOWDOWN = KINGS_CLUB_DRAW / "2-7 Drawmaha-FL-USD-60-120-202108.showdown.txt"
FOUR_HANDED = KINGS_CLUB_DRAW / "2-7 Drawmaha-FL-USD-60-120-202108.txt"
TRIPLE_DRAW = KINGS_CLUB_DRAW / "2-7 Triple Draw Lowball-FL-USD-40-80-202101.txt"
BADUGI = KINGS_CLUB_DRAW / "Badugi-Limit-USD-30-60-202010.txt"

# The board each fixture prints, as (flop, turn, river).
DEALT = {
    SHOWDOWN: (["3c", "5c", "7s"], ["Kc"], ["Jd"]),
    FOUR_HANDED: (["6h", "Qd", "2h"], ["3d"], ["Ah"]),
}
DRAWMAHA_FIXTURES = [
    pytest.param(SHOWDOWN, id="showdown"),
    pytest.param(FOUR_HANDED, id="four-handed"),
]

# Original pre-#1157 snapshots, before #9537 restored the native button.
# The board-only projection below restores that one historical field.
PRE_1157_DIGESTS = {
    SHOWDOWN.name: "14226feaaac09f73e5b51e4953cb7f9919840d6c2f257c2c12e7a84523d4eca6",
    FOUR_HANDED.name: "2fa9f4deca5d90181f6cd3261c584d9de263a59674a19e3d6432fb64994c2226",
}
NATIVE_BUTTONS = {SHOWDOWN: 3, FOUR_HANDED: 4}
BOARD_STREETS = ("FLOP", "TURN", "RIVER")


def parse(path: Path, legacy_config: Any) -> list[Any]:
    """Every hand of one KingsClub file, as the importer sees it."""
    return KingsClub(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()


@pytest.mark.parametrize("path", DRAWMAHA_FIXTURES)
def test_a_drawmaha_hand_keeps_the_flop_turn_and_river_in_its_board(path: Path, legacy_config: Any) -> None:
    (hand,) = parse(path, legacy_config)
    flop, turn, river = DEALT[path]

    assert hand.board["FLOP"] == flop
    assert hand.board["TURN"] == turn
    assert hand.board["RIVER"] == river


@pytest.mark.parametrize("path", DRAWMAHA_FIXTURES)
def test_the_draw_rounds_and_discards_stay_on_their_own_streets(path: Path, legacy_config: Any) -> None:
    """The board streets are new; the draw streets keep their actions."""
    (hand,) = parse(path, legacy_config)

    assert hand.gametype["base"] == "draw"
    assert hand.actionStreets == ["BLINDSANTES", "DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE"]
    assert set(BOARD_STREETS).isdisjoint(hand.actionStreets)
    for street in ("DRAWONE", "DRAWTWO", "DRAWTHREE"):
        assert street in hand.streets
    assert hand.communityStreets == list(BOARD_STREETS)


def test_a_discard_lands_on_the_draw_street_it_always_did(legacy_config: Any) -> None:
    (hand,) = parse(SHOWDOWN, legacy_config)

    # Hero discards [8d Ks] on the flop round, and the converter files every
    # Drawmaha exchange under its first draw (a set of the discarded cards, as
    # KingsClub writes them); the board must not disturb that.
    assert hand.discards["DRAWTWO"][hand.hero] == {"8d Ks"}
    assert hand.actions["DRAWTWO"]
    assert not hand.actions.get("FLOP")


@pytest.mark.parametrize("path", DRAWMAHA_FIXTURES)
def test_the_snapshot_of_a_drawmaha_file_moves_on_the_board_only(path: Path, legacy_config: Any) -> None:
    snapshot = file_snapshot(parse(path, legacy_config))
    # The source headers explicitly name seats 3 and 4. Before #9537 the
    # parser missed those headers and recorded None.
    assert [fingerprint["button"] for fingerprint in snapshot] == [NATIVE_BUTTONS[path]]

    for fingerprint in snapshot:
        fingerprint["button"] = None
        assert set(fingerprint["board"]) >= {*BOARD_STREETS, "DRAWONE", "DRAWTWO", "DRAWTHREE"}
        fingerprint["board"] = {
            street: cards for street, cards in fingerprint["board"].items() if street not in BOARD_STREETS
        }

    assert snapshot_digest(snapshot) == PRE_1157_DIGESTS[path.name]


def test_an_import_stores_the_five_board_cards_of_the_drawmaha_hand(importer, fresh_db) -> None:
    importer.addImportFile(str(SHOWDOWN), "KingsClub")
    stored, *_ = importer.runImport()

    assert stored == 1
    connection = sqlite3.connect(fresh_db.database)
    try:
        boardcard = connection.execute(
            "SELECT boardcard1, boardcard2, boardcard3, boardcard4, boardcard5 FROM Hands"
        ).fetchone()
        base = connection.execute("SELECT base FROM Gametypes").fetchone()[0]
    finally:
        connection.close()

    assert base == "draw"
    assert [Card.valueSuitFromCard(card) for card in boardcard] == ["3c", "5c", "7s", "Kc", "Jd"]


@pytest.mark.parametrize("path", [pytest.param(TRIPLE_DRAW, id="27_3draw"), pytest.param(BADUGI, id="badugi")])
def test_the_other_draw_games_still_store_no_board(path: Path, importer, fresh_db) -> None:
    """A draw game without a flop keeps its empty board slots."""
    importer.addImportFile(str(path), "KingsClub")
    stored, *_ = importer.runImport()

    assert stored >= 1
    connection = sqlite3.connect(fresh_db.database)
    try:
        rows = connection.execute(
            "SELECT boardcard1, boardcard2, boardcard3, boardcard4, boardcard5 FROM Hands"
        ).fetchall()
    finally:
        connection.close()

    assert rows
    for row in rows:
        assert [Card.valueSuitFromCard(card or 0) for card in row] == ["", "", "", "", ""]


def _replay_state(hand: Any) -> Any:
    """Walk the replayer's own phase sequence, as the window does."""
    from fpdb_3_legacy.GuiReplayer import TableState

    state = TableState(hand)
    for street in hand.allStreets:
        state.startPhase(street)
    return state


@pytest.mark.parametrize("path", DRAWMAHA_FIXTURES)
def test_the_replayer_renders_the_board_on_the_draw_rounds(path: Path, legacy_config: Any) -> None:
    (hand,) = parse(path, legacy_config)
    flop, turn, river = DEALT[path]

    state = _replay_state(hand)

    assert set(BOARD_STREETS) <= state.renderBoard
    assert [card for street in BOARD_STREETS for card in state.board.get(street, [])] == [*flop, *turn, *river]


def test_the_replayer_renders_no_board_for_a_plain_draw_game(legacy_config: Any) -> None:
    (hand,) = parse(TRIPLE_DRAW, legacy_config)

    state = _replay_state(hand)

    assert set(BOARD_STREETS).isdisjoint(state.renderBoard)
