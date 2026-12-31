from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hand_admission import _board, classify_hands
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history


def _flop(cards):
    return history("PokerStars", 1001).replace(
        "Aster: folds\nUncalled bet ($0.05) returned to Beryl\nBeryl collected $0.10 from pot",
        "Aster: calls $0.05\nBeryl: checks\n"
        f"*** FLOP *** [{cards}]\nAster: bets $0.10\nBeryl: folds\n"
        "Uncalled bet ($0.10) returned to Aster\nAster collected $0.20 from pot",
    ).replace("Total pot $0.10", "Total pot $0.20").replace(
        "Seat 1: Aster folded before Flop\nSeat 2: Beryl collected ($0.10)",
        "Seat 1: Aster collected ($0.20)\nSeat 2: Beryl folded on the Flop",
    )


def test_board_order_and_unknown_evidence():
    assert _board((None, 12, 4, None, None)) == (0, 4, 12, 0, 0)
    def hand(flop, turn=()):
        return SimpleNamespace(
            handid=1001, siteId=1, publicDB=False, hero="", players=[(1, "A"), (2, "B")],
            startTime="2026-01-01 12:00:00",
            gametype={"type": "ring", "base": "hold", "category": "holdem", "limitType": "nl",
                      "currency": "USD", "sb": "0.05", "bb": "0.10", "ante": 0, "mix": "none"},
            board={"FLOP": flop, "TURN": turn},
        )

    hands = [hand([]), hand(["As", "Kd", "2c"]), hand(["2c", "As", "Kd"]),
             hand(["As", "Kd", "3c"])]
    assert classify_hands(hands, [])[1:] == (0, 3)
    assert classify_hands(hands[1:], [])[1:] == (1, 1)
    assert classify_hands([hand(["As", "0x", "2c"]), hand(["Kd", "Qh", "2c"])], [])[1:] == (0, 1)
    assert classify_hands([hand(["As", "Kd", "2c"], ["4h"]),
                           hand(["As", "Kd", "2c"], ["5h"])], [])[1:] == (0, 1)


def test_stored_board_conflict_does_not_write(tmp_path, importer, fresh_db):
    paths = [tmp_path / f"board-{i}.txt" for i in range(3)]
    for path, cards in zip(paths, ("As Kd 2c", "2c As Kd", "As Kd 3c"), strict=True):
        path.write_text(_flop(cards))
    # Import separately to exercise the stored board columns as well as batch admission.
    results = []
    snapshots = []
    for path in paths:
        assert importer.addImportFile(str(path))
        results.append(importer.runImport())
        snapshots.append(counts(fresh_db))
    assert results[0][0] == 1
    assert results[1][0:2] == (0, 1)
    assert results[2][0] == 0 and results[2][2] == 1
    assert snapshots[0] == snapshots[1] == snapshots[2]
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone() == (1,)


@pytest.mark.parametrize("changed", [False, True])
def test_concurrent_board_admission_and_restart(tmp_path, legacy_config, fresh_db, changed):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    paths = [tmp_path / f"worker-{i}.txt" for i in range(2)]
    paths[0].write_text(_flop("As Kd 2c"))
    paths[1].write_text(_flop("As Kd 3c" if changed else "As Kd 2c"))
    barrier = Barrier(2)

    def run(path):
        db = Database(legacy_config)
        try:
            imp = Importer(caller=None, settings={"testData": False, "threads": 1}, config=legacy_config, sql=None)
            imp.database = db
            assert imp.addImportFile(str(path))
            barrier.wait(timeout=10)
            return imp.runImport()[:3]
        finally:
            db.disconnect()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, paths))
    assert sorted(results) == sorted([(1, 0, 0), (0, 0, 1) if changed else (0, 1, 0)])
    before = counts(fresh_db)
    assert before["Hands"] == 1 and before["HandsPlayers"] == 2
    db = Database(legacy_config)
    try:
        imp = Importer(caller=None, settings={"testData": False, "threads": 1}, config=legacy_config, sql=None)
        imp.database = db
        # Reimport whichever source won admission.
        winner = paths[next(i for i, result in enumerate(results) if result[0] == 1)]
        assert imp.addImportFile(str(winner))
        assert imp.runImport()[:3] == (0, 1, 0)
    finally:
        db.disconnect()
    assert counts(fresh_db) == before


def test_stored_starting_stack_conflict(tmp_path, importer, fresh_db):
    first = tmp_path / "first.txt"
    first.write_text(history("PokerStars", 1001))
    changed = tmp_path / "changed.txt"
    changed.write_text(history("PokerStars", 1001).replace("Aster ($10.00 in chips)", "Aster ($20.00 in chips)"))
    assert importer.addImportFile(str(first))
    assert importer.runImport()[0] == 1
    assert importer.addImportFile(str(changed))
    result = importer.runImport()
    assert result[0] == 0 and result[2] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone() == (1,)
    cursor.close()
