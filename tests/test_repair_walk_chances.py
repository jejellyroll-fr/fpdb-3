"""The repair of the VPIP and aggression opportunities given to a walk (#968).

Importing the same file again skips the hands as duplicates, so the maintenance
action clears them from what is already stored.
"""

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.database_rebuild import COUNT_WRONG_WALK_CHANCES, REPAIR_WALK_CHANCES
from fpdb_3_legacy.DerivedStats import DerivedStats
from tests.helpers.declared_history import simulate_legacy_provenance
from tests.test_maintenance_lock import _method

FLOP = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash" / "Stars" / "Flop"
WALK = FLOP / "LHE-10max-USD-1.00-2.00-200508.hero.takes.a.walk.txt"
# Hands with a player sitting out, a big blind who acts, and no walk.
WALK_HAND = 2467687491
STRADDLE = FLOP.parents[1] / "GGPoker" / "Flop" / "PLO5-6max-USD-5-10-202104.straddle.txt"
# A walk where the big blind is given the blind back: nothing is won, nothing is lost.
UNCALLED = FLOP.parents[1] / "Bovada" / "Flop" / "NLHE-USD-0.10-0.25-201209.RING - $0.10-$0.25 - .post.both.txt"
# The small blind is forced all-in for a cent: the board runs out, the big blind has nothing to decide.
FORCED_ALL_IN = FLOP.parents[1] / "PartyPoker" / "Flop" / "NLHE-USD-0.02-0.04-20100804.smallBlindIsForcedAllIn.txt"
# Short deck: the button posts a blind and everyone folds to it.
BUTTON_BLIND = FLOP / "6+Holdem-6max-USD-2.00-2.00-201904.walk.txt"
BUTTON_BLIND_HAND = 199247789909
TOUR = FLOP.parents[2] / "tour"
# Walks HandsPlayers does not show: the small blind is all-in from the ante and the blind
# together, or the big blind is stored in the button's position.
ANTE_AND_BLIND_ALL_IN = TOUR / "PokerTracker" / "Flop" / "NLHE-USD-SNG-2-201106.iPoker.txt"
WALK_IN_POSITION_0 = TOUR / "FTP" / "Flop" / "NLHE-6max-Matrix-USD-26-201211.match4.txt"
SITTING_OUT = FLOP / "NLHE-6max-USD-0.05-0.10-200911.txt"

SELECT = (
    "SELECT h.siteHandNo, p.name, hp.street0VPIChance, hp.street0AggrChance "
    "FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId JOIN Players p ON p.id = hp.playerId "
    "ORDER BY h.siteHandNo, p.name"
)


def _chances(db) -> list[tuple]:
    cursor = db.get_cursor()
    cursor.execute(SELECT)
    return [tuple(row) for row in cursor.fetchall()]


def _import(importer, *paths: Path) -> None:
    for path in paths:
        importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()
    simulate_legacy_provenance(importer.database)


def _as_the_affected_versions_stored_it(stats, hand) -> None:
    """``vpip``, then the opportunities of whoever never acted put back to true."""
    original(stats, hand)
    acted = {action[0] for action in hand.actions[hand.actionStreets[1]]}
    all_in_from_posting = {action[0] for action in hand.actions[hand.actionStreets[0]] if action[-1] is True}
    posts = hand.actions[hand.actionStreets[0]]
    big_blinds = [action[0] for action in posts if action[1] in ("big blind", "button blind")][:1]
    for name, row in stats.handsplayers.items():
        never_asked = row.get("sitout") or name in {*big_blinds, *all_in_from_posting}
        if name not in acted and never_asked:
            row["street0VPIChance"] = True
            row["street0AggrChance"] = True


original = DerivedStats.vpip


@pytest.fixture
def affected_db(importer, fresh_db, monkeypatch):
    """A database holding the hands as the affected versions stored them."""
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "vpip", _as_the_affected_versions_stored_it)
        _import(importer, WALK, SITTING_OUT, UNCALLED, BUTTON_BLIND)
    return fresh_db


def test_the_hands_are_stored_with_the_opportunities_before_the_repair(affected_db) -> None:
    hero = [row for row in _chances(affected_db) if row[1] == "Hero" and row[0] == "1"]

    assert affected_db.count_wrong_walk_chances() > 0
    assert hero == [] or hero[0][2:] == (1, 1)


def test_the_repair_gives_what_a_fresh_import_stores(importer, affected_db) -> None:
    assert affected_db.repair_walk_chances() > 0
    repaired = _chances(affected_db)

    affected_db.recreate_tables()
    importer.clearFileList()
    _import(importer, WALK, SITTING_OUT, UNCALLED, BUTTON_BLIND)

    assert repaired == _chances(affected_db)


def test_the_walk_s_big_blind_is_counted_by_hand(affected_db) -> None:
    affected_db.repair_walk_chances()

    # The ten players of the hand: only the big blind never had a decision.
    walk = [row for row in _chances(affected_db) if row[0] == WALK_HAND]
    assert len(walk) == 10
    assert {row[1]: row[2:] for row in walk if row[2:] != (1, 1)} == {"Hero": (0, 0)}


def test_a_button_blind_nobody_played_against_is_repaired(affected_db) -> None:
    # Short deck: the button blind takes the pot and never acted, like a big blind.
    def hero() -> list[tuple]:
        return [row for row in _chances(affected_db) if row[0] == BUTTON_BLIND_HAND and row[1] == "Hero"]

    assert hero() == [(BUTTON_BLIND_HAND, "Hero", 1, 1)]

    affected_db.repair_walk_chances()

    assert hero() == [(BUTTON_BLIND_HAND, "Hero", 0, 0)]


def test_the_count_and_the_repair_read_the_same_rows() -> None:
    # Both are written out in full, so that no value can reach them; this keeps them together.
    predicate = COUNT_WRONG_WALK_CHANCES.split("SELECT COUNT(*)\n", 1)[1]
    assert predicate in REPAIR_WALK_CHANCES


def test_a_big_blind_given_the_blind_back_is_repaired(affected_db) -> None:
    # Hand 2629952285: everyone folds to the big blind, who wins nothing since the
    # uncalled blind comes back. Not winning does not mean having acted.
    affected_db.repair_walk_chances()

    big_blind = [row for row in _chances(affected_db) if row[0] == 2629952285 and row[2:] == (0, 0)]
    assert len(big_blind) == 1


def test_a_big_blind_never_asked_to_act_after_a_forced_all_in_is_repaired(importer, fresh_db, monkeypatch) -> None:
    # Hand 9498788316: the board is dealt, but the only money in is two blinds.
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "vpip", _as_the_affected_versions_stored_it)
        _import(importer, FORCED_ALL_IN)
    assert (9498788316, "Hero", 1, 1) in _chances(fresh_db)

    fresh_db.repair_walk_chances()

    assert (9498788316, "Hero", 0, 0) in _chances(fresh_db)


def test_a_big_blind_who_acted_keeps_the_opportunities(importer, fresh_db, monkeypatch) -> None:
    # Hand 812126: a straddle, no voluntary money, the big blind folds. Hand
    # 35825152132: a second big blind posts out of turn, the big blind checks
    # and the hand goes to the flop. Neither is a walk.
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "vpip", _as_the_affected_versions_stored_it)
        _import(importer, STRADDLE, SITTING_OUT)
    before = [row for row in _chances(fresh_db) if row[0] in {812126, 35825152132}]
    assert {row[1] for row in before} >= {"Hero"}

    fresh_db.repair_walk_chances()

    assert [row for row in _chances(fresh_db) if row[0] in {812126, 35825152132}] == before


def test_a_player_back_from_sitting_out_who_put_money_in_keeps_the_opportunities(affected_db) -> None:
    # Marked as sitting out when the hand started, but the call shows they were asked (#1440).
    cursor = affected_db.get_cursor()
    cursor.execute("SELECT MIN(id) FROM HandsPlayers WHERE street0Calls > 0 AND street0VPI = TRUE AND position <> 'B'")
    player = cursor.fetchone()[0]
    cursor.execute("UPDATE HandsPlayers SET sitout = TRUE WHERE id = ?", (player,))

    affected_db.repair_walk_chances()

    cursor.execute("SELECT street0VPIChance, street0AggrChance FROM HandsPlayers WHERE id = ?", (player,))
    assert tuple(cursor.fetchone()) == (1, 1)


@pytest.mark.parametrize("stored", ["actions", "actions without actionType", "no actions"])
def test_a_returning_sat_out_player_who_checked_keeps_the_opportunities(affected_db, stored) -> None:
    # Imports before 3.10 have no actionType, and saveActions can be off.
    cursor = affected_db.get_cursor()
    cursor.execute(
        "SELECT hp.id FROM HandsPlayers hp WHERE EXISTS "
        "(SELECT 1 FROM HandsActions ha WHERE ha.handId = hp.handId AND ha.playerId = hp.playerId "
        "AND ha.street = 0 AND ha.actionType = 'checks') LIMIT 1"
    )
    row = cursor.fetchone()
    assert row is not None
    (player_id,) = row
    cursor.execute(
        "UPDATE HandsPlayers SET sitout = TRUE, street0VPIChance = TRUE, street0AggrChance = TRUE, "
        "street0VPI = FALSE, street0Aggr = FALSE, street0Calls = 0 WHERE id = ?",
        (player_id,),
    )
    if stored == "actions without actionType":
        cursor.execute("UPDATE HandsActions SET actionType = NULL")
    elif stored == "no actions":
        cursor.execute("DELETE FROM HandsActions")

    affected_db.repair_walk_chances()

    cursor.execute("SELECT street0VPIChance, street0AggrChance FROM HandsPlayers WHERE id = ?", (player_id,))
    assert tuple(cursor.fetchone()) == (1, 1)


def test_a_small_blind_all_in_from_posting_is_repaired(importer, fresh_db, monkeypatch) -> None:
    # Hand 9498788316: the small blind has one cent and posts it.
    small_blind = (
        "SELECT street0VPIChance, street0VPI, street0AggrChance FROM HandsPlayers "
        "WHERE position = 'S' AND handId = (SELECT id FROM Hands WHERE siteHandNo = 9498788316)"
    )
    cursor = fresh_db.get_cursor()
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "vpip", _as_the_affected_versions_stored_it)
        _import(importer, FORCED_ALL_IN)
    cursor.execute(small_blind)
    assert tuple(cursor.fetchone()) == (1, 0, 1)

    fresh_db.repair_walk_chances()
    # The other repair must not give it back.
    fresh_db.repair_blind_chances()

    cursor.execute(small_blind)
    assert tuple(cursor.fetchone()) == (0, 0, 0)
    repaired = _chances(fresh_db)

    fresh_db.recreate_tables()
    importer.clearFileList()
    _import(importer, FORCED_ALL_IN)
    assert repaired == _chances(fresh_db)


@pytest.mark.parametrize(
    ("path", "hands"), [(ANTE_AND_BLIND_ALL_IN, {3616781403, 3616842511}), (WALK_IN_POSITION_0, {31493031208})]
)
def test_a_walk_only_the_stored_actions_show_is_repaired(importer, fresh_db, monkeypatch, path, hands) -> None:
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "vpip", _as_the_affected_versions_stored_it)
        _import(importer, path)
    stored = _chances(fresh_db)

    fresh_db.repair_walk_chances()
    repaired = _chances(fresh_db)
    changed = {after[0] for before, after in zip(stored, repaired, strict=True) if before != after}
    assert hands <= changed

    fresh_db.recreate_tables()
    importer.clearFileList()
    _import(importer, path)
    assert repaired == _chances(fresh_db)


def test_a_second_run_changes_nothing(affected_db) -> None:
    affected_db.repair_walk_chances()
    changes = affected_db.connection.total_changes

    assert affected_db.count_wrong_walk_chances() == 0
    assert affected_db.repair_walk_chances() == 0

    assert affected_db.connection.total_changes == changes


def test_the_repair_is_committed(affected_db) -> None:
    affected_db.repair_walk_chances()
    repaired = _chances(affected_db)

    affected_db.rollback()

    assert _chances(affected_db) == repaired
    assert affected_db.count_wrong_walk_chances() == 0


def test_the_caches_follow_the_repair(affected_db) -> None:
    cursor = affected_db.get_cursor()
    cursor.execute("SELECT COALESCE(SUM(street0VPIChance), 0) FROM HudCache")
    before = cursor.fetchone()[0]

    affected_db.repair_walk_chances()

    cursor.execute("SELECT COALESCE(SUM(street0VPIChance), 0) FROM HudCache")
    after = cursor.fetchone()[0]
    cursor.execute("SELECT COALESCE(SUM(street0VPIChance), 0) FROM HandsPlayers")
    assert after == cursor.fetchone()[0]
    assert after < before


def test_a_failure_leaves_rows_and_caches_as_they_were(affected_db, monkeypatch) -> None:
    before = _chances(affected_db)
    monkeypatch.setattr(affected_db, "rebuild_hand_caches", MagicMock(side_effect=sqlite3.OperationalError("boom")))

    with pytest.raises(sqlite3.OperationalError):
        affected_db.repair_walk_chances()

    assert not affected_db.connection.in_transaction
    assert _chances(affected_db) == before


def test_a_failed_commit_rolls_the_repair_back(affected_db, monkeypatch) -> None:
    before = _chances(affected_db)
    monkeypatch.setattr(affected_db, "commit", MagicMock(side_effect=sqlite3.OperationalError("database is locked")))

    with pytest.raises(sqlite3.OperationalError):
        affected_db.repair_walk_chances()

    assert not affected_db.connection.in_transaction
    assert _chances(affected_db) == before


def _run_menu_action(db, *, confirmed: bool):
    """Run the Database menu handler against ``db``, with every Qt name mocked."""
    message_box = MagicMock()
    message_box.return_value.exec.return_value = message_box.Yes if confirmed else message_box.No
    handler = _method("dia_repair_walk_chances", {"QMessageBox": message_box, "_": str, "log": MagicMock()})
    window = MagicMock()
    window.db = db
    handler(window, None)
    window.release_global_lock.assert_called_once_with()
    return window, message_box


def test_the_menu_action_repairs_once_confirmed(affected_db) -> None:
    window, _ = _run_menu_action(affected_db, confirmed=True)

    assert affected_db.count_wrong_walk_chances() == 0
    assert window.info_box.call_args.args[0] == "Repair Walk Opportunities"


def test_the_menu_action_writes_nothing_when_declined(affected_db) -> None:
    before = _chances(affected_db)

    _run_menu_action(affected_db, confirmed=False)

    assert _chances(affected_db) == before


def test_the_menu_action_asks_nothing_when_there_is_nothing_to_repair(affected_db) -> None:
    affected_db.repair_walk_chances()

    window, message_box = _run_menu_action(affected_db, confirmed=True)

    message_box.assert_not_called()
    window.info_box.assert_called_once_with(
        "Repair Walk Opportunities", "No player holds a VPIP or aggression opportunity they never had."
    )
