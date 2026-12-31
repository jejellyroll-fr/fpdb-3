"""Synthetic evidence for ordered, unmarked KingsClub Archie draws."""

import os
import tempfile
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub


def history():
    return """#90002213: Limit Archie - 5/10
2026-01-01 12:00:00
Table 'Sample' Seat 1 is the button
Seat 1: Alpha ($100.00)
Seat 2: Beta ($100.00)
Alpha: posts the small blind 5
Beta: posts the big blind 10
Dealt to Alpha: [As 2d 4h 9h Ts]
Dealt to Beta: [X X X X X]
Alpha raises to 20
Beta calls 20
Alpha discards [9h Ts] draws [5s 7c]
Beta stands pat
Beta checks
Alpha bets 10
Beta calls 10
Alpha stands pat
Beta draws 1
Beta checks
Alpha bets 20
Beta calls 20
Alpha draws 1
Beta stands pat
Beta checks
Alpha checks
Alpha shows [As 2d 4h 5s 6c]
Beta shows [Kh Kd Qd 7h 6h]
*** SUMMARY ***
Seat 1: Alpha
Seat 2: Beta
Rake 1
Alpha wins (49) from pot (low)
Beta wins (50) from pot (high)
"""


def parse(config, source):
    return KingsClub(config=config, in_path="synthetic.txt", autostart=False).processHand(source)


def test_archie_preserves_each_draw_and_award(legacy_config):
    from fpdb_3_legacy.Card import games

    assert games["archie"][1] is None
    hand = parse(legacy_config, history())
    assert hand.gametype["category"] == "archie"
    assert hand.holecards["DEAL"]["Alpha"][1] == ["As", "2d", "4h", "9h", "Ts"]
    assert hand.holecards["DEAL"]["Beta"][1] == ["0x"] * 5
    assert hand.holecards["DRAWONE"]["Alpha"] == [["5s", "7c"], ["As", "2d", "4h"]]
    assert [a[1] for a in hand.actions["DRAWONE"] if a[1] in ("discards", "stands pat")] == [
        "discards", "stands pat",
    ]
    assert [a[1] for a in hand.actions["DRAWTWO"] if a[1] in ("discards", "stands pat")] == [
        "stands pat", "discards",
    ]
    assert [a[1] for a in hand.actions["DRAWTHREE"] if a[1] in ("discards", "stands pat")] == [
        "discards", "stands pat",
    ]
    assert (hand.totalpot, hand.rake) == (Decimal(100), Decimal(1))
    assert dict(hand.collectees) == {"Alpha": Decimal(49), "Beta": Decimal(50)}


@pytest.mark.parametrize(("before", "after"), [
    ("Beta stands pat\nBeta checks", "Beta checks"),
    ("Beta draws 1", "Beta draws 6"),
    ("Alpha draws 1\nBeta stands pat", "Alpha draws 1"),
    ("Alpha stands pat\nBeta draws 1", "Beta draws 1\nAlpha stands pat"),
])
def test_incomplete_or_ambiguous_draws_are_refused(legacy_config, before, after):
    with pytest.raises(FpdbHandPartial):
        parse(legacy_config, history().replace(before, after, 1))


def test_no_betting_between_complete_draws(legacy_config):
    source = history().replace("Beta checks\nAlpha bets 10\nBeta calls 10\n", "")
    source = source.replace("Beta checks\nAlpha bets 20\nBeta calls 20\n", "")
    source = source.replace("Rake 1", "Rake 2").replace("(49)", "(19)").replace("(50)", "(19)")
    hand = parse(legacy_config, source)
    assert (hand.totalpot, hand.rake) == (Decimal(40), Decimal(2))
    assert dict(hand.collectees) == {"Alpha": Decimal(19), "Beta": Decimal(19)}


def test_archie_pat_preserves_known_cards_for_next_exchange(legacy_config):
    source = history().replace("Alpha draws 1", "Alpha discards [7c] draws [6c]")
    hand = parse(legacy_config, source)
    assert set(hand.join_holecards("Alpha", asList=True, street="DRAWTWO")) == {"As", "2d", "4h", "5s", "7c"}
    assert set(hand.join_holecards("Alpha", asList=True, street="DRAWTHREE")) == {"As", "2d", "4h", "5s", "6c"}


def test_archie_rejects_mismatched_replacements(legacy_config):
    source = history().replace("draws [5s 7c]", "draws [5s 7c 8c]")
    with pytest.raises(FpdbHandPartial, match="replacement count"):
        parse(legacy_config, source)


def test_all_in_and_folded_seat_do_not_create_extra_draws(legacy_config):
    source = history().replace("Alpha ($100.00)", "Alpha ($20.00)").replace("Beta ($100.00)", "Beta ($20.00)")
    source = source.replace("Seat 2: Beta ($20.00)", "Seat 2: Beta ($20.00)\nSeat 3: Gamma ($100.00)")
    source = source.replace("Beta calls 20\n", "Beta calls 20\nGamma folds\n", 1)
    source = source.replace("Beta checks\nAlpha bets 10\nBeta calls 10\n", "")
    source = source.replace("Beta checks\nAlpha bets 20\nBeta calls 20\n", "")
    source = source.replace("Rake 1", "Rake 2").replace("(49)", "(19)").replace("(50)", "(19)")
    hand = parse(legacy_config, source)
    assert (hand.totalpot, hand.rake) == (Decimal(40), Decimal(2))
    assert all(not any(a[0] == "Gamma" for a in hand.actions[s]) for s in ("DRAWONE", "DRAWTWO", "DRAWTHREE"))


def test_swapped_half_pot_mutation_is_detected(legacy_config, monkeypatch):
    original = KingsClub.readCollectPot

    def swapped(self, hand):
        original(self, hand)
        hand.collectees["Alpha"], hand.collectees["Beta"] = hand.collectees["Beta"], hand.collectees["Alpha"]

    monkeypatch.setattr(KingsClub, "readCollectPot", swapped)
    hand = parse(legacy_config, history())
    with pytest.raises(AssertionError):
        assert dict(hand.collectees) == {"Alpha": Decimal(49), "Beta": Decimal(50)}


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_ARCHIE_2213_ENGINES", "").split(","))])
def archie_db(request, legacy_config):
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-archie-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def test_archie_import_restart_retry_conflict(archie_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Hand import hand_factory
    from tests.test_atomic_hand_admission_2166 import counts

    def import_text(db, name, source):
        path = tmp_path / name
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = db
        try:
            assert importer.addImportFile(str(path), "KingsClub")
            return importer.runImport()
        finally:
            importer.database = None
            importer.close()

    assert import_text(archie_db, "first.txt", history())[:2] == (1, 0)
    archie_db.commit()
    before = counts(archie_db)
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        cursor.execute("SELECT id, finalPot FROM Hands")
        hand_id, pot = cursor.fetchone()
        assert pot == 10000
        cursor.execute("SELECT p.name, hp.winnings, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId")
        assert {name: (won, profit) for name, won, profit in cursor.fetchall()} == {
            "Alpha": (4900, -100), "Beta": (5000, 0),
        }
        cursor.close()
        restored = hand_factory(hand_id, legacy_config, fresh)
        assert restored is not None and restored.gametype["category"] == "archie"
        assert import_text(fresh, "retry.txt", history())[:2] == (0, 1)
        assert counts(fresh) == before
        changed = history().replace("Seat 1: Alpha ($100.00)", "Seat 1: Alpha ($101.00)")
        assert import_text(fresh, "conflict.txt", changed)[:3] == (0, 0, 1)
        assert counts(fresh) == before
    finally:
        fresh.disconnect()
