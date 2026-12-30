"""Independent flop decision attribution controls for #1447."""

import re
from dataclasses import replace

from fpdb_3_legacy.cbet_responses import direct_cbet_situations
from fpdb_3_legacy.player_situations import enumerate_situations
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_cbet import _multiway_hand


def _two_turn_history():
    prefix = _multiway_hand("raise").split("Small: raises")[0]
    return prefix + """Small: calls $0.40
Big: raises $0.80 to $1.20
Btn: calls $0.80
Small: folds
*** TURN *** [2s 7d 9c] [Jh]
Big: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Big: checks
Btn: checks
Btn collected $3.70 from pot
*** SUMMARY ***
Total pot $3.70 | Rake $0
Board [2s 7d 9c Jh Qs]
Seat 1: Co folded before Flop
Seat 2: Btn collected ($3.70)
Seat 3: Small folded on the Flop
Seat 4: Big showed [4c 8h] and lost
"""


def _raw_flop_decisions(history):
    """Read the ordered source lines without using the production classifier."""
    flop = history.split("*** FLOP ***", 1)[1]
    flop = re.split(r"\*\*\* (?:TURN|RIVER|SUMMARY|SHOW DOWN) \*\*\*", flop, maxsplit=1)[0]
    first = last = None
    facing = {}
    direct = set()
    for line in flop.splitlines():
        match = re.match(r"^([^:]+): (checks|folds|calls|bets|raises)\b", line)
        if not match:
            continue
        player, action = match.groups()
        index = len(facing)
        facing[index] = (player, last[0] if last else None)
        if first is not None and last == first:
            direct.add(index)
        if action in ("bets", "raises"):
            last = (player, index)
            if first is None:
                first = last
    return facing, direct


def _flop_situations(history):
    hand, stats = _parsed_stats(history)
    return [
        s for s in enumerate_situations(hand, stats.getHandsPlayers(), stats.getHandsActions())
        if s.street == 1
    ]


def _selected_indices(situations):
    indices = {s.action_no: index for index, s in enumerate(situations)}
    return {indices[s.action_no] for s in direct_cbet_situations(situations, 1, "Btn")}


def test_flop_facing_and_direct_opportunities_match_source():
    history = _two_turn_history()
    facing, direct = _raw_flop_decisions(history)
    situations = _flop_situations(history)
    assert {i: (s.player, s.facing_player) for i, s in enumerate(situations)} == facing
    assert _selected_indices(situations) == direct
    assert direct == {3, 4}


def test_moved_opportunity_and_swapped_actor_fail_at_both_decisions():
    history = _two_turn_history()
    _, expected = _raw_flop_decisions(history)
    situations = _flop_situations(history)
    # Small first calls the bet and later folds to Big\x27s raise.
    first, second = [i for i, s in enumerate(situations) if s.player == "Small" and s.facing_player]
    original, later = situations[first], situations[second]
    mutated = list(situations)
    for index, source in ((first, later), (second, original)):
        mutated[index] = replace(
            situations[index], facing_player=source.facing_player,
            facing_action=source.facing_action, facing_wager=source.facing_wager,
        )
    observed = _selected_indices(mutated)
    assert len(observed) == len(expected)
    assert expected - observed == {first}
    assert observed - expected == {second}
    assert mutated[first].facing_player == "Big"
    assert mutated[second].facing_player == "Btn"


def test_wrong_facing_actor_with_unchanged_price_is_detected():
    history = _two_turn_history()
    expected, _ = _raw_flop_decisions(history)
    situations = _flop_situations(history)
    index = next(i for i, s in enumerate(situations) if s.player == "Small" and s.facing_player == "Btn")
    source = situations[index]
    mutated = list(situations)
    mutated[index] = replace(
        source, facing_player="Big", facing_wager=replace(source.facing_wager, player="Big")
    )
    assert mutated[index].facing_amount == source.facing_amount
    mismatches = {
        i for i, s in enumerate(mutated) if (s.player, s.facing_player) != expected[i]
    }
    assert mismatches == {index}
