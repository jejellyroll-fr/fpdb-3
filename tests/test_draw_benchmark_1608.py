"""Smoke and mutation controls for the isolated Draw benchmark."""

from dataclasses import replace
from pathlib import Path

import pytest

from tools.benchmark_draw_stream import (
    disk_capacity,
    import_population,
    isolated_rss,
    measure,
    open_existing_population,
    population_batches,
    reference_details,
    remove_draw_evidence,
    report_digest,
    verify_persisted_identity,
)
from tools.draw_benchmark_population import generate_population, manifest_digest

ROOT = Path(__file__).resolve().parents[1]


def test_persisted_identity_rejects_changed_or_missing_hands(tmp_path):
    db, _ = import_population(tmp_path / "identity", 3, 920)
    try:
        assert verify_persisted_identity(db, 0, 3)["hands"] == 3
        db.connection.execute("UPDATE Hands SET siteHandNo = '98000000009' WHERE siteHandNo = '98000000001'")
        with pytest.raises(RuntimeError, match="identities differ"):
            verify_persisted_identity(db, 0, 3)
        db.connection.execute("DELETE FROM Hands WHERE siteHandNo = '98000000009'")
        with pytest.raises(RuntimeError, match="identities differ"):
            verify_persisted_identity(db, 0, 3)
    finally:
        db.disconnect()


def test_synthetic_population_is_selected_and_analyzed(tmp_path):
    db, _ = import_population(tmp_path / "resolved", 8, 920)
    try:
        rows = db.connection.execute("SELECT sourceResolved, sourceProvenance FROM Hands").fetchall()
        import json

        assert len(rows) == 8
        assert all(resolved == 1 and json.loads(provenance)["producer"] == "synthetic-draw-benchmark"
                   for resolved, provenance in rows)
        bounded = measure(db, "bounded", "automatic")
        reference = measure(db, "materialized", "automatic")
        assert bounded["coverage"] == reference["coverage"]
        assert bounded["coverage"]["selected_hands"] == 8
        assert bounded["coverage"]["selected_action_ids"] > 8
        assert bounded["coverage"]["decision_contexts"] > 8
        assert bounded["digest"] == reference["digest"]
    finally:
        db.disconnect()


def test_identity_preserves_stored_text():
    from tools.draw_benchmark_population import identity_digest

    assert identity_digest(["098000000001"]) != identity_digest(["98000000001"])


def test_nested_stage_times_are_exclusive_even_on_failure():
    from tools.benchmark_draw_stream import _ExclusiveStages

    ticks = iter((0, 1, 3, 5))
    stages = _ExclusiveStages(clock=lambda: next(ticks))
    with stages.stage("hand"), pytest.raises(ValueError), stages.stage("sql"):
        raise ValueError("failed read")
    assert stages.elapsed == {"hand": 3, "sql": 2}
    assert not stages.stack


def test_stage_profile_measures_sql_without_changing_report(tmp_path, monkeypatch):
    from fpdb_3_legacy.database_queries import DatabaseQueriesMixin
    from tools.benchmark_draw_stream import _TimedConnection, measure_stages

    db, _ = import_population(tmp_path / "stages", 3, 920)
    try:
        before = measure(db, "bounded", "automatic")["digest"]
        db._gameinfo_cache.clear()
        gameinfo = DatabaseQueriesMixin.get_gameinfo_from_hid
        direct_reads = []

        def checked_gameinfo(database, hand_id):
            assert isinstance(database.connection, _TimedConnection)
            direct_reads.append(hand_id)
            return gameinfo(database, hand_id)

        monkeypatch.setattr(DatabaseQueriesMixin, "get_gameinfo_from_hid", checked_gameinfo)
        stages = measure_stages(db)
        assert direct_reads
        assert set(stages) == {
            "selection", "sql_and_transfer", "hand_construction", "decision_context",
            "aggregation_and_spooling", "enumeration_and_serialization",
        }
        assert all(value >= 0 for value in stages.values())
        assert stages["sql_and_transfer"] > 0 and stages["hand_construction"] > 0
        monkeypatch.setattr(DatabaseQueriesMixin, "get_gameinfo_from_hid", gameinfo)
        assert measure(db, "bounded", "automatic")["digest"] == before
    finally:
        db.disconnect()


def test_empty_population_identity(tmp_path):
    db, _ = import_population(tmp_path / "empty", 0, 920)
    try:
        assert verify_persisted_identity(db, 0, 0)["hands"] == 0
    finally:
        db.disconnect()


def test_batched_import_preserves_population_and_report(tmp_path):
    full, manifest = import_population(tmp_path / "full", 7, 920)
    batched, batched_manifest = import_population(tmp_path / "batched", 7, 920, import_batch_size=3)
    try:
        assert batched_manifest == manifest
        assert measure(full, "bounded", "automatic")["digest"] == measure(batched, "bounded", "automatic")["digest"]
        assert not list((tmp_path / "batched").glob("import-batch-*.txt"))
    finally:
        full.disconnect()
        batched.disconnect()


def test_population_batches_clean_up_on_early_close(tmp_path):
    history = tmp_path / "history.txt"
    generate_population(ROOT, history, 4, 920, start=10)
    batches = population_batches(history, 2)
    path, count = next(batches)
    assert count == 2 and path.exists()
    batches.close()
    assert not path.exists()
    with pytest.raises(ValueError, match="positive"):
        next(population_batches(history, 0))


def test_batch_import_closes_constructor_connections(tmp_path, monkeypatch):
    import fpdb_3_legacy.Importer as importer_module

    original = importer_module.Importer
    closed = []

    class TrackedImporter(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            connection = self.database.close_connection

            def close_connection():
                closed.append(True)
                connection()

            self.database.close_connection = close_connection

    monkeypatch.setattr(importer_module, "Importer", TrackedImporter)
    db, _ = import_population(tmp_path / "batched", 5, 920, import_batch_size=2)
    try:
        assert len(closed) == 3
    finally:
        db.disconnect()


def test_isolated_rss_reopens_the_same_population(tmp_path):
    folder = tmp_path / "db"
    db, _ = import_population(folder, 3, 920)
    try:
        expected = measure(db, "bounded", "automatic", filters={"draw_number": [1, 1]})["digest"]
        sample = isolated_rss(folder, "bounded", "automatic", {"draw_number": [1, 1]})
        assert sample["digest"] == expected
        assert sample["peak_rss_bytes"] is None or sample["peak_rss_bytes"] > 0
        with pytest.raises(ValueError, match="missing"):
            open_existing_population(tmp_path / "missing")
    finally:
        db.disconnect()


def test_isolated_rss_rejects_different_evidence(tmp_path, monkeypatch):
    from tools import benchmark_draw_stream as benchmark

    monkeypatch.setattr(benchmark, "isolated_rss", lambda *_: {"digest": "changed", "peak_rss_bytes": 1})
    with pytest.raises(RuntimeError, match="digest differs"):
        benchmark.collect_isolated_rss(tmp_path, [("bounded", "automatic")], {}, {"expected"})


def test_linux_isolated_rss_uses_current_address_space(monkeypatch):
    from tools import benchmark_draw_stream as benchmark

    monkeypatch.setattr(benchmark.sys, "platform", "linux")
    monkeypatch.setattr(Path, "read_text", lambda *args, **kwargs: "VmHWM:\t123 kB\n")
    assert benchmark.isolated_process_peak_rss() == 123 * 1024


def test_disk_capacity_respects_free_space_and_budget():
    planned = disk_capacity([10000, 100000], 10 ** 12, 30000)
    assert planned["estimated_bytes"] == 64 * 1024 ** 2 + 110000 * 256 * 1024
    assert planned["within_free_space"] and planned["within_budget"]
    assert not disk_capacity([100000], 1)["within_free_space"]
    assert not disk_capacity([100000], 10 ** 12, 100)["within_budget"]


def test_population_is_reproducible_and_diverse(tmp_path):
    a = generate_population(ROOT, tmp_path / "a.txt", 40, 920)
    b = generate_population(ROOT, tmp_path / "b.txt", 40, 920)
    other = generate_population(ROOT, tmp_path / "c.txt", 40, 921)
    assert a == b and manifest_digest(a) == manifest_digest(b)
    assert (tmp_path / "a.txt").read_bytes() == (tmp_path / "b.txt").read_bytes()
    assert a["sha256"] != other["sha256"]
    assert set(a["distribution"]["variant"]) == {"fivedraw", "badugi", "27_3draw"}
    assert len(a["distribution"]["seats"]) == 3 and a["all_in_hands"] > 0


def test_synthetic_badugi_has_conserved_pot_and_sufficient_stacks(tmp_path, legacy_config):
    import re
    from decimal import Decimal

    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    history = tmp_path / "population.txt"
    manifest = generate_population(ROOT, history, 40, 920)
    blocks = re.split(r"(?m)(?=^PokerStars (?:Hand|Game) #)", history.read_text())
    badugi = next(block for block in blocks if "Badugi Limit" in block)
    path = tmp_path / "badugi.txt"
    path.write_text(badugi)
    (hand,) = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert manifest["distribution"]["variant"]["badugi"] > 0
    assert hand.totalpot == hand.totalcollected == Decimal(4500)
    assert sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) == Decimal(4500)
    assert badugi.count("(5000 in chips)") == 4
    assert all(stack >= 0 for stack in hand.stacks.values())


def test_persisted_modes_and_digest_mutations(tmp_path):
    db, _ = import_population(tmp_path / "db", 8, 920)
    try:
        results = [measure(db, mode, loader) for mode in ("materialized", "bounded")
                   for loader in ("individual", "automatic")]
        assert len({result["digest"] for result in results}) == 1
        from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research

        report = run_draw_advantage_research(db, {})
        original = report_digest(report, lambda kind: reference_details(report, kind))

        def dropped(kind):
            rows = reference_details(report, kind)
            if kind == "pairs":
                next(rows, None)
            yield from rows

        def duplicated(kind):
            for index, row in enumerate(reference_details(report, kind)):
                yield row
                if kind == "pairs" and index == 0:
                    yield row

        def dropped_opening(kind):
            rows = reference_details(report, kind)
            if kind == "multiway_opening":
                assert next(rows, None) is not None
            yield from rows

        assert report_digest(report, dropped) != original
        assert report_digest(report, duplicated) != original
        assert report_digest(report, dropped_opening) != original
        changed = replace(report, coverage=dict(report.coverage) | {"synthetic_mutation": 1})
        assert report_digest(changed, lambda kind: reference_details(report, kind)) != original
    finally:
        db.disconnect()


def test_missing_evidence_and_selective_filters(tmp_path):
    db, _ = import_population(tmp_path / "db", 40, 920)
    try:
        assert remove_draw_evidence(db) > 0
        filters = {"player": ["Draw0"], "draw_number": [1, 1]}
        full = measure(db, "materialized", "automatic", filters=filters)
        bounded = measure(db, "bounded", "automatic", filters=filters)
        assert full["digest"] == bounded["digest"]
    finally:
        db.disconnect()


def test_select_latency_is_counted_without_changing_evidence(tmp_path, monkeypatch):
    from tools import benchmark_draw_stream as benchmark

    db, _ = import_population(tmp_path / "db", 4, 920)
    delays = []
    monkeypatch.setattr(benchmark.time, "sleep", delays.append)
    try:
        baseline = measure(db, "bounded", "automatic")
        assert not delays
        delayed = measure(db, "bounded", "automatic", select_latency_ms=0.5)
        assert delayed["digest"] == baseline["digest"]
        assert len(delays) == delayed["statements"]["SELECT"]
        assert all(delay == 0.0005 for delay in delays)
        assert delayed["injected_delay_ms"] == len(delays) * 0.5
    finally:
        db.disconnect()


@pytest.mark.parametrize("latency", [-1, float("nan"), float("inf"), 101, 1e300])
def test_invalid_select_latency_is_rejected_before_measurement(latency):
    with pytest.raises(ValueError, match="SELECT latency"):
        measure(None, "bounded", "automatic", select_latency_ms=latency)
