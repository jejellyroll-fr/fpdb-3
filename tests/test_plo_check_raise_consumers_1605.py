"""Exercise explicitly authorized synthetic PLO4 rules through real consumers."""

from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.raise_eligibility import PotLimitPolicy
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_wave2_check_raise import _check_raise_hand

POLICY = PotLimitPolicy("synthetic-standard-pot", "1", "labelled synthetic fixture")


@pytest.mark.parametrize("street", [1, 2, 3])
@pytest.mark.parametrize("branch,expected", [
    ("fold", (0, 0)),
    ("call", (1, 0)),
    ("raise", (1, 1)),
    ("all-in-call", (0, 0)),
    ("intervening-raise", (0, 0)),
])
def test_explicit_synthetic_plo_policy_persists_to_consumers(tmp_path, monkeypatch, street, branch, expected):
    original = DerivedStats.calcCheckCallRaise

    def calculate_with_fixture_policy(self, hand):
        # This test explicitly authorizes only its invented PLO4 rules.
        return original(self, hand, pot_limit_policy=POLICY)

    monkeypatch.setattr(DerivedStats, "calcCheckCallRaise", calculate_with_fixture_policy)
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    path = tmp_path / "synthetic.txt"
    path.write_text(_check_raise_hand(street, branch, "Omaha Pot Limit"), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
        cursor = db.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        hand_id = cursor.fetchone()[0]
        cursor.execute("SELECT id FROM Players WHERE name = ?", ("Hero",))
        hero_id = cursor.fetchone()[0]

        def verify():
            for table, condition, values in (
                ("HandsPlayers", "handId = ? AND playerId = ?", (hand_id, hero_id)),
                ("HudCache", "playerId = ?", (hero_id,)),
            ):
                # Identifiers come only from the fixed fixture streets and table tuples.
                cursor.execute(  # nosemgrep  # nosec B608
                    f"SELECT street{street}CheckRaiseChanceV2, street{street}CheckRaiseDoneV2 "
                    f"FROM {table} WHERE {condition}", values,
                )
                assert cursor.fetchone() == expected
            hud = db.get_stats_from_hand(hand_id)
            assert (hud[hero_id][f"ccr_opp_{street}"], hud[hero_id][f"cr_{street}"]) == expected
            query = Query(metric="opportunities", filters={"street": ("flop", "turn", "river")[street - 1],
                          "situation": "check_raise"}, group_by=("player",))
            counts = {row.group["player"]: row.opportunities for row in run_query(db, query).rows}
            # Research reports observed raises independently of the legal V2 pair.
            assert counts.get("Hero", 0) == int(branch == "raise")

        verify()
        db.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        importer.close()
        db.disconnect()
