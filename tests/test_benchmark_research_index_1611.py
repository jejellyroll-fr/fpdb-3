"""Controls for the Research profiling workloads."""

from importlib import import_module
from pathlib import Path

from tools.benchmark_research_action_index import history, indexed, legacy, verify


def test_benchmark_import_never_starts_hud(tmp_path, monkeypatch):
    from tools.benchmark_wave9_draw_research import _database

    def forbidden_sender():
        raise AssertionError("Benchmark imports must not publish to the HUD")

    monkeypatch.setattr(import_module("fpdb_3_legacy.Importer"), "ZMQSender", forbidden_sender)
    db = _database(Path(__file__).resolve().parents[1], tmp_path / "isolated", 2)
    try:
        assert db.connection is not None
    finally:
        db.disconnect()


def test_multistreet_benchmark_compares_all_short_prefixes():
    rows = history(30, 4)
    verify(rows)
    assert [tuple(p) for p in indexed(rows)] == [tuple(p) for p in legacy(rows)]
    assert rows[-1]["actionNo"] != len(rows)


def test_persisted_benchmark_selects_declared_fixture(tmp_path):
    from fpdb_3_legacy.analytics_query import Query, run_decision_ids
    from tools.benchmark_wave9_draw_research import _database

    db = _database(Path(__file__).resolve().parents[1], tmp_path / "benchmark", 1)
    try:
        selected = run_decision_ids(db, Query(metric="opportunities", filters={"game": ["27_3draw"]}))
        assert len(selected) == 26
        assert len({hand for hand, _, _ in selected}) == 1
    finally:
        db.disconnect()


def test_pipeline_prepares_each_hand_once_and_preserves_transition_report(tmp_path, monkeypatch):
    from fpdb_3_legacy import research_draw_advantage as research
    from tools.benchmark_research_index_pipeline import profile
    from tools.benchmark_wave9_draw_research import _database

    db = _database(Path(__file__).resolve().parents[1], tmp_path / "pipeline", 2)
    prepare = research._prepare_draw_stats
    transition = research._transition_report
    calls = []

    def counted(hand):
        calls.append(hand.handid)
        return prepare(hand)

    def legacy_transition(hand_key, hand, *args, **kwargs):
        prepare(hand)
        return transition(hand_key, hand, *args, **kwargs)

    try:
        monkeypatch.setattr(research, "_prepare_draw_stats", counted)
        current = profile(db, runs=1)
        assert len(calls) == 4  # One preparation per hand in each of two passes.
        assert current["counts"]["indexes"] == 2
        assert current["coverage"]["decision_contexts"] == 14
        monkeypatch.setattr(research, "_transition_report", legacy_transition)
        legacy = profile(db, runs=1)
        assert current["report_sha256"] == legacy["report_sha256"]
        assert legacy["counts"]["normalizations"] == current["counts"]["normalizations"] + 2
    finally:
        db.disconnect()
