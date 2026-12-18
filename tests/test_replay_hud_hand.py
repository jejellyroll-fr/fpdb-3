"""What the statistics read off the replayed hand itself: how it began, never how it ended (#986)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy import Stats
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.replay_hud_windows import _ReplayedHand
from fpdb_3_legacy.stats_tournament import calculate_end_stack

HANDS = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "holdem"


@pytest.fixture
def stored(legacy_config, fresh_db, importer, tmp_path):
    """A hand imported from a file and read back, as the replayer reads it."""

    def load(name: str) -> Any:
        copy = tmp_path / name
        copy.write_bytes((HANDS / name).read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT id FROM Hands ORDER BY id")
        return hand_factory(cursor.fetchone()[0], legacy_config, fresh_db)

    return load


def players(hand: Any) -> dict[int, dict[str, Any]]:
    return {index: {"screen_name": seat[1]} for index, seat in enumerate(hand.players)}


def value(hand: Any, stat: str, player: int) -> Any:
    number = Stats.do_stat(players(hand), player=player, stat=stat, hand_instance=hand)
    return number[0] if number else None


@pytest.mark.parametrize(
    "name", ["cash_nl_6max.txt", "side_pot_returned.txt", "tournament_ko.txt", "tournament_pko.txt"]
)
def test_every_stack_is_the_one_the_player_sat_down_with(stored, name: str) -> None:
    hand = stored(name)
    started = {index: float(seat[2]) for index, seat in enumerate(hand.players)}
    ended = {index: calculate_end_stack(players(hand), index, hand) for index in started}
    assert ended != pytest.approx(started), "a hand that moves no chips proves nothing"

    seen = _ReplayedHand(hand)

    assert {index: calculate_end_stack(players(hand), index, seen) for index in started} == pytest.approx(started)
    for index, stack in started.items():
        assert value(seen, "stack_amount", index) == pytest.approx(stack)


def test_the_m_ratio_is_the_one_before_the_first_card(stored) -> None:
    hand = stored("tournament_ko.txt")
    seen = _ReplayedHand(hand)
    orbit = sum(float(amount) for amounts in hand.bets["BLINDSANTES"].values() for amount in amounts)
    orbit += float(hand.gametype["sb"]) + float(hand.gametype["bb"])

    for index, seat in enumerate(hand.players):
        assert value(seen, "m_ratio", index) == pytest.approx(float(seat[2]) / orbit, abs=0.01)


def test_a_bounty_won_in_the_hand_is_not_known_yet(stored) -> None:
    hand = stored("tournament_pko.txt")
    winner = next(index for index, seat in enumerate(hand.players) if hand.endBounty.get(seat[1]))
    before = value(_ReplayedHand(hand), "bounty", winner)
    assert before is not None

    hand.endBounty = {name: raised * 2 for name, raised in hand.endBounty.items()}

    assert value(_ReplayedHand(hand), "bounty", winner) == before, "the bounty after the hand is what is shown"


def test_the_hand_itself_is_left_as_it_was(stored) -> None:
    hand = stored("cash_nl_6max.txt")
    bets, collected, returned = hand.bets, dict(hand.collectees), dict(hand.pot.returned)

    seen = _ReplayedHand(hand)

    assert seen.players is hand.players and seen.gametype is hand.gametype
    assert hand.bets is bets and len(bets) > 1
    assert (hand.collectees, hand.pot.returned) == (collected, returned)
