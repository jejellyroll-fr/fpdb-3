"""Known cashout action IDs remain identifiable without a catalog row."""
from fpdb_3_legacy.statistical_repair import preview
from tests.test_wave2_statistical_repair import ScratchDatabase


def test_saved_cashout_without_catalog_entry_does_not_block_preview():
    db = ScratchDatabase()
    try:
        cursor = db.get_cursor()
        cursor.execute("UPDATE HandsActions SET actionId = 17 WHERE handId = 1")
        cursor.execute("UPDATE HandsActions SET actionId = 999 WHERE handId = 2")
        db.commit()
        plan = preview(db, ["squeeze"], assess=lambda *_: "unchanged")
        assert [(finding.hand_id, finding.status) for finding in plan.findings] == [
            (1, "unchanged"), (2, "reimport_required")
        ]
    finally:
        db.connection.close()
