"""The repair of the VPIP opportunity older imports took from a folded blind (#1440).

Importing the same file again skips the hands as duplicates, so the maintenance
action restores it from what is already stored.
"""

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.database_rebuild import COUNT_MISSING_BLIND_CHANCES, REPAIR_BLIND_CHANCES
from fpdb_3_legacy.derived_stats_preflop import VPIP_ACTIONS
from fpdb_3_legacy.DerivedStats import DerivedStats
from tests.helpers.declared_history import simulate_legacy_provenance
from tests.test_maintenance_lock import _method

FLOP = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash" / "Stars" / "Flop"
WALK = FLOP / "LHE-10max-USD-1.00-2.00-200508.hero.takes.a.walk.txt"
# Six-handed hands, some with a player sitting out, some where a blind calls or raises then folds.
RING = FLOP / "NLHE-6max-USD-0.05-0.10-200911.txt"
CASH = FLOP.parents[1]
# Hand 2949203894: the big blind is all-in from posting, and the small blind folds to it.
FOLD_TO_ALL_IN_BLIND = CASH / "Bovada" / "Flop" / "NLHE-USD-ZONE - $0.02-$0.05 - 201411.Allin.blind.txt"
# Hand 1410171: two straddles, nobody plays, and the big blind folds to them.
FOLD_TO_STRADDLES = CASH / "GGPoker" / "Flop" / "PLO5-6max-USD-0.1-0.25-202104.over.straddle.txt"

original = DerivedStats.vpip


def _chances(db) -> list[tuple]:
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT h.siteHandNo, p.name, hp.position, hp.street0VPIChance, hp.street0VPI, h.playersVpi "
        "FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId JOIN Players p ON p.id = hp.playerId "
        "ORDER BY h.siteHandNo, p.name"
    )
    return [tuple(row) for row in cursor.fetchall()]


def _small_blind_vpip(db) -> tuple[int, int]:
    small_blinds = [row for row in _chances(db) if row[2] == "S"]
    return sum(row[4] for row in small_blinds), sum(row[3] for row in small_blinds)


def _import(importer, *paths: Path) -> None:
    for path in paths:
        importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()
    simulate_legacy_provenance(importer.database)


def _as_stored_before_691(stats, hand) -> None:
    """``vpip``, then every blind with a preflop fold dropped, whatever they did first."""
    original(stats, hand)
    blinds = {act[0] for act in hand.actions["BLINDSANTES"] if act[1] in ("small blind", "big blind")}
    preflop = hand.actions[hand.actionStreets[1]]
    for name in {act[0] for act in preflop if act[1] == "folds"} & blinds:
        row = stats.handsplayers[name]
        row["street0VPIChance"] = False
        if row["street0VPI"]:
            row["street0VPI"] = False
            stats.hands["playersVpi"] -= 1


def _as_stored_before_1440(stats, hand) -> None:
    """``vpip``, then the opportunity taken from the blinds who only folded."""
    original(stats, hand)
    blinds = {act[0] for act in hand.actions["BLINDSANTES"] if act[1] in ("small blind", "big blind")}
    preflop = hand.actions[hand.actionStreets[1]]
    voluntary = {act[0] for act in preflop if act[1] in VPIP_ACTIONS}
    for name in ({act[0] for act in preflop if act[1] == "folds"} & blinds) - voluntary:
        stats.handsplayers[name]["street0VPIChance"] = False


@pytest.fixture(params=[_as_stored_before_691, _as_stored_before_1440])
def affected_db(request, importer, fresh_db, monkeypatch):
    """A database holding the hands as the affected versions stored them."""
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "vpip", request.param)
        _import(importer, WALK, RING)
    return fresh_db


def test_the_small_blind_reads_100_percent_before_the_repair_only(affected_db) -> None:
    played, asked = _small_blind_vpip(affected_db)
    assert played == asked > 0

    affected_db.repair_blind_chances()

    # The 78 small blinds of the ring file, 31 of them played, and the one folded to a walk.
    assert _small_blind_vpip(affected_db) == (31, 79)


def test_the_repair_gives_what_a_fresh_import_stores(importer, affected_db) -> None:
    missing = affected_db.count_missing_blind_chances()
    assert missing > 0
    assert affected_db.repair_blind_chances() == missing
    repaired = _chances(affected_db)

    affected_db.recreate_tables()
    importer.clearFileList()
    _import(importer, WALK, RING)

    assert repaired == _chances(affected_db)


def test_a_walk_is_left_without_an_opportunity(affected_db) -> None:
    affected_db.repair_blind_chances()

    (hero,) = [row for row in _chances(affected_db) if row[0] == 2467687491 and row[1] == "Hero"]
    assert hero[2:5] == ("B", 0, 0)


def test_an_all_in_blind_is_left_without_an_opportunity(affected_db) -> None:
    cursor = affected_db.get_cursor()
    cursor.execute("SELECT id FROM HandsPlayers WHERE position = 'S' LIMIT 1")
    (player_id,) = cursor.fetchone()
    cursor.execute(
        "UPDATE HandsPlayers SET startCash = 100, committed = 100, street0Aggr = FALSE, "
        "street0Calls = 0, street0VPIChance = FALSE, street0AggrChance = TRUE WHERE id = ?",
        (player_id,),
    )

    affected_db.repair_blind_chances()

    cursor.execute("SELECT street0VPIChance FROM HandsPlayers WHERE id = ?", (player_id,))
    assert cursor.fetchone()[0] == 0


@pytest.mark.parametrize(
    ("path", "hand", "position"), [(FOLD_TO_ALL_IN_BLIND, 2949203894, "S"), (FOLD_TO_STRADDLES, 1410171, "B")]
)
@pytest.mark.parametrize("action_type", [True, False], ids=["actionType", "no actionType"])
def test_a_blind_who_folded_with_no_voluntary_money_in_is_repaired(
    importer, fresh_db, monkeypatch, path, hand, position, action_type
) -> None:
    # From HandsPlayers alone these look like a walk; the stored fold tells them apart.
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "vpip", _as_stored_before_1440)
        _import(importer, path)
    (before,) = [row for row in _chances(fresh_db) if row[0] == hand and row[2] == position]
    assert before[3:] == (0, 0, 0)
    if not action_type:  # imported before 3.10
        fresh_db.get_cursor().execute("UPDATE HandsActions SET actionType = NULL")

    fresh_db.repair_blind_chances()
    # The other repair must not take it away again.
    fresh_db.repair_walk_chances()
    repaired = _chances(fresh_db)
    assert [row[3:] for row in repaired if row[0] == hand and row[2] == position] == [(1, 0, 0)]

    fresh_db.recreate_tables()
    importer.clearFileList()
    _import(importer, path)
    assert repaired == _chances(fresh_db)


def test_the_count_and_the_repair_read_the_same_rows() -> None:
    # Both are written out in full, so that no value can reach them; this keeps them together.
    assert COUNT_MISSING_BLIND_CHANCES.split("FROM HandsPlayers\n", 1)[1] in REPAIR_BLIND_CHANCES


def test_a_second_run_changes_nothing(affected_db) -> None:
    affected_db.repair_blind_chances()
    changes = affected_db.connection.total_changes

    assert affected_db.count_missing_blind_chances() == 0
    assert affected_db.repair_blind_chances() == 0
    assert affected_db.connection.total_changes == changes


def test_the_repair_is_committed_and_the_caches_follow(affected_db) -> None:
    affected_db.repair_blind_chances()
    repaired = _chances(affected_db)

    affected_db.rollback()

    assert _chances(affected_db) == repaired
    cursor = affected_db.get_cursor()
    cursor.execute("SELECT SUM(street0VPIChance), SUM(street0VPI) FROM HudCache")
    cached = tuple(cursor.fetchone())
    assert cached == (sum(row[3] for row in repaired), sum(row[4] for row in repaired))


@pytest.mark.parametrize("failing", ["rebuild_hand_caches", "commit"])
def test_a_failure_leaves_everything_as_it_was(affected_db, monkeypatch, failing) -> None:
    before = _chances(affected_db)
    monkeypatch.setattr(affected_db, failing, MagicMock(side_effect=sqlite3.OperationalError("database is locked")))

    with pytest.raises(sqlite3.OperationalError):
        affected_db.repair_blind_chances()

    assert not affected_db.connection.in_transaction
    assert _chances(affected_db) == before


def _run_menu_action(db, *, confirmed: bool):
    """Run the Database menu handler against ``db``, with every Qt name mocked."""
    message_box = MagicMock()
    message_box.return_value.exec.return_value = message_box.Yes if confirmed else message_box.No
    handler = _method("dia_repair_blind_chances", {"QMessageBox": message_box, "_": str, "log": MagicMock()})
    window = MagicMock()
    window.db = db
    handler(window, None)
    window.release_global_lock.assert_called_once_with()
    return window, message_box


def test_the_menu_action_repairs_once_confirmed(affected_db) -> None:
    window, _ = _run_menu_action(affected_db, confirmed=True)

    assert affected_db.count_missing_blind_chances() == 0
    assert window.info_box.call_args.args[0] == "Repair Blind Opportunities"


def test_the_menu_action_writes_nothing_when_declined(affected_db) -> None:
    before = _chances(affected_db)

    _run_menu_action(affected_db, confirmed=False)

    assert _chances(affected_db) == before


def test_the_menu_action_asks_nothing_when_there_is_nothing_to_repair(affected_db) -> None:
    affected_db.repair_blind_chances()

    window, message_box = _run_menu_action(affected_db, confirmed=True)

    message_box.assert_not_called()
    window.info_box.assert_called_once_with(
        "Repair Blind Opportunities", "No folded blind is missing its VPIP opportunity."
    )
