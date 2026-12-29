"""Preserve equal high/low Winamax collection lines in native diagnostics."""

import hashlib
import shutil
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.financial_diagnostic import diagnose_financial_hand
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.native_settlement_evidence import capture_native_summary, compare_winamax_awards
from fpdb_3_legacy.WinamaxToFpdb import Winamax

SOURCE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
)


def test_native_split_awards_and_uncalled_return_survive_reload(importer, fresh_db, legacy_config, tmp_path):
    raw = SOURCE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == "df967d896d780da9a9cfc9021ee992b35e8b19e709ced8c27fb7023a141f0104"
    source = raw.decode("utf-8")
    evidence = capture_native_summary("Winamax", source)
    assert evidence.winamax_awards == ((2, "Player0", 11400), (2, "Player0", 11400))
    assert evidence.winamax_return == (2, "Player0", 5000)
    path = tmp_path / SOURCE.name
    shutil.copyfile(SOURCE, path)
    (parsed,) = Winamax(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert parsed.collectees["Player0"] == Decimal(178)
    assert parsed.pot.returned["Player0"] == Decimal(50)
    assert compare_winamax_awards(parsed, evidence).status == "balanced"
    importer.addImportFile(str(path), "Winamax")
    assert importer.runImport()[0] == 1
    importer.addImportFile(str(path), "Winamax")
    assert importer.runImport()[0] == 0
    [(hid,)] = fresh_db.connection.execute("SELECT id FROM Hands").fetchall()
    restored = hand_factory(hid, legacy_config, fresh_db)
    assert compare_winamax_awards(restored, evidence).status == "balanced"
    reopened = Database(legacy_config)
    try:
        restored = hand_factory(hid, legacy_config, reopened)
        assert compare_winamax_awards(restored, evidence).status == "balanced"
        assert restored.pot.returned["Player0"] == Decimal(50)
    finally:
        reopened.disconnect()
    _assert_refund_mismatch(restored, evidence, source, parsed)
    diagnostic = diagnose_financial_hand("Winamax", source, parsed, stored=restored)
    assert diagnostic.stored is not None and diagnostic.stored.native.status == "totals_balanced"
    fresh_db.rebuild_cache(None, None, "HudCache")
    restored = hand_factory(hid, legacy_config, fresh_db)
    assert compare_winamax_awards(restored, evidence).status == "balanced"
    parsed.collectees["Player0"] -= Decimal(".01")
    parsed.collectees["Hero"] = Decimal(".01")
    result = diagnose_financial_hand("Winamax", source, parsed).parsed.native
    assert result.reason == "seat_award_mismatch"
    assert result.differences == ((1, "award", 0, 1), (2, "award", 22800, 22799))

    # A negative award cannot be hidden by an inflated return, even when
    # their sum equals the two native collection lines.
    parsed.collectees["Player0"] = Decimal(-1)
    parsed.pot.returned["Player0"] = Decimal(229)
    assert compare_winamax_awards(parsed, evidence).reason == "invalid_parsed_amount"
    parsed.collectees["Player0"] = Decimal(178)
    parsed.pot.returned["Player0"] = Decimal(50)
    parsed.collectees["Unknown seat"] = Decimal(1)
    assert compare_winamax_awards(parsed, evidence).reason == "unresolved_seat"


def _assert_refund_mismatch(restored, evidence, source, parsed):
    # Moving money between a refund and an award preserves the gross total.
    restored.collectees["Player0"] += Decimal(1)
    restored.pot.returned["Player0"] -= Decimal(1)
    try:
        mismatch = compare_winamax_awards(restored, evidence)
        assert (mismatch.reason, mismatch.differences) == ("native_return_mismatch", ((2, 5000, 4900),))
        diagnostic = diagnose_financial_hand("Winamax", source, parsed, stored=restored)
        assert diagnostic.stored.native.differences == ((2, "refund", 5000, 4900),)
    finally:
        restored.collectees["Player0"] -= Decimal(1)
        restored.pot.returned["Player0"] += Decimal(1)


def test_native_summary_must_match_each_collection_line():
    source = SOURCE.read_text(encoding="utf-8")
    evidence = capture_native_summary("Winamax", source.replace("won 114€", "won 113€", 1))
    assert evidence.award_problem == "native_award_rows_mismatch"
    changed = source.replace("collected 114€", "collected 113€", 1).replace("won 114€", "won 113€", 1)
    evidence = capture_native_summary("Winamax", changed)
    assert evidence.award_problem == "native_award_total_mismatch"


def test_mixed_showdown_summary_uses_totals_only():
    source = SOURCE.read_text(encoding="utf-8")
    changed = source.replace(" won 114€", " showed [As 2s] and won 114€ with a low", 1)
    assert changed != source
    evidence = capture_native_summary("Winamax", changed)
    assert evidence.winamax_awards is None and evidence.award_problem is None


def test_terminal_stud_return_requires_complete_source_actions():
    source = SOURCE.read_text(encoding="utf-8")
    assert capture_native_summary("Winamax", source.replace("Hero folds", "Hero calls 50€")).winamax_return is None
    assert capture_native_summary("Winamax", source.replace("Player0 bets 50€", "Player0 raises 50€")).winamax_return is None
    assert capture_native_summary("Winamax", source.replace("Player0 checks", "Player0 folds", 1)).winamax_return is None
    assert capture_native_summary("Winamax", source.replace("\n", "\r\n")).winamax_return == (2, "Player0", 5000)
