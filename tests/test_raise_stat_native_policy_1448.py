"""Verify native PLO4 sizing reaches raise statistics without certifying other rooms."""

from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.hand_provenance import SourceKind, SourceReason
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_raise_eligibility import _Config


HISTORY = """PokerStars Game #990000014480: Omaha Pot Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Raise rights' 3-max Seat #1 is the button
Seat 1: A ($20 in chips)
Seat 2: Hero ($20 in chips)
Seat 3: B ($20 in chips)
Hero: posts small blind $0.05
B: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Hero [As Ks 8c 7d]
A: raises $0.20 to $0.30
Hero: calls $0.25
B: calls $0.20
*** FLOP *** [2c 4d 9h]
Hero: bets $0.20
B: raises $0.40 to $0.60
A: raises $1.20 to $1.80
Hero: raises $3.60 to $5.40
B: folds
A: calls $3.60
Hero collected $11.70 from pot
*** SUMMARY ***
Total pot $11.70 | Rake $0
"""


@pytest.mark.parametrize("native", [True, False])
def test_raise_stats_use_only_verified_native_policy(native):
    parser = PokerStars(config=_Config())
    parser.obs = HISTORY
    parser.index = 0
    parser.readFile = lambda: True
    hand = parser.processHand(parser.allHandsAsList()[0])
    hand.source_provenance = replace(
        hand.source_provenance,
        room="PokerStars.COM",
        kind=SourceKind.NATIVE if native else SourceKind.CONVERTED,
        reason=SourceReason.DECLARED,
    )
    stats = DerivedStats()
    stats.getStats(hand)
    hero = stats.handsplayers["Hero"]
    assert (hero.get("street1_4BChance"), hero.get("street1_4BDone")) == (
        (True, True) if native else (None, None)
    )
    a = stats.handsplayers["A"]
    assert (a.get("street1_3BChance"), a.get("street1_3BDone")) == (
        (True, True) if native else (None, None)
    )


@pytest.mark.parametrize("native", [True, False])
def test_preflop_raise_stats_use_only_verified_native_policy(native):
    history = HISTORY.split("Hero: calls $0.25", 1)[0] + """Hero: raises $0.60 to $0.90
B: folds
A: raises $1.80 to $2.70
Hero: calls $1.80
Hero collected $5.50 from pot
*** SUMMARY ***
Total pot $5.50 | Rake $0
"""
    parser = PokerStars(config=_Config())
    parser.obs = history
    parser.index = 0
    parser.readFile = lambda: True
    hand = parser.processHand(parser.allHandsAsList()[0])
    hand.source_provenance = replace(
        hand.source_provenance, room="PokerStars.COM",
        kind=SourceKind.NATIVE if native else SourceKind.CONVERTED, reason=SourceReason.DECLARED,
    )
    stats = DerivedStats()
    stats.getStats(hand)
    hero = stats.handsplayers["Hero"]
    assert (hero.get("street0_3BChance"), hero.get("street0_3BDone")) == (
        (True, True) if native else (None, None)
    )


def test_native_policy_survives_import_and_cache_rebuild(tmp_path):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    path = tmp_path / "synthetic.txt"
    path.write_text(HISTORY, encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
        cursor = db.get_cursor()

        def verify():
            for table in ("HandsPlayers", "HudCache"):
                # Table names are fixed by the test.
                cursor.execute(  # nosemgrep  # nosec B608
                    f"SELECT t.street1_4BChance, t.street1_4BDone FROM {table} t "
                    "JOIN Players p ON p.id = t.playerId WHERE p.name = 'Hero'"
                )
                assert cursor.fetchall() == [(1, 1)]

        verify()
        db.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        importer.close()
        db.disconnect()
