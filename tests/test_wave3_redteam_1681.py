"""Independent source-boundary regression checks."""
import pytest

from tests.test_wave2_statistical_repair import ScratchDatabase


@pytest.fixture
def db():
    database = ScratchDatabase()
    yield database
    database.connection.close()


def test_invalid_global_action_sequence_is_rejected():
    from fpdb_3_legacy.statistical_repair import _action_problem

    actions = [(1, 1, 0, 10, "folds", 0, 0), (3, 2, 0, 20, "folds", 0, 0)]
    assert _action_problem(actions, [10, 20]) == "missing_or_duplicate_action_numbers"


def test_unresolved_repair_is_rejected_before_writes(db):
    import pytest

    from fpdb_3_legacy.statistical_repair import preview
    from tests.test_wave2_statistical_repair import run_repair

    plan = preview(db, ["squeeze"])
    writes = []
    with pytest.raises(ValueError, match="Unresolved"):
        run_repair(db, plan, assess=None, apply=lambda *args: writes.append("apply"),
                   rebuild_caches=lambda *args: writes.append("rebuild"), verify=lambda *args: True,
                   verify_caches=lambda *args: True)
    assert not writes


def test_rule_version_is_stamped_only_after_verification(db):
    from fpdb_3_legacy.statistical_repair import preview
    from tests.test_wave2_statistical_repair import assess, run_repair, verify

    plan = preview(db, ["squeeze"], assess=assess)
    def verify_before_stamp(db, hand_id, rule):
        assert db.get_cursor().execute("SELECT value FROM AnalyticsMeta").fetchall() == []
        return verify(db, hand_id, rule)
    run_repair(db, plan, verify=verify_before_stamp)


def test_second_repair_performs_no_writes(db):
    from fpdb_3_legacy.statistical_repair import preview
    from tests.test_wave2_statistical_repair import assess, run_repair

    run_repair(db, preview(db, ["squeeze"], assess=assess))
    plan = preview(db, ["squeeze"], assess=assess)
    before = db.connection.total_changes
    assert run_repair(db, plan) == ()
    assert db.connection.total_changes == before
