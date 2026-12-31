"""Exercise admission on explicitly configured empty disposable SQL databases."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.Importer import Importer
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]


def _import(config, path, barrier=None):
    database = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = database
    try:
        assert importer.addImportFile(str(path))
        if barrier is not None:
            barrier.wait(timeout=30)
        return importer.runImport()
    finally:
        importer.close()


@pytest.mark.parametrize("backend", ["postgresql", "mariadb", "mysql84"])
def test_admission_concurrent_restart_conflict_and_rollback(tmp_path, backend, monkeypatch):
    # The helper verifies the engine, loopback address, dedicated database name
    # and empty catalog before the test creates any tables.
    config, database = open_disposable_server(tmp_path, backend, ROOT)
    try:
        database.recreate_tables()
        paths = [tmp_path / f"worker-{i}.txt" for i in range(2)]
        for path in paths:
            path.write_text(history("PokerStars", 1001))
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda path: _import(config, path, barrier)[:2], paths))
        assert sorted(results) == [(0, 1), (1, 0)]
        before = counts(database)
        assert before["Hands"] == 1
        assert before["Tourneys"] == before["TourneyTypes"] == before["TourneysPlayers"] == 0
        assert _import(config, paths[0])[:2] == (0, 1)
        assert counts(database) == before

        conflict = tmp_path / "conflict.txt"
        tournament_header = "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -"
        cash_header = "Hold'em No Limit ($0.05/$0.10 USD) -"
        conflict.write_text(history("PokerStars", 1001).replace("Aster", "OtherA").replace(cash_header, tournament_header))
        result = _import(config, conflict)
        assert result[0] == 0 and result[2] == 1
        after_conflict = counts(database)
        assert after_conflict == before
        assert after_conflict["Tourneys"] == before["Tourneys"]

        failure = tmp_path / "failure.txt"
        failure.write_text("\n".join(history("PokerStars", number).replace(cash_header, tournament_header)
                                      for number in (1002, 1003)))
        original = Hand.insertHands
        failed = []

        def fail_second(self, *args, **kwargs):
            if int(self.handid) == 1003:
                failed.append(True)
                raise RuntimeError("synthetic insertion failure")
            return original(self, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Hand, "insertHands", fail_second)
            assert _import(config, failure)[4] == 1
        assert failed
        after_failure = counts(database)
        assert after_failure == before
        assert after_failure["Tourneys"] == before["Tourneys"]
        assert _import(config, failure)[:2] == (2, 0)
        assert counts(database)["Hands"] == 3
    finally:
        try:
            database.drop_tables()
        finally:
            database.disconnect()


def test_identity_oracle_rejects_format_and_numeric_only_mutations():
    from types import SimpleNamespace

    from fpdb_3_legacy.hand_admission import classify_hands

    def hand(number, site):
        return SimpleNamespace(
            handid=number, siteId=site, publicDB=True, hero="A",
            players=[(1, "A"), (2, "B")], startTime="2026-01-01 12:00:00",
            gametype={"type": "ring", "base": "hold", "category": "holdem", "limitType": "nl",
                      "currency": "USD", "sb": "0.05", "bb": "0.10", "ante": 0, "mix": "none"},
        )

    def verify(classifier):
        hands = [hand(1001, 1), hand(1001, 2), hand(1002, 1), hand(1001, 1)]
        accepted, duplicates, conflicts = classifier(hands, [])
        assert len(accepted) == 3 and (duplicates, conflicts) == (1, 0)

    verify(classify_hands)

    def numeric_only(hands, rows):
        for item in hands:
            item.siteId = 1
        return classify_hands(hands, rows)

    def format_only(hands, rows):
        for item in hands:
            item.handid = 1001
        return classify_hands(hands, rows)

    for mutant in (numeric_only, format_only):
        with pytest.raises(AssertionError):
            verify(mutant)
