"""The chip curves of a tournament: what the replayer's graphs plot (#1013)."""

from types import SimpleNamespace

from fpdb_3_legacy.replay_chip_series import build_chip_series


def _hand(*players: tuple[str, object]) -> SimpleNamespace:
    """A hand whose ``players`` rows are (seat, name, stack), as the parser stores them."""
    return SimpleNamespace(players=[(seat, name, stack) for seat, (name, stack) in enumerate(players, start=1)])


def _hero(_hand: SimpleNamespace) -> str:
    return "alice"


def test_no_hand_gives_no_series() -> None:
    assert build_chip_series({}, _hero) is None


def test_hero_who_never_sat_gives_no_series() -> None:
    assert build_chip_series({1: _hand(("bob", 1000), ("carol", 1000))}, _hero) is None


def test_curves_follow_hero_average_and_largest_stack() -> None:
    hands = {
        10: _hand(("alice", 1000), ("bob", 3000), ("carol", 2000)),
        11: _hand(("alice", "1500.5"), ("bob", 2500)),
    }
    series = build_chip_series(hands, _hero)
    assert series is not None
    assert series.hero == "alice"
    assert series.hand_ids == (10, 11)
    assert series.hero_stacks == (1000.0, 1500.5)
    assert series.avg_stacks == (2000.0, 2000.25)
    assert series.max_stacks == (3000.0, 2500.0)


def test_hands_are_ranked_by_id_and_a_hand_without_the_hero_leaves_its_rank_unused() -> None:
    hands = {
        30: _hand(("alice", 900), ("bob", 1100)),
        10: _hand(("alice", 1000), ("bob", 1000)),
        20: _hand(("bob", 1000), ("carol", 1000)),
    }
    series = build_chip_series(hands, _hero)
    assert series is not None
    assert series.hand_ids == (10, 30)
    assert series.hand_numbers == (1, 3)


def test_unreadable_stacks_are_skipped_not_fatal() -> None:
    hands = {1: SimpleNamespace(players=[(1, "alice", 1000), (2, "bob", "n/a"), (3, "carol")])}
    series = build_chip_series(hands, _hero)
    assert series is not None
    assert series.max_stacks == (1000.0,)


def test_hero_is_asked_hand_by_hand() -> None:
    hands = {1: _hand(("alice", 1000)), 2: _hand(("zed", 500))}
    series = build_chip_series(hands, lambda hand: hand.players[0][1])
    assert series is not None
    assert series.hand_ids == (1, 2)
    assert series.hero == "zed"


def test_lookups_between_hand_ids_and_positions() -> None:
    hands = {
        10: _hand(("alice", 1000), ("bob", 1000)),
        20: _hand(("bob", 1000), ("carol", 1000)),
        30: _hand(("alice", 900), ("bob", 1100)),
    }
    series = build_chip_series(hands, _hero)
    assert series is not None
    assert series.number_for(30) == 3
    assert series.number_for(20) is None
    assert series.hand_id_at(1.2) == 10
    assert series.hand_id_at(2.6) == 30


def test_hands_are_ordered_by_start_time_not_by_id() -> None:
    """Older hands imported later get higher ids: the curve still runs in play order (#1013)."""
    from datetime import datetime

    late = _hand(("alice", 500), ("bob", 500))
    late.startTime = datetime(2026, 1, 2, 12, 0)
    early = _hand(("alice", 1000), ("bob", 1000))
    early.startTime = datetime(2026, 1, 2, 11, 0)
    series = build_chip_series({5: late, 9: early}, _hero)
    assert series is not None
    assert series.hand_ids == (9, 5)
    assert series.hero_stacks == (1000.0, 500.0)
