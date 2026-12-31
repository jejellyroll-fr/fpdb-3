"""Synthetic PartyPoker tournament blind and ante accounting."""

import os
import tempfile
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker


def history(*, big_stack=1000, ante=400, explicit=""):
    return f"""***** Hand History for Game 123456789 *****
NL Hold'em Trny: 987654321 Level: 1 Blinds(500/1000 - 400) - Thu Dec 31 12:00:00 ET 2026
Table Synthetic (Real Money) Seat 1 is the button
Seat 1: Button (10000)
Seat 2: Small (10000)
Seat 3: Big ({big_stack})
Button posts ante {ante}.
Small posts ante {ante}.
Big posts ante {ante}.
{explicit}** Dealing down cards **
Dealt to Button [Ah Ad]
Button calls 1000.
Small calls 500.
** Dealing Flop ** [ 6c, 7d, 8h ]
Small checks.
Button checks.
** Dealing Turn ** [ 9s ]
Small checks.
Button checks.
** Dealing River ** [ Tc ]
Small checks.
Button checks.
Big shows [ Js, Qd ]
Button wins 800.
Big wins 3000.
Total pot 3800 | Rake 0
"""


def parse(text):
    parser = PartyPoker(config=Config(), in_path="synthetic.txt", autostart=False)
    parser.setFileType("", "utf8")
    parser.whole_file = text
    return parser.processHand(text)


def test_short_big_blind_uses_stack_after_ante():
    hand = parse(history())
    hand.totalPot()
    assert hand.pot.common["Big"] == Decimal(400)
    assert hand.pot.committed["Big"] == Decimal(600)
    assert hand.stacks["Big"] == 0
    assert hand.totalpot == 3800
    assert hand.rake == 0
    assert dict(hand.collectees) == {"Button": Decimal(800), "Big": Decimal(3000)}
    assert sum(hand.pot.common.values()) + sum(hand.pot.committed.values()) == 3800
    assert Decimal(10000) - hand.stacks["Button"] == 1400
    assert Decimal(10000) - hand.stacks["Small"] == 1400
    hand.assembleHand()
    assert not hand.handsplayers["Big"]["street0VPI"]


def test_full_stack_and_explicit_blind():
    source = history(big_stack=1400, explicit="Big posts big blind 1000.\n")
    source = source.replace("wins 800", "wins 1200").replace("pot 3800", "pot 4200")
    hand = parse(source)
    hand.totalPot()
    assert hand.pot.committed["Big"] == 1000
    assert hand.stacks["Big"] == 0
    assert hand.totalpot == 4200
    assert dict(hand.collectees) == {"Button": Decimal(1200), "Big": Decimal(3000)}


def test_no_ante_keeps_the_full_blind():
    source = history(explicit="Big posts big blind 1000.\n")
    source = source.replace("Button posts ante 400.\n", "").replace("Small posts ante 400.\n", "")
    source = source.replace("Big posts ante 400.\n", "").replace("wins 800", "wins 1000")
    source = source.replace("wins 3000", "wins 1500").replace("pot 3800", "pot 2500")
    hand = parse(source)
    hand.totalPot()
    assert hand.pot.committed["Big"] == 1000
    assert hand.totalpot == 2500
    assert sum(hand.collectees.values()) == 2500


def test_short_small_blind_uses_stack_after_ante():
    source = history(big_stack=10000).replace("Small (10000)", "Small (700)")
    source = source.replace("Small calls 500.", "Big checks.").replace("Small checks.\n", "")
    source = source.replace("Button checks.\n", "Button checks.\nBig checks.\n")
    source = source.replace("Button wins 800", "Button wins 1400").replace("Big wins 3000", "Big wins 2100")
    hand = parse(source.replace("pot 3800", "pot 3500"))
    hand.totalPot()
    assert hand.pot.common["Small"] == 400
    assert hand.pot.committed["Small"] == 300
    assert hand.stacks["Small"] == 0
    assert hand.totalpot == 3500
    assert sum(hand.collectees.values()) == 3500


def test_ante_can_consume_the_entire_stack():
    source = history(big_stack=400).replace("wins 800", "wins 2000").replace("wins 3000", "wins 1200")
    hand = parse(source.replace("pot 3800", "pot 3200"))
    hand.totalPot()
    assert hand.pot.common["Big"] == 400
    assert hand.pot.committed["Big"] == 0
    assert hand.stacks["Big"] == 0
    assert hand.totalpot == 3200


@pytest.mark.parametrize("post", ["Big posts big blind 1000.", "Small posts big blind 600."])
def test_contradictory_explicit_blind_is_refused(post):
    with pytest.raises(FpdbHandPartial, match="contradicts"):
        parse(history(explicit=post + "\n"))


@pytest.mark.parametrize("mutation", ["original_stack", "double_ante"])
def test_short_blind_oracle_kills_mutations(monkeypatch, mutation):
    original = PartyPoker._inferred_tournament_blind

    def mutated(self, hand, player, stack, nominal, posts, amount_group):
        amount = Decimal(original(self, hand, player, stack, nominal, posts, amount_group))
        if player == "Big":
            amount = min(Decimal(str(stack)), Decimal(str(nominal))) if mutation == "original_stack" else amount - 400
        return str(amount)

    monkeypatch.setattr(PartyPoker, "_inferred_tournament_blind", mutated)
    hand = parse(history())
    with pytest.raises(AssertionError):
        assert hand.pot.committed["Big"] == 600
        assert hand.stacks["Big"] == 0


@contextmanager
def disposable_database(config, backend):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    if backend == "sqlite":
        db = Database(config)
        try:
            db.recreate_tables()
            yield db
        finally:
            db.disconnect()
        return
    with tempfile.TemporaryDirectory(prefix="fpdb-party-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            _server(backend, Path(temporary), os.environ.get("FPDB_PARTY_2206_MYSQL_BINARY")) as params:
        config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            yield db
        finally:
            db.disconnect()


def import_file(config, db, path):
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path), "PartyPoker")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_PARTY_2206_ENGINES", "").split(","))])
def test_real_import_restart_duplicate_and_conflict(legacy_config, tmp_path, backend):
    from fpdb_3_legacy.Database import Database
    from tests.test_atomic_hand_admission_2166 import counts

    path = tmp_path / "party-synthetic.txt"
    path.write_text(history(), encoding="utf-8")
    conflict = tmp_path / "party-conflict.txt"
    conflict.write_text(history().replace("Small", "Other"), encoding="utf-8")
    invalid = tmp_path / "party-invalid.txt"
    invalid.write_text(history(explicit="Big posts big blind 1000.\n"), encoding="utf-8")

    def profits(db):
        cursor = db.get_cursor()
        cursor.execute("SELECT P.name, HP.totalProfit FROM HandsPlayers HP JOIN Players P ON P.id=HP.playerId")
        return dict(cursor.fetchall())

    expected = {"Button": -60000, "Small": -140000, "Big": 200000}
    with disposable_database(legacy_config, backend) as db:
        assert import_file(legacy_config, db, path)[:2] == (1, 0)
        db.commit()
        before = counts(db)
        assert before["Hands"] == 1
        assert profits(db) == expected
        fresh = Database(legacy_config)
        try:
            assert profits(fresh) == expected
            assert import_file(legacy_config, fresh, path)[:2] == (0, 1)
            assert counts(fresh) == before
            assert import_file(legacy_config, fresh, conflict)[0] == 0
            assert counts(fresh) == before
            assert import_file(legacy_config, fresh, invalid)[0] == 0
            assert counts(fresh) == before
            assert profits(fresh) == expected
        finally:
            fresh.disconnect()
