"""Replay must apply the same source eligibility as the historical HUD cache."""

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.replay_hud_stats import ReplayHudQuestion, stats_before_hand
from tests.helpers import analytics_golden as golden
from tests.helpers import hud_point_in_time as fixture


def test_unresolved_hands_never_contribute_to_replayed_stats(tmp_path):
    db = Database(golden.build_config(tmp_path))
    try:
        db.recreate_tables()
        fixture.seed(db)  # hand-built rows only
        question = ReplayHudQuestion(fixture.TARGET_HAND, fixture.CUTOFF, fixture.HERO)
        before = stats_before_hand(db, question)
        cursor = db.get_cursor()
        cursor.execute("UPDATE Hands SET sourceResolved = 0, sourceProvenance = ? WHERE id = ?", ('{}', 1))
        db.commit()
        after = stats_before_hand(db, question)
        assert after[fixture.HERO]["n"] == before[fixture.HERO]["n"] - 1
        assert after[fixture.VILLAIN]["n"] == before[fixture.VILLAIN]["n"] - 1
        # A resolved hand and older rows with no recorded decision remain eligible.
        cursor.execute("UPDATE Hands SET sourceResolved = 1 WHERE id = ?", (1,))
        db.commit()
        assert stats_before_hand(db, question) == before
    finally:
        db.disconnect()
