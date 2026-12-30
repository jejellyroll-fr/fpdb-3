"""Certify selected native financial ledgers on disposable SQL servers."""

from pathlib import Path

import pytest
from test_financial_cross_format_1447 import CASES, cents, check_replay
from test_financial_native_hud_backends_1447 import _config
from test_wave10_backend_parity import _open_scratch_database

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer

STUD = (
    "Winamax",
    "stud.txt",
    (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
    ).read_text(encoding="utf-8"),
    23000,
    {2: 5000},
    {1: 500, 2: 500},
    200,
    {1: (8500, 0, -9000), 2: (8500, 17800, 8800)},
)

# Values are independently pinned from the native source in the SQLite
# controls. Each case gets its own empty server database.
CASES_BY_ROOM = {
    "phenom": CASES[0],
    "wpn": CASES[2],
    "ipoker": CASES[3],
    "winamax": CASES[5],
    "winamax_stud": STUD,
}


def fetch_all(database, query):
    cursor = database.get_cursor()
    try:
        cursor.execute(query)
        return list(cursor.fetchall())
    finally:
        cursor.close()


def execute(database, query, params=()):
    cursor = database.get_cursor()
    try:
        cursor.execute(query, params)
        database.commit()
    finally:
        cursor.close()


def import_twice(database, config, tmp_path, room, filename, source):
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = database
    importer.setCallHud(False)
    try:
        for index, result in enumerate(((1, 0), (0, 1))):
            path = tmp_path / f"{index}-{filename}"
            path.write_text(source, encoding="utf-8")
            assert importer.addImportFile(str(path), room)
            assert importer.runImport()[:2] == result
    finally:
        importer.database = None
        importer.close()


def check_report(database, profits):
    report = run_query(database, Query(metric="total_profit", group_by=("player",)))
    assert {row.group["player"]: row.value for row in report.rows} == profits


def check_cache(database, profits):
    cached = fetch_all(
        database,
        "SELECT p.name, SUM(hc.totalProfit) FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name",
    )
    assert dict(cached) == profits


def check_mutation(database, expected, validators):
    first, second = list(expected)[:2]
    execute(database, "UPDATE HandsPlayers SET totalProfit=totalProfit+1 WHERE seatNo=%s", (first,))
    execute(database, "UPDATE HandsPlayers SET totalProfit=totalProfit-1 WHERE seatNo=%s", (second,))
    try:
        database.rebuild_cache(None, None, "HudCache")
        # Each consumer must independently detect the offsetting mutation.
        for validate in validators:
            with pytest.raises(AssertionError):
                validate()
    finally:
        execute(database, "UPDATE HandsPlayers SET totalProfit=totalProfit-1 WHERE seatNo=%s", (first,))
        execute(database, "UPDATE HandsPlayers SET totalProfit=totalProfit+1 WHERE seatNo=%s", (second,))
        database.rebuild_cache(None, None, "HudCache")
    for validate in validators:
        validate()


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
@pytest.mark.parametrize("case", list(CASES_BY_ROOM))
def test_crossroom_financial_reload(tmp_path, backend, case):
    room, filename, source, gross, returns, common, charges, expected = CASES_BY_ROOM[case]
    config = _config(tmp_path, backend, "WinningPoker")
    params = config.get_db_parameters()
    name = f"fpdb_financial_cross_{case}_ci"
    params.update({"db-databaseName": name, "db-name": name})
    database = _open_scratch_database(config)
    try:
        import_twice(database, config, tmp_path, room, filename, source)
    finally:
        database.close_connection()

    database = Database(config)
    try:
        [(hand_id,)] = fetch_all(database, "SELECT id FROM Hands")

        def check():
            seats = fetch_all(
                database,
                "SELECT seatNo, committed, winnings, totalProfit FROM HandsPlayers ORDER BY seatNo",
            )
            assert {s: (bet, won, profit) for s, bet, won, profit in seats} == expected
            assert fetch_all(database, "SELECT finalPot FROM Hands") == [(gross - sum(returns.values()),)]
            restored = hand_factory(hand_id, config, database)
            assert restored is not None
            restored.assembleHand()
            names = {name: seat for seat, name, *_ in restored.players}

            def by_seat(mapping):
                return {names[name]: cents(amount) for name, amount in mapping.items() if amount}

            assert by_seat(restored.pot.returned) == returns
            assert by_seat(restored.pot.common) == common
            assert by_seat(restored.pot.committed) == {s: bet for s, (bet, _, _) in expected.items() if bet}
            assert by_seat(restored.collectees) == {s: won for s, (_, won, _) in expected.items() if won}
            if charges is not None:
                assert cents(restored.rake) == charges
            else:
                # The XML does not declare rake independently.
                assert cents(restored.rake) == gross - sum(returns.values()) - sum(
                    won for _, won, _ in expected.values()
                )
            if room == "iPoker":
                board_rows = fetch_all(
                    database,
                    "SELECT p.seatNo, hp.boardId, SUM(hp.collected) FROM HandsPots hp "
                    "JOIN HandsPlayers p ON p.handId=hp.handId AND p.playerId=hp.playerId "
                    "GROUP BY p.seatNo, hp.boardId",
                )
                assert {(seat, board): amount for seat, board, amount in board_rows} == {(3, 1): 45687, (5, 2): 45687}
            profits = {name: expected[seat][2] for name, seat in names.items()}
            check_report(database, profits)
            check_cache(database, profits)
            return restored

        restored = check()
        check_replay(restored)
        database.rebuild_cache(None, None, "HudCache")
        check()

        names = {name: seat for seat, name, *_ in restored.players}
        profits = {name: expected[seat][2] for name, seat in names.items()}
        check_mutation(database, expected, (check, lambda: check_report(database, profits),
                                           lambda: check_cache(database, profits)))

    finally:
        database.close_connection()
