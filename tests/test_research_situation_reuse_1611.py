"""The Draw transition report reuses the same strict pre-action situations."""

from pathlib import Path

from fpdb_3_legacy import player_situations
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
            return original(hand, players, actions, situations=player_situations.enumerate_situations(hand, players, actions))

        monkeypatch.setattr(research, "transition_inputs", previous_inputs)
        previous = profile(db, runs=1)
        assert current["report_sha256"] == previous["report_sha256"]
        assert current["decision_keys_sha256"] == previous["decision_keys_sha256"]
        assert current["rates_sha256"] == previous["rates_sha256"]
        assert current["coverage"] == previous["coverage"]
        hands = current["coverage"]["loaded_hands"]
        assert hands == 3
        current_counts, previous_counts = current["counts"], previous["counts"]
        assert current_counts["indexes"] == previous_counts["indexes"] == hands
        # Loading provenance legitimately adds one SELECT per hand. Compare
        # statements by shape so a future loader change can be reviewed
        # without freezing the total at an old schema's query count.
        assert current_counts["sql_SELECT"] == previous_counts["sql_SELECT"] > 0
        assert current["select_shapes"] == previous["select_shapes"]
        assert sum(current["select_shapes"].values()) == current_counts["sql_SELECT"]
        # In this corpus each loader query occurs at most once per hand.
        # An action-level query repeated across the seven decisions fails.
        assert max(current["select_shapes"].values()) <= hands
        assert current_counts["normalizations"] == current_counts["normalization_sorts"] == hands
        assert previous_counts["normalizations"] == previous_counts["normalization_sorts"] == 2 * hands
        assert current_counts["betting_prefix_builds"] == hands
        assert previous_counts["betting_prefix_builds"] == 2 * hands
        assert previous_counts["situation_builds"] == current_counts["situation_builds"] + hands
        assert current_counts["normalized_row_reads"] == previous_counts["normalized_row_reads"] == hands
    finally:
        db.disconnect()
