"""Check supported native-to-PHH financial round trips against source ledgers."""

import pytest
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


@pytest.mark.parametrize(
    "index", range(len(CASES)), ids=["phenom-800", "phenom", "wpn", "ipoker", "ipoker-reversed", "winamax"]
)
def test_native_financial_phh_roundtrip(tmp_path, index):
    room, filename, source, gross, returns, common, charges, expected = CASES[index]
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

        # The source ledger supplies the expected amounts independently of PHH.
        seats = {name: seat for seat, name, *_ in native.players}

        def by_seat(amounts):
            return {seats[name]: cents(amount) for name, amount in amounts.items() if amount}

        assert by_seat(rebuilt.pot.committed) == {s: bet for s, (bet, _, _) in expected.items() if bet}
        assert by_seat(rebuilt.collectees) == {s: won for s, (_, won, _) in expected.items() if won}
        assert by_seat(rebuilt.pot.returned) == returns
        assert by_seat(rebuilt.pot.common) == common
        assert sum(bet for bet, _, _ in expected.values()) + sum(common.values()) + sum(returns.values()) == gross
        assert charges is not None
        assert cents(rebuilt.rake) == charges
    finally:
        db.close_connection()
