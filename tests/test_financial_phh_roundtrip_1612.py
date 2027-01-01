"""Check supported native-to-PHH financial round trips against source ledgers."""

import re
import tomllib
from pathlib import Path

import pytest
from defusedxml import ElementTree
from test_financial_cross_format_1447 import CASES, cents

from fpdb_3_legacy import phh_export, phh_import
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

# These exports cannot represent the evidenced rake or the five-card variant.
# A refusal is distinct from a successful financial round trip.
REFUSALS = (
    "PHH does not represent the rake amount separately",
    "PHH does not represent the rake amount separately",
    "PHH does not represent the rake amount separately",
    "PHH's Omaha mapping has exactly four hole cards",
    "PHH's Omaha mapping has exactly four hole cards",
    None,
)


def _assert_source_ledger(hand, native, case):
    _, _, _, gross, returns, common, charges, expected = case
    seats = {name: seat for seat, name, *_ in native.players}

    def by_seat(amounts):
        return {seats[name]: cents(amount) for name, amount in amounts.items() if amount}

    assert by_seat(hand.pot.committed) == {s: bet for s, (bet, _, _) in expected.items() if bet}
    assert by_seat(hand.collectees) == {s: won for s, (_, won, _) in expected.items() if won}
    assert by_seat(hand.pot.returned) == returns
    assert by_seat(hand.pot.common) == common
    assert sum(bet for bet, _, _ in expected.values()) + sum(common.values()) + sum(returns.values()) == gross
    assert charges is not None
    assert cents(hand.rake) == charges


def _check_stored_phh(phh_path, config, db, native, case):
    document = next(phh_import.iter_documents(phh_path))
    parsed = phh_import.build_hand(document)
    assert phh_export.compare_native_round_trip(native, parsed) is None
    _assert_source_ledger(parsed, native, case)
    # Exercise the supported PHH through the actual importer and SQL reload.
    for expected_import in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            assert importer.addImportFile(str(phh_path))
            assert importer.runImport()[:2] == expected_import
        finally:
            importer.close()

    for rebuild_cache in (False, True):
        if rebuild_cache:
            db.rebuild_cache(None, None, "HudCache")
        cursor = db.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands ORDER BY id DESC")
            ids = cursor.fetchall()
        finally:
            cursor.close()
        assert len(ids) == 2
        stored = hand_factory(ids[0][0], config, db)
        assert stored is not None
        stored.assembleHand()
        assert phh_export.compare_native_round_trip(native, stored) is None
        _assert_source_ledger(stored, native, case)


@pytest.mark.parametrize(
    "index", range(len(CASES)), ids=["phenom-800", "phenom", "wpn", "ipoker", "ipoker-reversed", "winamax"]
)
def test_native_financial_phh_roundtrip(tmp_path, index):
    room, filename, source, *_ = CASES[index]
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        assert importer.addImportFile(str(path), room)
        assert importer.runImport()[:2] == (1, 0)
    finally:
        importer.close()

    db = Database(config)
    try:
        cursor = db.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            [(hand_id,)] = cursor.fetchall()
        finally:
            cursor.close()
        native = hand_factory(hand_id, config, db)
        assert native is not None
        native.assembleHand()
        if REFUSALS[index] is not None:
            with pytest.raises(phh_import.PHHImportError) as error:
                phh_export.export_hand_to_phh(native)
            assert error.value.reason == REFUSALS[index]
            return

        exported = phh_export.export_hand_to_phh(native)
        phh_path = tmp_path / "roundtrip.phh"
        phh_path.write_text(exported, encoding="utf-8")
        document = next(phh_import.iter_documents(phh_path))
        rebuilt = phh_import.build_hand(document)
        assert phh_export.compare_native_round_trip(native, rebuilt) is None

        _assert_source_ledger(rebuilt, native, CASES[index])
        _check_stored_phh(phh_path, config, db, native, CASES[index])
    finally:
        db.close_connection()


def test_native_ipoker_nlhe_phh_sql_roundtrip(tmp_path):
    fixture = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/iPoker/Flop/NLHE-EUR-0.01-0.02-201701.new.datetime.format.txt"
    )
    session = fixture.read_bytes().decode("cp1252")
    match = re.search(r'<game gamecode="3858162919".*?</game>', session, re.S)
    assert match is not None
    source = session[: session.index("<game ")] + match[0] + "</session>"
    [game] = ElementTree.fromstring(source).findall("game")
    expected = {
        1: (2, 0, -2),
        2: (0, 0, 0),
        3: (1, 0, -1),
        4: (2, 0, -2),
        5: (0, 0, 0),
        6: (2, 7, 5),
        8: (0, 0, 0),
        10: (0, 0, 0),
    }
    players = game.findall("./general/players/player")
    assert {
        int(player.attrib["seat"]): (
            cents(player.attrib["bet"].removeprefix("€")),
            cents(player.attrib["win"].removeprefix("€")),
        )
        for player in players
    } == {seat: (bet, won) for seat, (bet, won, _) in expected.items()}
    case = ("iPoker", "session.xml", source, 7, {}, {}, 0, expected)
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        assert importer.addImportFile(str(path), "iPoker")
        assert importer.runImport()[:2] == (1, 0)
    finally:
        importer.close()
    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        native = hand_factory(hand_id, config, db)
        assert native is not None
        native.assembleHand()
        _assert_source_ledger(native, native, case)
        [winner] = [name for name, amount in native.collectees.items() if amount]
        assert winner in native.mucked and winner not in native.shown
        exported = phh_export.export_hand_to_phh(native)
        document = tomllib.loads(exported)
        winner_index = document["players"].index(winner) + 1
        assert not any(action.startswith(f"p{winner_index} sm") for action in document["actions"])
        phh_path = tmp_path / "ipoker.phh"
        phh_path.write_text(exported, encoding="utf-8")
        _check_stored_phh(phh_path, config, db, native, case)
    finally:
        db.close_connection()
