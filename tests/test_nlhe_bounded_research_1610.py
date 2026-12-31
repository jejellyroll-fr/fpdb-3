"""Bounded NLHE explanations preserve the source-bound individual ledger."""

import json
import os
import platform
import re
import time
import tracemalloc
from pathlib import Path

import pytest

from fpdb_3_legacy.research_decision_explanations import (
    OPENER_FOLD_TO_THREE_BET,
    OPENER_FOUR_BET,
    ExplanationHandle,
)
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.test_wave3_preflop_decisions import FIXTURES

ROOT = Path(__file__).parent / "fixtures" / "hands" / "pokerstars"
SOURCES = tuple(FIXTURES / f"990000000{number:02}.txt" for number in (5, 7, 11))


def _populate(importer, tmp_path, count=85):
    sources = [path.read_text(encoding="utf-8").strip() for path in SOURCES]
    sources.append((ROOT / "review/plo_bu_unopened_6max.txt").read_text(encoding="utf-8").strip())
    hands = [re.sub(r"(?<=#)\d+", str(98_400_000_000 + i), sources[i % len(sources)], count=1)
             for i in range(count)]
    path = tmp_path / "nlhe-interleaved.txt"
    path.write_text("\n\n".join(hands) + "\n", encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == count


def _ledger(handle):
    rows = handle.page(0, 500)
    for row in rows:
        if row["reference"]:
            row["reference"].pop("snapshot")
    return rows


def _compare(db, metric, **kwargs):
    batch = ExplanationHandle(db, {}, metric, **kwargs)
    individual = ExplanationHandle(db, {}, metric, use_batch=False, **kwargs)
    try:
        assert batch.counts == individual.counts
        assert (batch.hands, batch.candidates, batch.numerator, batch.rate) == (
            individual.hands, individual.candidates, individual.numerator, individual.rate
        )
        assert _ledger(batch) == _ledger(individual)
        assert not individual.read_diagnostics
        return batch.read_diagnostics, batch.candidates
    finally:
        batch.close()
        individual.close()


@pytest.mark.parametrize("metric", [OPENER_FOUR_BET, OPENER_FOLD_TO_THREE_BET])
def test_explanations_match_individual(importer, fresh_db, tmp_path, metric):
    _populate(importer, tmp_path)
    diagnostics, candidates = _compare(fresh_db, metric, batch_size=40)
    assert candidates > 0
    assert diagnostics["batch_queries"]["handActions"] >= 1
    assert not diagnostics["fallbacks"]


def test_small_pages_use_individual(importer, fresh_db, tmp_path):
    _populate(importer, tmp_path, count=8)
    diagnostics, candidates = _compare(fresh_db, OPENER_FOUR_BET, batch_size=2)
    assert candidates and not diagnostics


def test_failed_batch_read_preserves_explanations(importer, fresh_db, tmp_path, monkeypatch):
    from fpdb_3_legacy.research_hand_batch import _BatchDatabase

    _populate(importer, tmp_path)
    original = _BatchDatabase._query

    def fail_actions(batch, key):
        if key == "handActions":
            raise ValueError("synthetic failure")
        return original(batch, key)

    monkeypatch.setattr(_BatchDatabase, "_query", fail_actions)
    diagnostics, candidates = _compare(fresh_db, OPENER_FOLD_TO_THREE_BET)
    assert candidates
    assert diagnostics["fallbacks"] == [
        {"operation": "handActions", "reason": "ValueError", "count": 64}
    ]


def test_labelled_no_responder_and_short_raise(importer, fresh_db, tmp_path):
    from tests.test_raise_eligibility import _no_responder_hand_text

    _populate(importer, tmp_path, count=40)
    path = tmp_path / "no-responder.txt"
    path.write_text(_no_responder_hand_text().replace("99000000001", "98499999999"), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    handle = ExplanationHandle(fresh_db, {}, OPENER_FOUR_BET)
    try:
        rows = handle.page(0, 500)
        assert all(not row["reference"] or row["reference"]["site_hand"] != "98499999999" for row in rows)
        short = [row for row in rows if row["reference"] and row["reference"]["site_hand"] in {
            str(98_400_000_000 + i) for i in range(1, 40, 4)
        }]
        assert short and all(row["observed"] == "folds" for row in short)
        assert all(row["can_raise"] is False for row in short)
    finally:
        handle.close()


def test_interleaved_families_across_lots_and_restart(importer, fresh_db, tmp_path):
    from fpdb_3_legacy.draw_decision_reference import persisted_identities
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_hand_batch import BatchHandLoader

    paths = ("stud/7stud.txt", "draw/triple_draw.txt", "review/plo_3bet_6max.txt",
             "review/nl_3bet_6max.txt", "stud/razz.txt")
    sources = [(ROOT / path).read_text(encoding="utf-8").strip() for path in paths]
    hands = [re.sub(r"(?<=#)\d+", str(98_500_000_000 + i), sources[i % len(sources)], count=1)
             for i in range(85)]
    path = tmp_path / "mixed-families.txt"
    path.write_text("\n\n".join(hands) + "\n", encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == len(hands)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    ids = tuple(row[0] for row in cursor.fetchall())

    def compare():
        loader = BatchHandLoader(fresh_db, ids, batch_size=40)
        contexts = []
        for hid in ids:
            actual = loader(hid)
            expected = hand_factory(hid, fresh_db.config, fresh_db)
            assert actual.gametype == expected.gametype
            assert actual.actions == expected.actions
            assert actual.holecards == expected.holecards
            assert actual.board == expected.board
            assert persisted_identities(actual) == persisted_identities(expected)
            contexts.append((actual.gametype["category"], repr(actual.holecards)))
        assert loader.read_counts["handActions"] == 3
        assert not loader.fallback_counts
        return contexts

    before = compare()
    cursor.execute("UPDATE HandsPlayers SET card1 = 0 WHERE handId = ?", (ids[0],))
    fresh_db.connection.commit()
    after = compare()
    assert before[0] != after[0] and before[1:] == after[1:]


def check_nlhe_server(db, importer, tmp_path):
    """Run after other disposable-server checks."""
    _populate(importer, tmp_path, count=56)
    diagnostics, candidates = _compare(db, OPENER_FOLD_TO_THREE_BET)
    assert candidates and diagnostics["batch_queries"]["handActions"] >= 1


@pytest.mark.skipif(not os.environ.get("FPDB_NLHE_BATCH_BENCHMARK"), reason="opt-in timing run")
def test_nlhe_batch_benchmark(importer, fresh_db, tmp_path):
    _populate(importer, tmp_path, count=172)
    results = {}
    baseline = None
    for mode in ("individual", "batch"):
        tracemalloc.start()
        start = time.perf_counter()
        handle = ExplanationHandle(fresh_db, {}, OPENER_FOLD_TO_THREE_BET, use_batch=mode == "batch")
        elapsed = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        try:
            ledger = _ledger(handle)
            if baseline is None:
                baseline = ledger
            else:
                assert ledger == baseline
            results[mode] = {"seconds": round(elapsed, 3), "python_peak_bytes": peak,
                             "read_diagnostics": handle.read_diagnostics}
        finally:
            handle.close()
    print("NLHE_BATCH_BENCHMARK " + json.dumps({"hands": 172, "backend": "sqlite",
          "python": platform.python_version(), "os": platform.platform(), "tracemalloc": True,
          "results": results}, sort_keys=True))


def test_legacy_splash_read_keeps_callers_savepoint(importer, fresh_db, tmp_path):
    _populate(importer, tmp_path, count=8)
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SAVEPOINT caller_pending")
        cursor.execute("ALTER TABLE HandsPlayers RENAME COLUMN splashWinnings TO legacySplash")
        cursor.execute("UPDATE Hands SET tableName = ? WHERE id = (SELECT MIN(id) FROM Hands)", ("pending",))
        handle = ExplanationHandle(fresh_db, {}, OPENER_FOUR_BET, use_batch=False)
        try:
            assert handle.candidates > 0
            cursor.execute("SELECT COUNT(*) FROM Hands WHERE tableName = ?", ("pending",))
            assert cursor.fetchone()[0] == 1
        finally:
            handle.close()
        cursor.execute("ROLLBACK TO SAVEPOINT caller_pending")
        cursor.execute("RELEASE SAVEPOINT caller_pending")
    finally:
        cursor.close()
