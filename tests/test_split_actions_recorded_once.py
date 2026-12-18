"""A split hand bills each postflop action once (#1164).

A split hand deals two boards and bets them together. A shared street's betting
lines are printed once, after the second board's line, so a reader that sends
the plain street to the numbered block and then reads the numbered block under
its own name stores every postflop action twice: the per-street bets, the street
totals derived from them and the pot all count the postflop money twice. #1162
fixed PokerStars; GGPoker, KingsClub and Unibet carried the same redirect with
no guard.

KingsClub is the one room of the three that ships a real split history, so it is
read here from its own file and checked against the figures its ``*** SUMMARY
***`` writes. GGPoker and Unibet have no split history, and neither converter
can raise its own ``split`` flag: GGPoker reads a ``SPLIT`` group that neither of
its hand-info regexes defines, Unibet's assignment is commented out. Their tests
raise the flag themselves and drive ``readAction`` over the streets a split
history fills.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.UnibetToFpdb import Unibet

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "hands"
REGRESSION_CASH = ROOT / "regression-test-files" / "cash"

# KingsClub writes "BOARD 1 - FLOP" and "BOARD 2 - FLOP", and the street's
# betting after the second board's line. Limit Omaha, so every street is a bet
# and a raise of the same size and a doubled read is easy to see.
KINGS_CLUB_SPLIT = REGRESSION_CASH / "KingsClub" / "Flop" / "LO-Split-USD-60-120-202108.txt"

# A GGPoker hand already on two boards: its shared streets are labelled FIRST,
# which is where the betting is, and the SECOND blocks carry the other board.
GG_RUN_TWICE = REGRESSION_CASH / "GGPoker" / "Flop" / "PLO-7max-USD-0.02-0.05-202601.run.it.twice.first.streets.txt"

# A plain Unibet cash hand with flop betting: the block the split reader copies.
UNIBET_CASH = FIXTURES / "unibet" / "automatic_plo_cash_2026.txt"

SHARED = ("FLOP", "TURN", "RIVER")
RUN_ONE = ("FLOP1", "TURN1", "RIVER1")
RUN_TWO = ("FLOP2", "TURN2", "RIVER2")


def parse(parser_class, path: Path) -> list[Any]:
    """Every hand of one file, as the importer sees it."""
    return parser_class(config=Config(), in_path=str(path), autostart=True).getProcessedHands()


def street_total(hand, street: str) -> Decimal:
    """The money the whole table put in on one street."""
    return sum((sum(amounts) for amounts in hand.bets[street].values()), Decimal(0))


class SplitGGPoker(GGPoker):  # pylint: disable=abstract-method  # the test drives the streets, never the header
    """GGPoker carrying the split flag, which no GGPoker history raises."""

    def _parse_game_type_and_currency(self, mg: dict) -> dict[str, Any]:
        info = super()._parse_game_type_and_currency(mg)
        info["split"] = True
        return info


class UnreadUnibet(Unibet):  # pylint: disable=abstract-method  # the test drives readAction, never the header
    """Unibet that marks the streets and reads none, so a test can drive them."""

    def readAction(self, hand, street) -> None:  # noqa: N802  # pylint: disable=invalid-name  # the converter's own name
        pass


def test_a_kingsclub_split_hand_stores_each_postflop_action_once() -> None:
    (hand,) = parse(KingsClub, KINGS_CLUB_SPLIT)

    assert hand.gametype["split"] is True
    # BOARD 1's streets carry the cards alone, BOARD 2's carry the betting.
    assert [len(hand.actions[street]) for street in SHARED] == [5, 5, 3]
    for street in RUN_TWO:
        assert not hand.actions[street]


def test_a_kingsclub_split_hand_counts_its_postflop_money_once() -> None:
    (hand,) = parse(KingsClub, KINGS_CLUB_SPLIT)

    # The duplicated read does not inflate a plain street's own bets: it files a
    # second copy of the same block under BOARD 2's street. So the money the
    # hand put in after the flop has to be counted across both runs' streets.
    postflop = sum((street_total(hand, street) for street in (*SHARED, *RUN_ONE, *RUN_TWO)), Decimal(0))

    # Three players, 120 on each of the flop, the turn and the river, once.
    assert postflop == Decimal("1080")
    for street in RUN_TWO:
        assert not hand.bets[street]["Player1"]


def test_a_kingsclub_split_hand_reports_the_pot_its_summary_writes() -> None:
    (hand,) = parse(KingsClub, KINGS_CLUB_SPLIT)

    # "Rake 8", and two players winning (758.50) each.
    assert hand.rake == Decimal("8")
    assert hand.totalpot == Decimal("1525")
    assert hand.collectees == {"Player1": Decimal("758.50"), "Player3": Decimal("758.50")}
    # 5 ante + 120 pre-flop + 120 flop + 120 turn + 120 river, per player.
    assert hand.pot.committed == {
        "Player0": Decimal("60"),
        "Player1": Decimal("480"),
        "Player2": Decimal("0"),
        "Hero": Decimal("480"),
        "Player3": Decimal("480"),
    }


def test_a_kingsclub_split_hand_is_stored_with_one_copy_of_the_betting(
    importer,
    fresh_db,
    legacy_config,
    tmp_path,
) -> None:
    """What the importer writes is what the replay reads: both boards, one bet.

    The rebuild shows the betting on the run whose cards the street dealt, as it
    does for PokerStars' split hands, and the hand keeps the pot its own summary
    writes. A second copy of the same block sat on BOARD 2's streets before.
    """
    copy = tmp_path / KINGS_CLUB_SPLIT.name
    copy.write_bytes(KINGS_CLUB_SPLIT.read_bytes())
    importer.addImportFile(str(copy), "KingsClub")
    assert importer.runImport()[0] == 1

    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT MAX(id) FROM Hands")
    hand = hand_factory(int(cursor.fetchone()[0]), legacy_config, fresh_db)

    assert hand.runItTimes == 2
    assert hand.allStreets[-6:] == [*RUN_ONE, *RUN_TWO]
    assert [street for street, actions in hand.actions.items() if actions] == ["BLINDSANTES", "PREFLOP", *RUN_ONE]
    assert hand.totalpot == Decimal("1525.00")
    assert hand.rake == Decimal("8.00")
    # Street -1 is the blinds and antes, 0 the pre-flop, 1..3 the flop, turn and
    # river of the first run: five, five and three actions, each written once.
    cursor.execute("SELECT street FROM HandsActions WHERE street > 0 ORDER BY actionNo")
    assert [int(row[0]) for row in cursor.fetchall()] == [1] * 5 + [2] * 5 + [3] * 3


def test_a_ggpoker_split_hand_records_what_the_unflagged_hand_records() -> None:
    (plain,) = parse(GGPoker, GG_RUN_TWICE)
    (split,) = parse(SplitGGPoker, GG_RUN_TWICE)

    assert split.gametype["split"] is True
    assert plain.gametype["split"] is False
    # FIRST FLOP holds the betting and markStreets moves it onto the plain
    # street; the numbered blocks hold board cards. Raising the flag must read
    # the same betting once, under the same street, and nothing twice.
    for street in ("PREFLOP", *SHARED, *RUN_ONE, *RUN_TWO):
        assert split.actions.get(street) == plain.actions.get(street)
    assert split.pot.committed == plain.pot.committed
    assert split.totalpot == plain.totalpot
    # Hero and a0000004 each put 2.84 in on the flop, once.
    assert street_total(split, "FLOP") == Decimal("5.68")


def test_a_unibet_split_street_is_read_once() -> None:
    parser = UnreadUnibet(config=Config(), in_path=str(UNIBET_CASH), autostart=True)
    hand = next(hand for hand in parser.getProcessedHands() if hand.streets["FLOP"])

    # A split history prints the shared street's betting once, after the second
    # board's line: the numbered street holds the block, the plain street holds
    # nothing. Hand the block to the reader in that shape, on a hand nothing has
    # read yet, and then read both streets.
    hand.gametype["split"] = True
    hand.streets["FLOP2"] = hand.streets["FLOP"]
    hand.streets["FLOP"] = ""
    for street in ("FLOP", "FLOP2"):
        hand.actions[street] = []
        hand.bets[street] = {player: [] for _, player, *_ in hand.players}
    committed = dict(hand.pot.committed)

    Unibet.readAction(parser, hand, "FLOP")
    Unibet.readAction(parser, hand, "FLOP2")

    assert hand.actions["FLOP"] == [
        ("bob", "checks"),
        ("Hero", "bets", Decimal("0.07"), False),
        ("carol", "folds"),
        ("bob", "calls", Decimal("0.07"), False),
    ]
    assert not hand.actions["FLOP2"]
    # Hero bet 0.07 and bob called it, once each, on the street or its run.
    assert street_total(hand, "FLOP") + street_total(hand, "FLOP2") == Decimal("0.14")
    for player in hand.pot.committed:
        paid = hand.pot.committed[player] - committed[player]
        assert paid == (Decimal("0.07") if player in ("Hero", "bob") else Decimal("0"))
