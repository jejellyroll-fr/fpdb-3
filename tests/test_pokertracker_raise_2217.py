"""Synthetic PokerTracker iPoker exports with independently known chip flow."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker
from tests.helpers.analytics_golden import build_config
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_atomic_hand_admission_2166 import counts

ROOT = Path(__file__).resolve().parents[1]


def history():
    return """GAME #90002217 Version:26.7.1.25 Uncalled:Y Omaha PL €1/€2 2026-01-01 12:00:00/GMT
Table Info: Size: 6, Blinds: 1/2
Table Synthetic, 123456
Seat 1: Alpha (€120.00 in chips)  DEALER
Seat 2: Beta (€100.00 in chips)
Alpha: Post SB €1
Beta: Post BB €2
*** HOLE CARDS ***
Dealt to Alpha [SA HA D2 C3]
Alpha: Raise (NF) €6
Beta: Call €4
*** FLOP *** [C4 D5 H6]
Beta: Check
Alpha: Bet €12
Beta: Call €12
*** TURN *** [S7]
Beta: Check
Alpha: Bet €36
Beta: Call €36
*** RIVER *** [C8]
Beta: Bet €10
Alpha: Raise (NF) €66 Allin
Beta: Call €36 Allin
Uncalled bet (€20) returned to Alpha
*** SHOW DOWN ***
Alpha: Shows [SA HA D2 C3]
Beta: Shows [SK HK DQ CJ]
*** SUMMARY ***
Total pot €200 Rake €4
Alpha: wins €196
"""


def parse(config, source):
    return PokerTracker(config=config, in_path="synthetic.txt", autostart=False).processHand(source)


@pytest.mark.parametrize("raise_text", ["Raise (NF) €66 Allin", "Raise (NF) Allin €66", "Raise (NF) €66"])
def test_raise_identity_amount_and_refund(legacy_config, raise_text):
    hand = parse(legacy_config, history().replace("Raise (NF) €66 Allin", raise_text))
    assert hand.actions["RIVER"] == [
        ("Beta", "bets", Decimal(10), False),
        ("Alpha", "raises", Decimal(56), Decimal(66), Decimal(10), True),
        ("Beta", "calls", Decimal(36), True),
    ]
    assert hand.pot.returned == {"Alpha": Decimal(20)}
    assert hand.pot.committed == {"Alpha": Decimal(100), "Beta": Decimal(100)}
    assert hand.stacks == {"Alpha": Decimal(20), "Beta": Decimal(0)}
    assert (hand.totalpot, hand.rake, hand.totalcollected) == (200, 4, 196)
    assert hand.holecards["PREFLOP"]["Alpha"][1] == ["As", "Ah", "2d", "3c"]
    assert set(sum(hand.holecards["PREFLOP"]["Beta"], [])) == {"Ks", "Kh", "Qd", "Jc"}


@pytest.mark.parametrize("name", ["Call Raise", "Allin Fold", "Raise (NF) Player"])
def test_action_words_in_names(legacy_config, name):
    hand = parse(legacy_config, history().replace("Alpha", name))
    assert hand.actions["RIVER"][1][0] == name
    assert hand.pot.returned == {name: Decimal(20)}


@pytest.mark.parametrize("before,after", [
    ("Alpha: Raise (NF) €66 Allin", "Unknown: Raise (NF) €66 Allin"),
    ("returned to Alpha", "returned to Beta"),
    ("Uncalled bet (€20)", "Uncalled bet (€19)"),
    ("Alpha (€120.00", "Alpha (€121.00"),
])
def test_contradictory_evidence_is_refused(legacy_config, before, after):
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        parse(legacy_config, history().replace(before, after))


def test_raise_folds_and_uncalled_blinds(legacy_config):
    source = history().split("*** FLOP ***")[0].replace("Beta: Call €4\n", "")
    source += "Beta: Fold\nUncalled bet (€4) returned to Alpha\n*** SUMMARY ***\nTotal pot €4 Rake €0\nAlpha: wins €4\n"
    hand = parse(legacy_config, source)
    assert [a[:2] for a in hand.actions["PREFLOP"]] == [("Alpha", "raises"), ("Beta", "folds")]
    assert hand.pot.returned == {"Alpha": Decimal(4)}
    assert hand.totalpot == 4


def certify(tmp_path, config, db):
    path = tmp_path / "tracker.txt"

    def run(source):
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            assert importer.addImportFile(str(path), "PokerTracker")
            return importer.runImport()
        finally:
            importer.close()

    assert run(history())[:2] == (1, 0)
    db.rollback()
    before = counts(db)
    db.rollback()
    fresh = Database(config)
    try:
        cursor = fresh.get_cursor()
        cursor.execute("SELECT id, finalPot FROM Hands")
        [(hand_id, pot)] = cursor.fetchall()
        assert pot == 20000
        cursor.execute("SELECT p.name, hp.winnings, hp.totalProfit FROM HandsPlayers hp "
                       "JOIN Players p ON p.id=hp.playerId")
        assert {name: (won, profit) for name, won, profit in cursor.fetchall()} == {
            "Alpha": (19600, 9600), "Beta": (0, -10000),
        }
        cursor.execute("SELECT p.name, a.actionType, a.allIn FROM HandsActions a "
                       "JOIN Players p ON p.id=a.playerId WHERE a.street=3 ORDER BY a.actionNo")
        assert [(name, kind, bool(allin)) for name, kind, allin in cursor.fetchall()] == [
            ("Beta", "bets", False), ("Alpha", "raises", True), ("Beta", "calls", True),
        ]
        fresh.rollback()
        restored = hand_factory(hand_id, config, fresh)
        assert restored is not None
        assert set(sum(restored.holecards["PREFLOP"]["Alpha"], [])) == {"As", "Ah", "2d", "3c"}
        assert set(sum(restored.holecards["PREFLOP"]["Beta"], [])) == {"Ks", "Kh", "Qd", "Jc"}
    finally:
        fresh.disconnect()
    assert run(history())[:2] == (0, 1)
    db.rollback()
    assert counts(db) == before
    db.rollback()
    conflict = run(history().replace("Alpha (€120.00", "Alpha (€121.00"))
    assert conflict[0] == 0 and conflict[2] == 1
    db.rollback()
    assert counts(db) == before
    db.rollback()


def test_sqlite_import_reload_and_retry(tmp_path):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    try:
        db.recreate_tables()
        certify(tmp_path, config, db)
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_import_reload_and_retry(tmp_path, backend):
    config, db = open_disposable_server(tmp_path, backend, ROOT)
    try:
        db.recreate_tables()
        certify(tmp_path, config, db)
    finally:
        try:
            db.drop_tables()
        finally:
            db.disconnect()
