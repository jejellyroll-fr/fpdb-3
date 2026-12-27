"""Disposable SQLite tests for conservative repair coordination."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.database_connection import DatabaseTransaction
from fpdb_3_legacy.statistical_repair import SQLiteMaintenanceLock, preview, stale_rules
from tests.helpers.statistical_repair_harness import repair


class ScratchDatabase:
    def __init__(self):
        self.connection = sqlite3.connect(":memory:")
        self.sql = SimpleNamespace(query={"placeholder": "?"})
        self._in_transaction = 0
        self.fail_commit = False
        self.connection.executescript(
            """
            CREATE TABLE Hands (id INTEGER PRIMARY KEY);
            CREATE TABLE HandsPlayers (handId INTEGER, playerId INTEGER, street0_SqueezeChance INTEGER,
                                       street0VPIChance INTEGER);
            CREATE TABLE HandsActions (handId INTEGER, actionNo INTEGER, streetActionNo INTEGER, street INTEGER,
                                       playerId INTEGER, actionId INTEGER, amount INTEGER, raiseTo INTEGER);
            CREATE TABLE Actions (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE AnalyticsMeta (name TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE HudCache (chance INTEGER);
            INSERT INTO Hands VALUES (1), (2);
            INSERT INTO HandsPlayers VALUES (1, 10, 1, 1), (2, 20, 0, 1);
            INSERT INTO Actions VALUES (1, 'folds');
            INSERT INTO HandsActions VALUES (1, 1, 1, 0, 10, 1, 0, 0), (2, 1, 1, 0, 20, 1, 0, 0);
            INSERT INTO HudCache VALUES (1);
            """
        )

    def get_cursor(self):
        return self.connection.cursor()

    def transaction(self):
        return DatabaseTransaction(self)

    def commit(self, force=False):
        del force
        if self.fail_commit:
            raise RuntimeError("commit failed")
        self.connection.commit()

    def rollback(self, force=False):
        del force
        self.connection.rollback()

    def resetCache(self):  # pylint: disable=invalid-name
        pass

    def resetBulkCache(self):  # pylint: disable=invalid-name
        pass


@pytest.fixture
def db():
    database = ScratchDatabase()
    yield database
    database.connection.close()


def assess(_db, hand_id, _rule):
    # Synthetic independent labels: hand 1 has a false squeeze opportunity.
    return "repairable" if hand_id == 1 else "unchanged"


def apply(db, hand_id, _rule):
    db.get_cursor().execute("UPDATE HandsPlayers SET street0_SqueezeChance = 0 WHERE handId = ?", (hand_id,))


def rebuild(db):
    db.get_cursor().execute("DELETE FROM HudCache")
    db.get_cursor().execute("INSERT INTO HudCache SELECT sum(street0_SqueezeChance) FROM HandsPlayers")


def verify(db, hand_id, _rule):
    return db.get_cursor().execute(
        "SELECT street0_SqueezeChance FROM HandsPlayers WHERE handId = ?", (hand_id,)
    ).fetchone() == (0,)


def verify_caches(db):
    return db.get_cursor().execute("SELECT chance FROM HudCache").fetchone() == (0,)


def run_repair(db, plan, **overrides):
    options = dict(
        assess=assess,
        apply=apply,
        rebuild_caches=rebuild,
        verify=verify,
        verify_caches=verify_caches,
        maintenance_lock=SQLiteMaintenanceLock(db),
        backup_reference="synthetic-backup",
        verify_backup=lambda reference: reference == "synthetic-backup",
        confirmed=True,
    )
    options.update(overrides)
    return repair(db, plan, **options)


def snapshot(db):
    return tuple(
        tuple(db.get_cursor().execute(query).fetchall())
        for query in (
            "SELECT * FROM HandsPlayers ORDER BY 1",
            "SELECT * FROM HandsActions ORDER BY 1",
            "SELECT * FROM AnalyticsMeta ORDER BY 1",
            "SELECT * FROM HudCache ORDER BY 1",
        )
    )


def test_preview_is_read_only_and_does_not_infer_complete_sources(db):
    before = snapshot(db)
    changes = db.connection.total_changes
    plan = preview(db, ["squeeze"])
    assert [f.status for f in plan.findings] == ["replay_required", "replay_required"]
    assert snapshot(db) == before
    assert db.connection.total_changes == changes
    verified = preview(db, ["squeeze"], assess=assess)
    assert [f.status for f in verified.findings] == ["repairable", "unchanged"]


def test_missing_and_legacy_actions_require_reimport(db):
    db.get_cursor().execute("DELETE FROM HandsActions WHERE handId = 1")
    db.get_cursor().execute("UPDATE HandsActions SET streetActionNo = NULL WHERE handId = 2")
    db.commit()
    plan = preview(db, ["squeeze"], assess=assess)
    assert [f.reason for f in plan.findings] == ["saved_actions_missing", "legacy_or_ambiguous_action_identity"]
    before = snapshot(db)

    def forbidden(*_args):
        pytest.fail("unresolved source reached a repair callback")

    with pytest.raises(ValueError, match="Unresolved"):
        run_repair(db, plan, apply=forbidden, rebuild_caches=forbidden, verify=forbidden, verify_caches=forbidden)
    assert snapshot(db) == before


def test_success_is_idempotent_and_preserves_other_counters(db):
    assert stale_rules(db, ["squeeze", "direct_cbet"]) == ("direct_cbet", "squeeze")
    plan = preview(db, ["squeeze"], assess=assess)
    repeated = preview(db, ["squeeze"], assess=assess)

    def eligible(result):
        return tuple(f.hand_id for f in result.findings if f.status == "repairable")

    assert eligible(plan) == eligible(repeated) == (1,)
    assert run_repair(db, plan) == (("squeeze", 1),)
    assert stale_rules(db, ["squeeze", "direct_cbet"]) == ("direct_cbet",)
    assert db.get_cursor().execute("SELECT sum(street0VPIChance) FROM HandsPlayers").fetchone() == (2,)
    after = snapshot(db)
    assert not run_repair(db, preview(db, ["squeeze"], assess=assess))
    assert snapshot(db) == after


@pytest.mark.parametrize("failure", ["cancel", "write", "cache", "verify", "commit"])
def test_failure_rolls_back_rows_caches_and_version(db, failure):
    plan = preview(db, ["squeeze"], assess=assess)
    before = snapshot(db)

    def fail(*args):
        raise RuntimeError("injected failure")

    def fail_after_write(*args):
        apply(*args)
        fail()

    def fail_after_cache_write(*args):
        rebuild(*args)
        fail()

    overrides = {
        "cancel": {"cancelled": lambda: True},
        "write": {"apply": fail_after_write},
        "cache": {"rebuild_caches": fail_after_cache_write},
        "verify": {"verify_caches": lambda _: False},
        "commit": {},
    }
    db.fail_commit = failure == "commit"
    with pytest.raises(RuntimeError):
        run_repair(db, plan, **overrides[failure])
    assert snapshot(db) == before


def test_scope_confirmation_and_future_versions_are_rejected(db):
    plan = preview(db, ["squeeze"], [1], assess=assess)
    with pytest.raises(ValueError, match="whole-database"):
        run_repair(db, plan)
    plan = preview(db, ["squeeze"], assess=assess)
    with pytest.raises(ValueError, match="Confirmed backup"):
        run_repair(db, plan, confirmed=False)
    db.get_cursor().execute("INSERT INTO AnalyticsMeta VALUES ('statistical_rule_squeeze', '2')")
    with pytest.raises(ValueError, match="newer"):
        preview(db, ["squeeze"])


def test_stale_preview_cannot_be_applied(db):
    plan = preview(db, ["squeeze"], assess=assess)
    db.get_cursor().execute("DELETE FROM HandsActions WHERE handId = 2")
    db.commit()
    with pytest.raises(ValueError, match="preview changed"):
        run_repair(db, plan)


def test_cache_is_rebuilt_even_if_player_rows_are_already_correct(db):
    def unchanged(*args):
        return "unchanged"

    def refresh(db):
        db.get_cursor().execute("UPDATE HudCache SET chance = 0")

    db.get_cursor().execute("UPDATE HandsPlayers SET street0_SqueezeChance = 0")
    db.commit()
    plan = preview(db, ["squeeze"], assess=unchanged)
    assert not run_repair(db, plan, assess=unchanged, rebuild_caches=refresh)
    assert verify_caches(db)


def test_preview_on_public_import_does_not_change_stored_rows(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    root = Path(__file__).resolve().parents[1]
    config = build_config(tmp_path, config_file=root / "HUD_config.xml.example")
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    try:
        importer.addImportFile(str(fixture), "PokerStars")
        assert importer.runImport()[0] == 78
        cursor = database.get_cursor()

        def stored():
            return tuple(
                tuple(cursor.execute(query).fetchall())
                for query in (
                    "SELECT id, street0_SqueezeChance, street0_SqueezeDone FROM HandsPlayers ORDER BY id",
                    "SELECT name, value FROM AnalyticsMeta ORDER BY name",
                    "SELECT playerId, sum(street0_SqueezeChance) FROM HudCache GROUP BY playerId ORDER BY playerId",
                )
            )

        before = stored()
        plan = preview(database, ["squeeze"])
        assert len(plan.findings) == 78
        assert all(f.status == "replay_required" for f in plan.findings)
        assert stored() == before
    finally:
        importer.close()
        database.disconnect()


def test_repair_rejects_unverified_backup_and_nested_transaction(db):
    plan = preview(db, ["squeeze"], assess=assess)
    before = snapshot(db)
    with pytest.raises(ValueError, match="Verified backup"):
        run_repair(db, plan, verify_backup=lambda _reference: False)
    assert snapshot(db) == before
    with db.transaction():
        db.get_cursor().execute("UPDATE HandsPlayers SET street0VPIChance = 0 WHERE handId = 2")
        with pytest.raises(RuntimeError, match="independent transaction"):
            run_repair(db, plan)
        assert db.get_cursor().execute("SELECT street0VPIChance FROM HandsPlayers WHERE handId = 2").fetchone() == (0,)
    assert db.get_cursor().execute("SELECT street0VPIChance FROM HandsPlayers WHERE handId = 2").fetchone() == (0,)


@pytest.mark.parametrize(
    ("first_street", "second_street", "second_index"),
    [(0, 0, 1), (0, 0, 3), (1, 0, 1)],
)
def test_ambiguous_street_action_sequences_never_reach_assessor(db, first_street, second_street, second_index):
    cursor = db.get_cursor()
    cursor.execute("UPDATE HandsActions SET street = ? WHERE handId = 1", (first_street,))
    cursor.execute(
        "INSERT INTO HandsActions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (1, 2, second_index, second_street, 10, 1, 0, 0),
    )
    assessed = []

    def labelled(_db, hand_id, _rule):
        assessed.append(hand_id)
        return "unchanged"

    plan = preview(db, ["squeeze"], assess=labelled)
    assert 1 not in assessed
    assert plan.findings[0].status == "reimport_required"
    assert plan.findings[0].reason == "ambiguous_street_action_sequence"
    assert assessed == [2]


def test_preview_batches_source_reads_across_rules_and_keeps_missing_hands(db):
    connection = db.connection
    connection.executemany("INSERT INTO Hands VALUES (?)", ((i,) for i in range(3, 601)))
    connection.executemany("INSERT INTO HandsPlayers VALUES (?, ?, 0, 0)", ((i, i * 10) for i in range(3, 601)))
    connection.executemany(
        "INSERT INTO HandsActions VALUES (?, 1, 1, 0, ?, 1, 0, 0)",
        ((i, i * 10) for i in range(3, 601) if i != 513),
    )
    statements = []
    connection.set_trace_callback(statements.append)
    try:
        plan = preview(db, ["squeeze", "opener_four_bet"], assess=lambda *_: "unchanged")
    finally:
        connection.set_trace_callback(None)
    assert len(plan.findings) == 1200
    assert [(f.rule, f.hand_id) for f in plan.findings if f.status == "reimport_required"] == [
        ("opener_four_bet", 513),
        ("squeeze", 513),
    ]
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) <= 8


def _rebuild_both_caches(db):
    db.rebuild_cache(None, None, "HudCache", commit=False)
    db.rebuild_cache(None, None, "PositionsCache", commit=False)


@pytest.mark.parametrize("fail_stamp", [False, True])
def test_coexists_with_both_1442_repairs(importer, fresh_db, monkeypatch, fail_stamp):
    from fpdb_3_legacy.DerivedStats import DerivedStats
    from tests.helpers import statistical_repair_harness as statistical_repair
    from tests.test_repair_blind_chances import RING, _as_stored_before_1440
    from tests.test_repair_walk_chances import WALK, _as_the_affected_versions_stored_it

    # Import historical states, then run the real independent maintenance actions.
    for path, old_stats in ((RING, _as_stored_before_1440), (WALK, _as_the_affected_versions_stored_it)):
        with monkeypatch.context() as old:
            old.setattr(DerivedStats, "vpip", old_stats)
            importer.addBulkImportImportFileOrDir(str(path))
            importer.runImport()
    assert fresh_db.repair_blind_chances() > 0
    assert fresh_db.repair_walk_chances() > 0
    assert fresh_db.count_missing_blind_chances() == 0
    assert fresh_db.count_wrong_walk_chances() == 0
    cursor = fresh_db.get_cursor()
    cursor.execute("INSERT INTO AnalyticsMeta (name, value) VALUES ('statistical_rule_squeeze', '0')")
    cursor.execute("INSERT INTO AnalyticsMeta (name, value) VALUES ('statistical_rule_direct_cbet', '1')")
    fresh_db.commit()

    def stored():
        cursor = fresh_db.get_cursor()
        rows = []
        for query in (
            "SELECT * FROM HandsPlayers ORDER BY 1, 2",
            "SELECT * FROM HandsActions ORDER BY 1, 2",
            "SELECT * FROM HudCache ORDER BY 1, 2",
            "SELECT * FROM PositionsCache ORDER BY 1, 2",
            "SELECT * FROM AnalyticsMeta ORDER BY 1, 2",
        ):
            cursor.execute(query)
            rows.append(tuple(cursor.fetchall()))
        return tuple(rows)

    before = stored()
    # The synthetic squeeze callback exercises the coordinator transaction only.
    first_id = fresh_db.get_cursor().execute("SELECT MIN(id) FROM Hands").fetchone()[0]

    def labelled(_db, hand_id, _rule):
        return "repairable" if hand_id == first_id else "unchanged"

    plan = preview(fresh_db, ["squeeze"], assess=labelled)
    assert all(f.status in {"repairable", "unchanged"} for f in plan.findings)
    assert any(f.status == "repairable" for f in plan.findings)

    def write(db, hand_id, _rule):
        cursor = db.get_cursor()
        cursor.execute(
            "UPDATE HandsPlayers SET street0_SqueezeChance = CASE WHEN street0_SqueezeChance = 0 THEN 1 ELSE 0 END "
            "WHERE handId = ?",
            (hand_id,),
        )
        assert cursor.rowcount > 0

    stamp = statistical_repair._stamp_versions

    def fail_after_stamp(db, versions):
        stamp(db, versions)
        raise RuntimeError("injected after version stamp")

    def perform():
        return run_repair(
            fresh_db, plan, assess=labelled, apply=write, rebuild_caches=_rebuild_both_caches,
            verify=lambda *_: True, verify_caches=lambda _: True,
        )

    if fail_stamp:
        monkeypatch.setattr(statistical_repair, "_stamp_versions", fail_after_stamp)
        with pytest.raises(RuntimeError, match="injected after version stamp"):
            perform()
        assert stored() == before
        assert stale_rules(fresh_db, ["squeeze"]) == ("squeeze",)
    else:
        assert perform() == (("squeeze", first_id),)
        assert stored() != before
        assert not stale_rules(fresh_db, ["squeeze"])
    assert fresh_db.count_missing_blind_chances() == 0
    assert fresh_db.count_wrong_walk_chances() == 0
