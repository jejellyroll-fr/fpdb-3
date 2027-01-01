"""The Draw transition report reuses the same strict pre-action situations."""

from pathlib import Path

from fpdb_3_legacy import research_draw_advantage as research
from tools.benchmark_research_index_pipeline import profile
from tools.benchmark_wave9_draw_research import _database


def test_reused_situations_preserve_complete_report_and_remove_one_normalization(tmp_path, monkeypatch):
    db = _database(Path(__file__).resolve().parents[1], tmp_path / "database", 3)
    try:
        # Warm database capability discovery before comparing statement counts.
        profile(db, runs=1)
        current = profile(db, runs=1)
        original = research.transition_inputs

        def previous_inputs(hand, players, actions, *, situations=None):
            _ = situations  # The previous implementation recomputed these.
            return original(hand, players, actions)

        monkeypatch.setattr(research, "transition_inputs", previous_inputs)
        previous = profile(db, runs=1)
        assert current["report_sha256"] == previous["report_sha256"]
        assert current["coverage"] == previous["coverage"]
        assert current["counts"]["indexes"] == previous["counts"]["indexes"] == 3
        assert current["counts"]["sql_SELECT"] == previous["counts"]["sql_SELECT"]
        assert current["counts"]["normalizations"] == 6
        assert previous["counts"]["normalizations"] == 9
    finally:
        db.disconnect()
