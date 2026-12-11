"""The repair of the ``Hands.street{N}Raises`` values stored one column up (#968).

Importing the same file again skips the hands as duplicates, so the maintenance
action recomputes them from the players' own counters.
"""

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from tests.test_maintenance_lock import _method

CAKE = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash" / "Cake" / "Flop"
ALL_STREETS = CAKE / "LHE-FR-0.02-0.04-201105.All.streets.with.mucked.txt"
# A stud hand reaching seventh street, which the affected versions did not store at all.
STUD = CAKE.parents[1] / "FTP" / "Stud" / "7-Stud-USD-3-6-20106.Steal.from.HJ.Failure-3bet.by.button.txt"

# Counted by hand in the history: one preflop raise, then bet-raise-raise on the
# flop, bet-raise on the turn and on the river.
RIGHT = (1, 3, 2, 2, 0)
SHIFTED = (0, 1, 3, 2, 2)

SELECT_RAISES = "SELECT street0Raises, street1Raises, street2Raises, street3Raises, street4Raises FROM Hands ORDER BY id"
SET_RAISES = (
    "UPDATE Hands SET street0Raises = ?, street1Raises = ?, street2Raises = ?, street3Raises = ?, street4Raises = ?"
)


@pytest.fixture
def shifted_db(importer, fresh_db):
    """A database holding one hand as the affected versions stored it."""
    importer.addBulkImportImportFileOrDir(str(ALL_STREETS))
    importer.runImport()
    fresh_db.get_cursor().execute(SET_RAISES, SHIFTED)
    fresh_db.commit()
    return fresh_db


def _raises(db) -> list[tuple]:
    cursor = db.get_cursor()
    cursor.execute(SELECT_RAISES)
    return [tuple(row) for row in cursor.fetchall()]


def test_shifted_counts_are_recomputed_from_the_players(shifted_db) -> None:
    assert shifted_db.count_wrong_hand_raises() == 1

    assert shifted_db.repair_hand_raises() == 1

    assert _raises(shifted_db) == [RIGHT]


def _count_from_the_blinds(stats, hand) -> None:
    """``streetXRaises`` as the affected versions ran it: one street early."""
    for street in range(5):
        name = hand.actionStreets[street] if street < len(hand.actionStreets) else None
        stats.hands[f"street{street}Raises"] = sum(
            1 for action in hand.actions.get(name, []) if action[1] in ("raises", "bets", "completes")
        )


def _import(importer, *paths: Path) -> None:
    for path in paths:
        importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()


def test_the_repair_gives_what_a_fresh_import_stores(importer, fresh_db, monkeypatch) -> None:
    # Counted by hand: Hold'em first, then stud (a completion and a raise on third street).
    expected = [RIGHT, (2, 2, 1, 1, 1)]
    with monkeypatch.context() as affected:
        affected.setattr(DerivedStats, "streetXRaises", _count_from_the_blinds)
        _import(importer, ALL_STREETS)
        _import(importer, STUD)
    assert _raises(fresh_db) == [SHIFTED, (0, 2, 2, 1, 1)]

    assert fresh_db.repair_hand_raises() == 2
    repaired = _raises(fresh_db)

    fresh_db.recreate_tables()
    importer.clearFileList()
    _import(importer, ALL_STREETS)
    _import(importer, STUD)

    assert repaired == _raises(fresh_db) == expected


def test_a_second_run_changes_nothing(shifted_db) -> None:
    shifted_db.repair_hand_raises()
    changes = shifted_db.connection.total_changes

    assert shifted_db.count_wrong_hand_raises() == 0
    assert shifted_db.repair_hand_raises() == 0

    assert shifted_db.connection.total_changes == changes
    assert _raises(shifted_db) == [RIGHT]


def test_the_repair_is_committed(shifted_db) -> None:
    shifted_db.repair_hand_raises()

    shifted_db.rollback()

    assert _raises(shifted_db) == [RIGHT]


def test_a_missing_player_counter_counts_as_zero(shifted_db) -> None:
    """HandsPlayers' columns are nullable, those of Hands are not."""
    shifted_db.get_cursor().execute("UPDATE HandsPlayers SET street4Bets = NULL, street4Raises = NULL")
    shifted_db.commit()

    assert shifted_db.repair_hand_raises() == 1

    assert _raises(shifted_db) == [RIGHT]


def test_a_hand_without_player_rows_is_left_alone(shifted_db) -> None:
    """There is nothing to recompute it from, so it is not zeroed."""
    shifted_db.get_cursor().execute("DELETE FROM HandsPlayers")
    shifted_db.commit()

    assert shifted_db.count_wrong_hand_raises() == 0
    assert shifted_db.repair_hand_raises() == 0

    assert _raises(shifted_db) == [SHIFTED]


def test_a_failure_leaves_every_hand_as_it_was(importer, shifted_db) -> None:
    second = CAKE / "LHE-FR-0.02-0.04-201105.All-in.txt"
    importer.addBulkImportImportFileOrDir(str(second))
    importer.runImport()
    cursor = shifted_db.get_cursor()
    cursor.execute(SET_RAISES, SHIFTED)
    cursor.execute(
        "CREATE TRIGGER refuse_second_hand BEFORE UPDATE ON Hands WHEN OLD.id = 2 "
        "BEGIN SELECT RAISE(ABORT, 'disk trouble'); END"
    )
    shifted_db.commit()
    before = _raises(shifted_db)
    assert len(before) == 2

    with pytest.raises(Exception, match="disk trouble"):
        shifted_db.repair_hand_raises()

    assert _raises(shifted_db) == before


def test_a_failed_commit_rolls_the_repair_back(shifted_db, monkeypatch) -> None:
    monkeypatch.setattr(shifted_db, "commit", MagicMock(side_effect=sqlite3.OperationalError("database is locked")))

    with pytest.raises(sqlite3.OperationalError):
        shifted_db.repair_hand_raises()

    assert not shifted_db.connection.in_transaction
    assert _raises(shifted_db) == [SHIFTED]


def _run_menu_action(db, *, confirmed: bool):
    """Run the Database menu handler against ``db``, with every Qt name mocked."""
    message_box = MagicMock()
    message_box.return_value.exec.return_value = message_box.Yes if confirmed else message_box.No
    handler = _method("dia_repair_hand_raises", {"QMessageBox": message_box, "_": str, "log": MagicMock()})
    window = MagicMock()
    window.db = db
    handler(window, None)
    window.release_global_lock.assert_called_once_with()
    return window, message_box


def test_the_menu_action_repairs_once_confirmed(shifted_db) -> None:
    window, _ = _run_menu_action(shifted_db, confirmed=True)

    assert _raises(shifted_db) == [RIGHT]
    window.info_box.assert_called_once_with("Repair Raise Counts", "1 hand(s) repaired.")


def test_the_menu_action_writes_nothing_when_declined(shifted_db) -> None:
    _run_menu_action(shifted_db, confirmed=False)

    assert _raises(shifted_db) == [SHIFTED]


def test_the_menu_action_asks_nothing_when_there_is_nothing_to_repair(shifted_db) -> None:
    shifted_db.repair_hand_raises()

    window, message_box = _run_menu_action(shifted_db, confirmed=True)

    message_box.assert_not_called()
    window.info_box.assert_called_once_with("Repair Raise Counts", "Every hand already holds the right raise counts.")
