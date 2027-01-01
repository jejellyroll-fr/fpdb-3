"""Check native iPoker NLHE seat settlements across isolated SQL backends."""

from decimal import Decimal
from pathlib import Path

import pytest
from defusedxml import ElementTree
from test_financial_native_hud_backends_1447 import _config
from test_wave10_backend_parity import _open_scratch_database

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/iPoker/Flop/NLHE-EUR-0.01-0.02-201701.new.datetime.format.txt"
)


def _minor(value):
    amount = Decimal(value.removeprefix("€"))
    assert amount * 100 == (amount * 100).to_integral_value()
    return int(amount * 100)


def _native_ledger(source):
    games = ElementTree.fromstring(source).findall("game")
    return {
        game.attrib["gamecode"]: {
            int(player.attrib["seat"]): (
                _minor(player.attrib["bet"]),
                _minor(player.attrib["win"]),
                _minor(player.attrib["win"]) - _minor(player.attrib["bet"]),
            )
            for player in game.findall("./general/players/player")
        }
        for game in games
    }


def _rows(database, query):
    cursor = database.get_cursor()
    try:
        cursor.execute(query)
        return list(cursor.fetchall())
    finally:
        cursor.close()


def _check_native_evidence(source, expected):
    assert len(expected) == 3
    assert {
        key: (sum(v[0] for v in seats.values()), sum(v[1] for v in seats.values())) for key, seats in expected.items()
    } == {
        "3858162574": (16, 15),
        "3858162748": (25, 24),
        "3858162919": (7, 7),
    }
    # This source declares five cents for seat 2 in hand 3858162748.
    # Its action stream has a one-cent blind and a raise with sum four.
    # The importer treats the raise as a total of four. Keep the one-cent
    # disagreement visible; the source does not establish a separate return
    # or rake, so this hand is not certified as a balanced native ledger.
    game = next(g for g in ElementTree.fromstring(source).findall("game") if g.attrib["gamecode"] == "3858162748")
    players = {p.attrib["name"]: int(p.attrib["seat"]) for p in game.findall("./general/players/player")}
    seat_actions = [
        (r.attrib["no"], a.attrib["type"], _minor(a.attrib["sum"]))
        for r in game.findall("round")
        for a in r.findall("action")
        if players[a.attrib["player"]] == 2 and _minor(a.attrib["sum"])
    ]
    assert seat_actions == [("0", "1", 1), ("1", "23", 4)]
    assert expected["3858162748"][2] == (5, 0, -5)
    # Do not certify the ambiguous seat until the room's raise convention is
    # established. All other seats remain independently comparable.
    verdicts = {
        ("3858162748", 2): ("insufficient", "Declared 5 cents; blind 1 and raise-to 4 cents"),
    }
    assert verdicts[("3858162748", 2)][0] == "insufficient"
    return verdicts


def _import_twice(database, config, tmp_path, source):
    for iteration, expected_result in enumerate(((3, 0), (0, 3))):
        path = tmp_path / f"session-{iteration}.xml"
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = database
        importer.setCallHud(False)
        try:
            assert importer.addImportFile(str(path), "iPoker")
            assert importer.runImport()[:2] == expected_result
        finally:
            importer.database = None  # type: ignore[assignment]  # The test owns this connection.
            importer.close()


def _check_cache(database, source, expected, verdicts):
    profits = {}
    for game in ElementTree.fromstring(source).findall("game"):
        hand_id = game.attrib["gamecode"]
        for player in game.findall("./general/players/player"):
            seat, name = int(player.attrib["seat"]), player.attrib["name"]
            profit = -4 if (hand_id, seat) in verdicts else expected[hand_id][seat][2]
            count, total = profits.get(name, (0, 0))
            profits[name] = (count + 1, total + profit)
    cached = _rows(
        database,
        "SELECT p.name, SUM(hc.n), SUM(hc.totalProfit) FROM HudCache hc "
        "JOIN Players p ON p.id=hc.playerId GROUP BY p.name",
    )
    assert {name: (count, profit) for name, count, profit in cached} == profits


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql"])
def test_ipoker_nlhe_native_seat_settlement(tmp_path, backend):
    source = SOURCE.read_bytes().decode("cp1252")
    expected = _native_ledger(source)
    verdicts = _check_native_evidence(source, expected)
    if backend == "sqlite":
        config = build_config(tmp_path, config_file="HUD_config.xml.example")
    else:
        config = _config(tmp_path, backend, "iPoker")
        params = config.get_db_parameters()
        params.update({"db-databaseName": "fpdb_financial_ipoker_nlhe_ci", "db-name": "fpdb_financial_ipoker_nlhe_ci"})
    database = _open_scratch_database(config)
    try:
        _import_twice(database, config, tmp_path, source)
    finally:
        database.close_connection()

    database = Database(config)
    try:
        for rebuilt in (False, True):
            if rebuilt:
                database.rebuild_cache(None, None, "HudCache")
            _check_cache(database, source, expected, verdicts)
            hands = _rows(database, "SELECT id, siteHandNo FROM Hands")
            assert {str(source_id) for _, source_id in hands} == set(expected)
            for hand_id, source_id in hands:
                restored = hand_factory(hand_id, config, database)
                assert restored is not None
                restored.assembleHand()
                seats = _rows(
                    database,
                    "SELECT h.siteHandNo, hp.seatNo, hp.committed, hp.winnings, hp.totalProfit "
                    "FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId",
                )
                actual = {
                    seat: (bet, won, profit) for sid, seat, bet, won, profit in seats if str(sid) == str(source_id)
                }
                source_id = str(source_id)
                assert actual.keys() == expected[source_id].keys()
                for seat, (bet, won, profit) in actual.items():
                    assert profit == won - bet
                    assert won == expected[source_id][seat][1]
                    if (source_id, seat) in verdicts:
                        assert verdicts[(source_id, seat)] == (
                            "insufficient",
                            "Declared 5 cents; blind 1 and raise-to 4 cents",
                        )
                        # Characterize the current raise-to interpretation without
                        # certifying it as the native declared commitment.
                        assert (bet, won, profit) == (4, 0, -4)
                    else:
                        assert (bet, won, profit) == expected[source_id][seat]
                names = {name: seat for seat, name, *_ in restored.players}
                assert {names[name]: row["totalProfit"] for name, row in restored.handsplayers.items()} == {
                    seat: values[2] for seat, values in actual.items()
                }
                assert {names[name]: int(amount * 100) for name, amount in restored.collectees.items()} == {
                    seat: values[1] for seat, values in expected[source_id].items() if values[1]
                }

    finally:
        database.close_connection()
