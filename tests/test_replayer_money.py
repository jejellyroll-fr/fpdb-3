"""Where the money sits on the replayer's felt (#949), Qt-free.

The settled pots, split into main and side pots, and the money in front of each
seat: bets, returned bets and winnings. After thecrawler1's fork
(thecrawler1/fpdb-3, branch ``personal``, ``replay_settled_pots``).
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from fpdb_3_legacy.replayer_money import (
    BET,
    MAIN,
    POT,
    RETURNED,
    SIDE,
    WON,
    Pot,
    SeatMoney,
    Stake,
    settled_pots,
    split_pots,
    table_money,
)


def _player(name, start, stack, chips=0, **flags):
    """A replay player: ``folded`` and ``action`` default to a live player who has not acted."""
    return SimpleNamespace(
        name=name,
        startStack=Decimal(start),
        stack=Decimal(stack),
        chips=Decimal(chips),
        folded=flags.get("folded", False),
        action=flags.get("action"),
    )


def _state(*players, pot=None, ended=False, returned_now=None):
    settled = sum((p.startStack - p.stack - p.chips for p in players), Decimal(0))
    return SimpleNamespace(
        players={p.name: p for p in players},
        pot=settled if pot is None else Decimal(pot),
        ended=ended,
        returned_now=returned_now or {},
    )


def test_without_an_all_in_there_is_one_pot() -> None:
    stakes = [Stake("a", Decimal(10)), Stake("b", Decimal(10)), Stake("c", Decimal(4), folded=True)]

    assert split_pots(stakes) == [Pot(POT, Decimal(24))]


def test_an_all_in_player_caps_the_main_pot() -> None:
    stakes = [
        Stake("alice", Decimal(80), all_in=True),
        Stake("bob", Decimal(100)),
        Stake("carol", Decimal(100), all_in=True),
    ]

    assert split_pots(stakes) == [Pot(MAIN, Decimal(240)), Pot(SIDE, Decimal(40), 1)]


def test_three_all_ins_make_two_side_pots() -> None:
    stakes = [
        Stake("a", Decimal(25), all_in=True),
        Stake("b", Decimal(50), all_in=True),
        Stake("c", Decimal(100), all_in=True),
        Stake("d", Decimal(100)),
    ]

    assert split_pots(stakes) == [Pot(MAIN, Decimal(100)), Pot(SIDE, Decimal(75), 1), Pot(SIDE, Decimal(100), 2)]


def test_a_folded_player_leaves_dead_money_and_wins_nothing() -> None:
    stakes = [
        Stake("short", Decimal(30), all_in=True),
        Stake("folder", Decimal(60), folded=True),
        Stake("caller", Decimal(60)),
    ]

    pots = split_pots(stakes)

    assert pots == [Pot(MAIN, Decimal(90)), Pot(SIDE, Decimal(60), 1)]
    assert sum(pot.amount for pot in pots) == Decimal(150)


def test_layers_the_same_players_can_win_are_one_pot() -> None:
    """The all-in folder caps nothing: a fold gives up the cap."""
    stakes = [
        Stake("a", Decimal(20), all_in=True, folded=True),
        Stake("b", Decimal(50)),
        Stake("c", Decimal(50)),
    ]

    assert split_pots(stakes) == [Pot(POT, Decimal(120))]


def test_nobody_in_means_no_pot() -> None:
    assert not split_pots([Stake("a", Decimal(0))])


def test_the_current_street_stays_in_front_of_the_players() -> None:
    """240 settled preflop; the flop bet and the all-in call are not in the pot yet."""
    state = _state(
        _player("alice", 80, 0),
        _player("bob", 200, 80, 40, action="bets"),
        _player("carol", 100, 0, 20, action="calls"),
    )

    money = table_money(state)

    assert money.pots == (Pot(POT, Decimal(240)),)
    assert money.seats == (SeatMoney("bob", BET, Decimal(40)), SeatMoney("carol", BET, Decimal(20)))


def test_a_returned_bet_sits_in_front_of_its_owner_and_the_side_pot_appears() -> None:
    state = _state(
        _player("alice", 80, 0),
        _player("bob", 200, 100),
        _player("carol", 100, 0),
        returned_now={"bob": Decimal(20)},
    )

    money = table_money(state)

    assert money.pots == (Pot(MAIN, Decimal(240)), Pot(SIDE, Decimal(40), 1))
    assert money.in_front_of("bob") == (SeatMoney("bob", RETURNED, Decimal(20)),)


def test_at_the_end_the_pot_is_in_front_of_the_winners() -> None:
    state = _state(
        _player("alice", 80, 0),
        _player("bob", 200, 100),
        _player("carol", 100, 0, 280, action="collected"),
        pot=0,
        ended=True,
    )

    money = table_money(state)

    assert money.pots == ()
    assert money.seats == (SeatMoney("carol", WON, Decimal(280)),)


def test_a_split_that_misses_money_falls_back_to_the_whole_pot() -> None:
    """A pot the stacks do not account for (a returned ante, say) is still shown whole."""
    state = _state(_player("a", 100, 90), _player("b", 100, 90), pot=25)

    assert settled_pots(state) == [Pot(POT, Decimal(25))]


def test_an_empty_pot_draws_nothing() -> None:
    state = _state(_player("a", 100, 99, 1), _player("b", 100, 98, 2))

    assert table_money(state).pots == ()
