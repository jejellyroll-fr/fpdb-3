"""PLO4 Research selection parity with the individual hand factory."""

import json
import os
import platform
import re
import time
import tracemalloc
from pathlib import Path

import pytest

from fpdb_3_legacy.research_preflop_opportunities import (
    OpportunityScope,
    build_opportunities_export,
    select_opportunities,
)
from tests.helpers.declared_history import NATIVE_POKERSTARS

ROOT = Path(__file__).parent / "fixtures" / "hands" / "pokerstars"
SOURCES = (
    "review/plo_bu_unopened_6max.txt",
    "review/plo_bu_facing_limpers_6max.txt",
    "review/plo_bb_vs_bu_open_6max.txt",
    "holdem/run_it_twice.txt",
    "holdem/5card_omaha.txt",
    "review/nl_3bet_6max.txt",
)


def _populate(importer, db, tmp_path, sources=SOURCES, count=130):
    texts = [(ROOT / path).read_text(encoding="utf-8").strip() for path in sources]
    hands = [
        re.sub(r"(?<=#)\d+", str(98_300_000_000 + i), texts[i % len(texts)], count=1)
        for i in range(count)
    ]
    path = tmp_path / "plo-interleaved.txt"
    path.write_text("\n\n".join(hands) + "\n", encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == count
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return tuple(int(row[0]) for row in cursor.fetchall())


def test_plo4_selection_and_export_match_individual(importer, fresh_db, tmp_path):
    ids = _populate(importer, fresh_db, tmp_path)
    # Remove one stored hero card to exercise incomplete evidence.
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsPlayers SET card4 = 0 WHERE handId = ? "
        "AND playerId IN (SELECT id FROM Players WHERE name = ?)", (ids[0], "Hero"),
    )
    assert cursor.rowcount == 1
    fresh_db.connection.commit()
    batch = select_opportunities(fresh_db, {})
    individual = select_opportunities(fresh_db, {}, use_batch=False)
    assert batch == individual
    assert batch.decisions and batch.coverage.eligible_hands
    assert batch.read_diagnostics["batch_queries"]["handActions"] == 2
    fallbacks = batch.read_diagnostics["fallbacks"]
    assert {row["reason"] for row in fallbacks} >= {"unsupported_variant", "unsupported_table_size"}
    assert build_opportunities_export(fresh_db, {}).document == build_opportunities_export(
        fresh_db, {}, use_batch=False
    ).document


def test_custom_scope_keeps_individual_loading(importer, fresh_db, tmp_path):
    _populate(importer, fresh_db, tmp_path, sources=(SOURCES[0],), count=40)
    scope = OpportunityScope(game="PLO", table_size=6, game_type="tour")
    selection = select_opportunities(fresh_db, {}, scope=scope)
    assert not selection.read_diagnostics
    assert selection == select_opportunities(fresh_db, {}, scope=scope, use_batch=False)


def test_scope_read_failure_falls_back_once_per_lot(importer, fresh_db, tmp_path, monkeypatch):
    from fpdb_3_legacy.research_hand_batch import _BatchDatabase

    _populate(importer, fresh_db, tmp_path, sources=(SOURCES[0],), count=40)
    original = _BatchDatabase._query

    def fail_scope(batch, key):
        if key == "table_size":
            raise ValueError("synthetic scope failure")
        return original(batch, key)

    monkeypatch.setattr(_BatchDatabase, "_query", fail_scope)
    selected = select_opportunities(fresh_db, {})
    assert selected == select_opportunities(fresh_db, {}, use_batch=False)
    assert selected.read_diagnostics["fallbacks"] == [
        {"operation": "family", "reason": "scope_read_ValueError", "count": 40}
    ]


def test_six_player_double_board_preserves_one_preflop_sequence(importer, fresh_db, tmp_path):
    from fpdb_3_legacy import Card
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_hand_batch import BatchHandLoader

    ids = _populate(importer, fresh_db, tmp_path, sources=(SOURCES[0],), count=39)
    source = (ROOT / "holdem/run_it_twice.txt").read_text(encoding="utf-8")
    source = source.replace("#1000000001", "#98399999999")
    source = source.replace("Seat 1: Player1 ($400 in chips)", "Seat 1: Player1 ($36 in chips)")
    source = source.replace(
        "Seat 2: Player2 ($400 in chips)",
        "Seat 2: Player2 ($36 in chips)\n"
        + "\n".join(f"Seat {n}: Player{n} ($36 in chips)" for n in range(3, 7)),
    )
    source = source.replace("Player1: raises $8", "\n".join(
        f"Player{n}: folds" for n in range(3, 7)
    ) + "\nPlayer1: raises $8")
    source = source.replace("$388", "$24").replace("$400", "$36")
    source = source.replace("$399", "$35").replace("$800", "$72").replace("$798", "$70")
    path = tmp_path / "synthetic-six-max-run-twice.txt"
    path.write_text(source, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT MAX(id) FROM Hands")
    hand_id = cursor.fetchone()[0]
    # Supply the persisted runouts explicitly to isolate reconstruction from import.
    cursor.execute("DELETE FROM Boards WHERE handId = ?", (hand_id,))
    cursor.executemany(
        "INSERT INTO Boards (handId, boardId, boardcard1, boardcard2, boardcard3, boardcard4, boardcard5) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(hand_id, index, *(Card.encodeCard(card) for card in cards.split()))
         for index, cards in enumerate(("2h 3h 4h 5h 6h", "2c 3c 4c 5c 6c"), 1)],
    )
    cursor.execute("UPDATE Hands SET runItTwice = TRUE WHERE id = ?", (hand_id,))
    fresh_db.connection.commit()
    loader = BatchHandLoader(
        fresh_db, (*ids, hand_id), allowed_variants=frozenset({"omahahi"}),
        required_limit_type="pl", required_game_type="ring", required_table_size=6,
    )
    actual = loader(hand_id)
    expected = hand_factory(hand_id, fresh_db.config, fresh_db)
    assert actual.runItTimes == expected.runItTimes == 2
    assert actual.board == expected.board
    assert actual.actions["PREFLOP"] == expected.actions["PREFLOP"]
    assert len([a for a in actual.actions["PREFLOP"] if a[0] == "Player1" and a[1] == "raises"]) == 1
    assert not loader.fallback_counts
    assert select_opportunities(fresh_db, {}) == select_opportunities(fresh_db, {}, use_batch=False)


def check_plo4_server(db, importer, tmp_path):
    """Run after the other disposable-server checks."""
    _populate(importer, db, tmp_path, sources=(SOURCES[0], SOURCES[1]), count=40)
    batch = select_opportunities(db, {"game": ["omahahi"]})
    individual = select_opportunities(db, {"game": ["omahahi"]}, use_batch=False)
    assert batch == individual and batch.decisions
    assert batch.read_diagnostics["batch_queries"]["handActions"] == 1


@pytest.mark.skipif(not os.environ.get("FPDB_PLO_BATCH_BENCHMARK"), reason="opt-in timing run")
def test_plo4_batch_benchmark(importer, fresh_db, tmp_path):
    ids = _populate(importer, fresh_db, tmp_path, sources=SOURCES[:3])
    results = {}
    baseline = None
    for mode in ("individual", "batch"):
        tracemalloc.start()
        start = time.perf_counter()
        selection = select_opportunities(fresh_db, {}, use_batch=mode == "batch")
        elapsed = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        if baseline is None:
            baseline = selection
        else:
            assert selection == baseline
        results[mode] = {
            "seconds": round(elapsed, 3), "python_peak_bytes": peak,
            "read_diagnostics": selection.read_diagnostics,
        }
    print("PLO4_BATCH_BENCHMARK " + json.dumps({
        "hands": len(ids), "backend": "sqlite", "python": platform.python_version(),
        "os": platform.platform(), "tracemalloc": True, "results": results,
    }, sort_keys=True))
