"""A player who is never asked to act has no VPIP and no aggression opportunity (#968).

The parent of the July 2025 refactor (9581048) set both to ``False`` for a big
blind who walks and for a player sitting out; 53dc251 dropped that, and every
such player read as one who had declined to play.
"""

from __future__ import annotations

from typing import Any

from fpdb_3_legacy.DerivedStats import DerivedStats, _buildStatsInitializer


class _Hand:
    handid = "1"
    actionStreets = ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"]
    gametype = {"category": "holdem", "base": "hold"}
    bombPot = 0

    def __init__(self, preflop: list[tuple]) -> None:
        self.actions = {
            "BLINDSANTES": [("sb", "small blind", 1), ("bb", "big blind", 2)],
            "PREFLOP": preflop,
        }


def _chances(preflop: list[tuple], sitting_out: tuple[str, ...] = ()) -> dict[str, tuple[Any, ...]]:
    derived = DerivedStats()
    derived.handsplayers = {name: _buildStatsInitializer() for name in ("utg", "sb", "bb")}
    for name in sitting_out:
        derived.handsplayers[name]["sitout"] = True
    derived.hands = {}
    derived.vpip(_Hand(preflop))
    return {
        name: (row["street0VPIChance"], row["street0VPI"], row["street0AggrChance"])
        for name, row in derived.handsplayers.items()
    }


def test_a_big_blind_who_walks_was_never_asked_to_act() -> None:
    seen = _chances([("utg", "folds"), ("sb", "folds")])

    assert seen["bb"] == (False, False, False)
    # Everyone who did act had the decision.
    assert seen["utg"] == (True, False, True)
    assert seen["sb"] == (True, False, True)  # folding a blind is a decision too (#1440)


def test_a_player_sitting_out_was_never_asked_to_act() -> None:
    seen = _chances([("sb", "folds"), ("bb", "checks")], sitting_out=("utg",))

    assert seen["utg"] == (False, False, False)
    assert seen["bb"] == (True, False, True)


def test_a_fold_the_room_makes_for_a_player_sitting_out_is_no_decision() -> None:
    # A tournament folds the blinds of an absent player: recorded, but nobody was asked.
    seen = _chances([("utg", "raises", 6, 6, 4, False), ("sb", "folds"), ("bb", "folds")], sitting_out=("bb",))

    assert seen["bb"] == (False, False, False)
    assert seen["sb"] == (True, False, True)


def test_a_player_back_from_sitting_out_who_calls_had_the_opportunity() -> None:
    seen = _chances([("utg", "calls", 2, 2, False), ("sb", "folds"), ("bb", "checks")], sitting_out=("utg",))

    assert seen["utg"] == (True, True, True)


def test_a_big_blind_with_the_option_keeps_the_opportunity() -> None:
    seen = _chances([("utg", "calls", 2, 2, False), ("sb", "calls", 1, 2, False), ("bb", "checks")])

    assert seen["bb"] == (True, False, True)


def test_a_walk_imported_from_a_hand_history(importer, fresh_db) -> None:
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files"
        / "cash"
        / "Stars"
        / "Flop"
        / "LHE-10max-USD-1.00-2.00-200508.hero.takes.a.walk.txt"
    )
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT p.name, hp.street0VPIChance, hp.street0AggrChance FROM HandsPlayers hp "
        "JOIN Players p ON p.id = hp.playerId WHERE hp.position = 'B'"
    )

    assert [tuple(row) for row in cursor.fetchall()] == [("Hero", 0, 0)]
