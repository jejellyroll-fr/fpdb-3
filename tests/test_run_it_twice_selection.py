"""A hand stored on several boards is selected with its runs once each (#1162).

``Hand.select`` rebuilds the street list from the ``Boards`` rows so that the
replay shows the runs, and then reads ``HandsActions.street`` against it. That
column is an index into the list the hand was *imported* with, where the plain
FLOP/TURN/RIVER come before the numbered runs; the rebuild drops them, so every
number after PREFLOP moved up a street and FLOP2 onwards fell out of range. The
hand could not be opened at all: ``IndexError`` at ``Hand.py:1047``.

Two hands are covered, because the rooms store them differently:

* PokerStars Split Hold'em deals two boards at once and bets them together --
  the betting lines sit after the second board's line, and reading both the
  plain street and the second run's street counted every postflop action twice.
* Full Tilt runs it twice after the flop and deals that flop once, so the flop
  betting belongs to the run whose board carries those cards (FLOP1).

The pot, rake and winnings of each are the ones the hand text writes.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory

HANDS = Path(__file__).resolve().parent / "fixtures" / "hands" / "pokerstars"
REPO = Path(__file__).resolve().parents[1]

SPLIT_HOLDEM = HANDS / "holdem" / "Sample.txt"
# Two boards and a shared flop: Full Tilt agreed to run it twice after the flop.
SHARED_FLOP = REPO / "regression-test-files/cash/FTP/Flop/PLO-6max-USD-25-50.201012.Run.it.Twice.Archive.Shallow.txt"


def _import(importer, fresh_db, tmp_path, site: str, source: Path) -> int:
    """Import one hand history file and return the id of the hand it stored."""
    copy = tmp_path / source.name
    copy.write_bytes(source.read_bytes())
    importer.addImportFile(str(copy), site)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT MAX(id) FROM Hands")
    return int(cursor.fetchone()[0])


def _stored_actions(fresh_db) -> list[tuple[int, int]]:
    """Each stored action as (street number, amount), in the order played."""
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT street, amount FROM HandsActions ORDER BY actionNo")
    return [(int(street), int(amount or 0)) for street, amount in cursor.fetchall()]


def test_a_split_board_hand_selects_with_the_streets_its_runs_are_on(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    """The read that used to raise: two boards, both runs on hand and replayable."""
    hand_id = _import(importer, fresh_db, tmp_path, "PokerStars", SPLIT_HOLDEM)

    hand = hand_factory(hand_id, legacy_config, fresh_db)

    assert hand.runItTimes == 2
    assert hand.allStreets[-6:] == ["FLOP1", "TURN1", "RIVER1", "FLOP2", "TURN2", "RIVER2"]
    # The plain streets are gone from the hand, so nothing replays an empty flop
    # before the runs, but their cards are still the hand's own board.
    assert "FLOP" not in hand.allStreets
    assert hand.board["FLOP1"] == ["Ks", "4c", "8c"]
    assert hand.board["FLOP2"] == ["4s", "Qd", "5h"]
    assert hand.board["RIVER2"] == ["Ts"]


def test_split_holdem_betting_is_counted_once_and_lands_on_the_first_run(
    importer,
    fresh_db,
    legacy_config,
    tmp_path,
) -> None:
    """Two boards are bet together, so each street's betting is recorded once.

    The hand is read off its text: $69.82 total pot, $2.75 rake, and the two
    winners take $33.54 and $33.53. A street read twice per board doubled the
    postflop money and reported $124.64 with a $57.57 rake.
    """
    hand_id = _import(importer, fresh_db, tmp_path, "PokerStars", SPLIT_HOLDEM)

    hand = hand_factory(hand_id, legacy_config, fresh_db)

    assert hand.totalpot == Decimal("69.82")
    assert hand.rake == Decimal("2.75")
    assert hand.collectees == {"Player1": Decimal("33.54"), "Player2": Decimal("33.53")}
    # One bet and one call per street, and they belong to the run whose cards
    # the street dealt: FLOP1/TURN1/RIVER1 rather than the trimmed FLOP/...
    bet_streets = [street for street, actions in hand.actions.items() if actions]
    assert bet_streets == ["BLINDSANTES", "PREFLOP", "FLOP1", "TURN1", "RIVER1"]
    assert [action[1] for action in hand.actions["FLOP1"]] == ["bets", "calls"]


def test_the_stored_actions_carry_each_bet_once(importer, fresh_db, tmp_path) -> None:
    """What the importer writes is what the replay reads: fourteen actions.

    The fixture has two blinds, six preflop actions, a bet and a call on three
    postflop streets. The streets are numbered in the recorded order, so flop
    betting is 1 and turn betting 2 -- a second copy sat on 7 and 8 before.
    """
    _import(importer, fresh_db, tmp_path, "PokerStars", SPLIT_HOLDEM)

    actions = _stored_actions(fresh_db)

    assert [street for street, _ in actions] == [-1, -1, 0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3, 3]
    assert [amount for street, amount in actions if street == 1] == [741, 741]


def test_a_run_it_hand_with_a_shared_flop_bets_on_the_run_that_dealt_it(
    importer,
    fresh_db,
    legacy_config,
    tmp_path,
) -> None:
    """The flop is dealt once, so its betting is shown with the run's flop cards.

    The hand is a $25/$50 PLO pot run twice from the turn: the flop bet, the
    raise and the call are the whole postflop betting, and the pot the hand text
    writes is $3,718 in two halves of $1,859 with $3 of rake.
    """
    hand_id = _import(importer, fresh_db, tmp_path, "FullTilt", SHARED_FLOP)

    hand = hand_factory(hand_id, legacy_config, fresh_db)

    assert hand.runItTimes == 2
    assert "FLOP" not in hand.allStreets
    assert [action[1] for action in hand.actions["FLOP1"]] == ["bets", "raises", "calls"]
    assert [street for street, actions in hand.actions.items() if actions] == ["BLINDSANTES", "PREFLOP", "FLOP1"]
    assert hand.totalpot == Decimal("3721.00")
    assert hand.rake == Decimal("3.00")
