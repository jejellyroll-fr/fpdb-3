"""WPN jackpot fees must reconcile with actions and independent awards."""

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_truncated_history_1754 import _parse, _source, _without_summary


@pytest.mark.parametrize(
    ("name", "fee"),
    [("winning/modern_cash.txt", "0.02"), ("winning/plo8_cap_2026.txt", "0.04")],
)
def test_jackpot_fee_must_reconcile(name, fee):
    source = _source(name)
    control = _parse(source, "WinningPoker", name)
    assert control.totalpot == control.totalcollected + control.rake
    summary = f" | JP Fee ${fee}"
    assert source.count(summary) == 1
    for replacement in ("", " | JP Fee $0.01", " | JP Fee $0.03", " | JP Fee $bad"):
        with pytest.raises(FpdbHandPartial, match="awards conflict"):
            _parse(source.replace(summary, replacement), "WinningPoker", name)
    with pytest.raises(FpdbHandPartial):
        _parse(_without_summary(source), "WinningPoker", name)


@pytest.mark.parametrize(
    ("name", "fee"),
    [("winning/modern_cash.txt", "0.02"), ("winning/plo8_cap_2026.txt", "0.04")],
)
def test_conflicting_fee_does_not_store_a_partial_payout(tmp_path, name, fee):
    source = _source(name)
    path = tmp_path / "history.txt"
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    for index, (text, expected) in enumerate(
        ((source.replace(f"JP Fee ${fee}", "JP Fee $0.01"), 0), (source, 1), (source, 0))
    ):
        path.write_text(text, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.setCallHud(False)
            importer.addImportFile(str(path), "WinningPoker")
            assert importer.runImport()[0] == expected
        finally:
            importer.close()
        if index == 0:
            db = Database(config)
            try:
                assert db.connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (0,)
            finally:
                db.disconnect()
    db = Database(config)
    try:
        assert db.connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (1,)
        expected_rake = 6 if fee == "0.02" else 155
        assert db.connection.execute("SELECT SUM(totalProfit), SUM(rake) FROM HandsPlayers").fetchone() == (
            -expected_rake, expected_rake
        )
    finally:
        db.disconnect()
