"""Synthetic six-card KingsClub Omaha Hi-Lo settlement and persistence."""

import os
import tempfile
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub


def history(game="Omaha Hi-Lo 6 Card", *, case="split"):
    board = "3c 4d 8h" if case != "no_low" else "Qc 4d 8h"
    alpha = "Qs Qh Jh Ts 9c 9d" if case == "scoop" else "As 2d Jh Ts 9c 9d"
    beta = "Ah 2c Kh Ks 7s 7d" if case == "tied_low" else "Ac 5d Kh Ks 7s 7d"
    awards = {
        "split": "Alpha wins (19) from pot (low)\nBeta wins (20) from pot (high)",
        "scoop": "Beta wins (39) from pot",
        "no_low": "Beta wins (39) from pot",
        "tied_low": "Alpha wins (10) from pot (low)\nBeta wins (9) from pot (low)\nBeta wins (20) from pot (high)",
    }[case]
    return f"""#90002212: Pot Limit {game} - 5/10
2026-01-01 12:00:00
Table 'Sample' Seat 1 is the button
Seat 1: Alpha ($100.00)
Seat 2: Beta ($100.00)
Alpha: posts the small blind 5
Beta: posts the big blind 10
Dealt to Alpha: [{alpha}]
Alpha raises to 20
Beta calls 20
*** FLOP *** [{board}]
Beta checks
Alpha checks
*** TURN *** [{board}] [Kc]
Beta checks
Alpha checks
*** RIVER *** [{board} Kc] [Jd]
Beta checks
Alpha checks
Alpha shows [{alpha}]
Beta shows [{beta}]
*** SUMMARY ***
Seat 1: Alpha
Seat 2: Beta
Rake 1
{awards}
"""


def parse(config, source):
    return KingsClub(config=config, in_path="synthetic.txt", autostart=False).processHand(source)


@pytest.mark.parametrize(("game", "category"), [
    ("Omaha", "omahahi"), ("Omaha 5 Card", "5_omahahi"),
    ("Omaha 6 Card", "6_omahahi"), ("Omaha Hi-Lo", "omahahilo"),
    ("Omaha Hi-Lo 6 Card", "6_omaha8"),
])
def test_game_labels_remain_distinct(legacy_config, game, category):
    parser = KingsClub(config=legacy_config, in_path="synthetic.txt", autostart=False)
    assert parser.determineGameType(history(game))["category"] == category


@pytest.mark.parametrize(("case", "awards"), [
    ("split", {"Alpha": 19, "Beta": 20}),
    ("scoop", {"Beta": 39}),
    ("no_low", {"Beta": 39}),
    ("tied_low", {"Alpha": 10, "Beta": 29}),
])
def test_six_card_split_awards_and_cards(legacy_config, case, awards):
    hand = parse(legacy_config, history(case=case))
    assert hand.gametype["category"] == "6_omaha8"
    assert hand.sitename == "KingsClub"
    expected_alpha = ["Qs", "Qh", "Jh", "Ts", "9c", "9d"] if case == "scoop" else ["As", "2d", "Jh", "Ts", "9c", "9d"]
    assert hand.holecards["PREFLOP"]["Alpha"][1] == expected_alpha
    assert len(hand.holecards["PREFLOP"]["Beta"][1]) == 6
    assert hand.board["TURN"] == ["Kc"] and hand.board["RIVER"] == ["Jd"]
    assert (hand.totalpot, hand.rake) == (Decimal(40), Decimal(1))
    assert dict(hand.collectees) == {name: Decimal(value) for name, value in awards.items()}
    assert [a[1] for a in hand.actions["PREFLOP"]] == ["raises", "calls"]


def test_six_card_side_pot_keeps_main_and_side_recipients(legacy_config):
    source = """#90002213: Pot Limit Omaha Hi-Lo 6 Card - 5/10
2026-01-01 12:00:00
Table 'Sample' Seat 3 is the button
Seat 1: Alpha ($100.00)
Seat 2: Beta ($100.00)
Seat 3: Gamma ($20.00)
Alpha: posts the small blind 5
Beta: posts the big blind 10
Dealt to Alpha: [As 6d Jh Ts 9c 9d]
Gamma raises to 20
Alpha raises to 40
Beta calls 40
*** FLOP *** [3c 4d 8h]
Alpha checks
Beta checks
*** TURN *** [3c 4d 8h] [Kc]
Alpha checks
Beta checks
*** RIVER *** [3c 4d 8h Kc] [Jd]
Alpha checks
Beta checks
Alpha shows [As 6d Jh Ts 9c 9d]
Beta shows [Ac 5d Kh Ks 7s 7d]
Gamma shows [Ad 2h Qs Qd 7c 6c]
*** SUMMARY ***
Seat 1: Alpha
Seat 2: Beta
Seat 3: Gamma
Rake 1
Beta wins (30) from pot (high)
Gamma wins (29) from pot (low)
Beta wins side pot 1 (40) from pot
"""
    hand = parse(legacy_config, source)
    assert (hand.totalpot, hand.rake) == (Decimal(100), Decimal(1))
    assert dict(hand.collectees) == {"Beta": Decimal(70), "Gamma": Decimal(29)}
    assert len(hand.holecards["PREFLOP"]["Gamma"][1]) == 6


@pytest.mark.parametrize("mutation", ["high_only", "drop_sixth"])
def test_category_and_card_oracles_kill_mutations(legacy_config, monkeypatch, mutation):
    if mutation == "high_only":
        monkeypatch.setitem(KingsClub.games, "Omaha Hi-Lo 6 Card", ("hold", "6_omahahi"))
    else:
        from fpdb_3_legacy.Hand import Hand

        original = Hand.addHoleCards

        def drop_sixth(self, *args, **kwargs):
            if len(kwargs.get("closed", [])) == 6:
                kwargs["closed"] = kwargs["closed"][:5]
            return original(self, *args, **kwargs)

        monkeypatch.setattr(Hand, "addHoleCards", drop_sixth)
    hand = parse(legacy_config, history())
    with pytest.raises(AssertionError):
        assert hand.gametype["category"] == "6_omaha8"
        assert len(hand.holecards["PREFLOP"]["Alpha"][1]) == 6


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_KINGS_2212_ENGINES", "").split(","))])
def kings_db(request, legacy_config):
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-kings-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def test_real_import_split_retry_and_conflict(kings_db, legacy_config, tmp_path):
    from fpdb_3_legacy.analytics_query import Query, run_query
    from fpdb_3_legacy.Hand import hand_factory
    from tests.test_atomic_hand_admission_2166 import counts

    source = history(case="tied_low")

    def import_text(db, filename, text):
        path = tmp_path / filename
        path.write_text(text, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = db
        try:
            assert importer.addImportFile(str(path), "KingsClub")
            return importer.runImport()
        finally:
            importer.database = None
            importer.close()

    assert import_text(kings_db, "first.txt", source)[:2] == (1, 0)
    kings_db.commit()
    before = counts(kings_db)
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        cursor.execute("SELECT id, finalPot FROM Hands")
        hand_id, pot = cursor.fetchone()
        assert pot == 4000
        cursor.execute("SELECT p.name, hp.winnings, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId")
        assert {name: (won, profit) for name, won, profit in cursor.fetchall()} == {
            "Alpha": (1000, -1000), "Beta": (2900, 900),
        }
        cursor.close()
        restored = hand_factory(hand_id, legacy_config, fresh)
        assert restored is not None
        assert restored.gametype["category"] == "6_omaha8"
        assert restored.join_holecards("Alpha", asList=True)[:6] == ["As", "2d", "Jh", "Ts", "9c", "9d"]
        report = run_query(fresh, Query(metric="total_profit", group_by=("player",)))
        assert {row.group["player"]: row.value for row in report.rows} == {"Alpha": -1000, "Beta": 900}
        assert import_text(fresh, "retry.txt", source)[:2] == (0, 1)
        assert counts(fresh) == before
        conflict = source.replace("Seat 1: Alpha ($100.00)", "Seat 1: Alpha ($101.00)")
        assert import_text(fresh, "conflict.txt", conflict)[0] == 0
        assert counts(fresh) == before
    finally:
        fresh.disconnect()
