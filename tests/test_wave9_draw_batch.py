"""Compare batched Research with the original persisted hand loader."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from fpdb_3_legacy.research_draw_batch import BatchHandLoader
from tests.helpers.declared_history import NATIVE_POKERSTARS

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/triple_draw.txt"


def _profile(_hand):
    return DrawRuleProfile("batch-fixture-v1", {0: Decimal("0.10"), 1: Decimal("0.10"),
                                               2: Decimal("0.20"), 3: Decimal("0.20")}, 4)


def _import_hands(importer, db, tmp_path):
    source = FIXTURE.read_text(encoding="utf-8")
    for index in range(5):
        path = tmp_path / f"draw-{index}.txt"
        path.write_text(re.sub(r"(?<=#)\d+", str(98_000_000_000 + index), source, count=1), encoding="utf-8")
        importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 5
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return tuple(int(row[0]) for row in cursor.fetchall())


def _run(db, _config, loader=None, filters=None):
    return run_draw_advantage_research(
        db, filters or {"game": ["27_3draw"]}, rule_profile_for_hand=_profile, load_hand=loader,
    )


def test_batch_matches_original_per_decision_and_reduces_selects(importer, fresh_db, legacy_config, tmp_path):
    ids = _import_hands(importer, fresh_db, tmp_path)
    original = _run(fresh_db, legacy_config, lambda hand_id: hand_factory(hand_id, legacy_config, fresh_db))
    statements = []
    fresh_db.connection.set_trace_callback(statements.append)
    try:
        batched = _run(fresh_db, legacy_config, BatchHandLoader(fresh_db, ids, batch_size=2))
    finally:
        fresh_db.connection.set_trace_callback(None)
    assert batched.as_dict() == original.as_dict()
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    # One selection and nine reads per batch, including provenance and the final partial batch.
    assert len(selects) == 1 + 9 * 3
    assert any(" IN (" in sql for sql in selects)
    assert _run(fresh_db, legacy_config).as_dict() == original.as_dict()


def test_replacement_records_use_loaded_hand_rows_and_refresh(importer, fresh_db, legacy_config, tmp_path):
    import json

    from fpdb_3_legacy.draw_replacement_storage import ReplacementLoadState as State

    ids = _import_hands(importer, fresh_db, tmp_path)
    known = json.dumps({"version": 1, "draws": [["DRAWONE", "Aster", ["Kh", "0x"]]]})
    cursor = fresh_db.get_cursor()
    cursor.executemany("UPDATE Hands SET drawReplacementEvidence=? WHERE id=?", [
        (known, ids[0]), (None, ids[1]), ("{invalid", ids[2]),
        (json.dumps({"version": 1, "draws": []}), ids[3]),
    ])
    fresh_db.connection.commit()
    statements = []
    fresh_db.connection.set_trace_callback(statements.append)
    try:
        loader = BatchHandLoader(fresh_db, ids, batch_size=2)
        hands = [loader(hand_id) for hand_id in ids]
        individual = [hand_factory(hand_id, legacy_config, fresh_db) for hand_id in ids]
    finally:
        fresh_db.connection.set_trace_callback(None)
        cursor.close()
    assert [hand.drawReplacementLoadState for hand in hands] == [
        State.KNOWN, State.NO_EVIDENCE, State.INVALID, State.NO_EVIDENCE, State.NO_EVIDENCE,
    ]
    assert [(hand.drawReplacementLoadState, hand.drawReplacementEvidence) for hand in hands] == [
        (hand.drawReplacementLoadState, hand.drawReplacementEvidence) for hand in individual
    ]
    assert hands[0].drawReplacementEvidence == {("DRAWONE", "Aster"): ("Kh", "0x")}
    assert all(not hand.drawReplacementEvidence for hand in hands[1:])
    assert not any(sql.lstrip().upper().startswith("SELECT DRAWREPLACEMENTEVIDENCE") for sql in statements)

    # A new request must observe committed changes, including removal of evidence.
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE Hands SET drawReplacementEvidence=NULL WHERE id=?", (ids[0],))
    fresh_db.connection.commit()
    cursor.close()
    refreshed = BatchHandLoader(fresh_db, ids)(ids[0])
    assert refreshed.drawReplacementLoadState == State.NO_EVIDENCE
    assert not refreshed.drawReplacementEvidence


def test_legacy_draw_schema_has_no_replacement_evidence(importer, fresh_db, legacy_config, tmp_path):
    from fpdb_3_legacy.draw_replacement_storage import ReplacementLoadState as State

    ids = _import_hands(importer, fresh_db, tmp_path)
    cursor = fresh_db.get_cursor()
    cursor.execute("ALTER TABLE Hands DROP COLUMN drawReplacementEvidence")
    fresh_db.connection.commit()
    cursor.close()
    for hand in (hand_factory(ids[0], legacy_config, fresh_db), BatchHandLoader(fresh_db, ids)(ids[0])):
        assert hand.drawReplacementLoadState == State.NO_EVIDENCE
        assert not hand.drawReplacementEvidence


def test_batch_rebuilds_after_source_change(importer, fresh_db, legacy_config, tmp_path):
    ids = _import_hands(importer, fresh_db, tmp_path)
    before = _run(fresh_db, legacy_config)
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE HandsActions SET streetActionNo = streetActionNo + 10 WHERE handId = ?", (ids[0],))
    fresh_db.connection.commit()
    after = _run(fresh_db, legacy_config)
    unbatched = _run(fresh_db, legacy_config, lambda hand_id: hand_factory(hand_id, legacy_config, fresh_db))
    assert after.as_dict() == unbatched.as_dict()
    assert after.coverage["unreconciled_selected_actions"] > 0
    assert after.decision_ledger != before.decision_ledger


def test_transition_analysis_loads_each_selected_hand_once(importer, fresh_db, legacy_config, tmp_path):
    ids = _import_hands(importer, fresh_db, tmp_path)
    loaded = []

    def load(hand_id):
        loaded.append(hand_id)
        return hand_factory(hand_id, legacy_config, fresh_db)

    report = _run(fresh_db, legacy_config, load)
    assert loaded == list(ids)
    assert report.transition_ledger
    assert report.as_dict() == _run(fresh_db, legacy_config).as_dict()


def test_prefix_index_excludes_future_and_other_streets():
    rows = {
        3: {"actionNo": 9, "street": 1, "player": "B", "actionType": "raises"},
        1: {"actionNo": 2, "street": 1, "player": "A", "actionType": "checks"},
        2: {"actionNo": 4, "street": 2, "player": "C", "actionType": "bets"},
    }
    from fpdb_3_legacy.research_action_index import ResearchActionIndex

    index = ResearchActionIndex(42, list(rows.values()))
    assert [event.action_no for event in index.streets[1]] == [2, 9]
    assert [(event.action_no, event.player, event.source["actionType"])
            for event in index.before_street((42, "B", 1, 1, 9))] == [(2, "A", "checks")]


def test_batch_preserves_persisted_action_order(importer, fresh_db, tmp_path):
    from fpdb_3_legacy.research_draw_batch import _BatchDatabase

    ids = _import_hands(importer, fresh_db, tmp_path)
    batch = _BatchDatabase(fresh_db, ids)
    description, rows = batch._read("handActions")
    names = [column[0].casefold() for column in description]
    action_no = names.index("actionno")
    street_action_no = names.index("streetactionno")
    for hand_id in ids:
        order = [row[action_no] for row in rows[hand_id]]
        assert len(order) > 1 and order == sorted(order)
        assert all(row[street_action_no] is not None for row in rows[hand_id])


def test_postgres_optional_fallback_restores_transaction():
    from collections import Counter
    from types import SimpleNamespace

    import pytest

    from fpdb_3_legacy.research_draw_batch import _BatchCursor

    class Cursor:
        description = None

        def __init__(self):
            self.statements = []
            self.aborted = False

        def close(self):
            pass

        def execute(self, sql, _params=()):
            self.statements.append(sql)
            if sql.startswith("ROLLBACK TO"):
                self.aborted = False
            elif self.aborted:
                raise RuntimeError("transaction aborted")
            elif sql == "SELECT optional":
                self.aborted = True
                raise RuntimeError("missing optional table")

    cursor = Cursor()
    owner = SimpleNamespace(
        source=SimpleNamespace(backend=3, get_cursor=lambda: cursor),
        failure_reasons={"get_hands_showdown": "RuntimeError"}, fallback_counts=Counter(),
        ordered_ids=(1,), disabled={"get_hands_showdown"},
    )
    with pytest.raises(RuntimeError, match="missing optional table"):
        _BatchCursor(owner).execute_hand_read("get_hands_showdown", "SELECT optional", (1,))
    cursor.execute("SELECT next")
    assert cursor.statements == [
        "SAVEPOINT wave9_draw_fallback", "SELECT optional",
        "ROLLBACK TO SAVEPOINT wave9_draw_fallback", "RELEASE SAVEPOINT wave9_draw_fallback", "SELECT next",
    ]


def test_default_loader_keeps_small_populations_on_original_path():
    from types import SimpleNamespace

    from fpdb_3_legacy.research_draw_advantage import _default_hand_loader
    from fpdb_3_legacy.research_draw_batch import BATCH_SIZE, MIN_BATCH_HANDS

    db = SimpleNamespace(config=None)
    assert not isinstance(_default_hand_loader(db, tuple(range(MIN_BATCH_HANDS - 1))), BatchHandLoader)
    assert isinstance(_default_hand_loader(db, tuple(range(MIN_BATCH_HANDS))), BatchHandLoader)
    assert MIN_BATCH_HANDS <= BATCH_SIZE


def test_reconstructed_prefix_contains_only_prior_actions_on_current_street(importer, fresh_db, legacy_config, tmp_path):
    from fpdb_3_legacy.research_draw_advantage import _hand_decisions

    ids = _import_hands(importer, fresh_db, tmp_path)
    hand = hand_factory(ids[0], legacy_config, fresh_db)
    decisions, had_rows, _ = _hand_decisions(hand, None, database_hand_id=ids[0])
    assert had_rows and decisions
    actions = tuple(hand.stats.getHandsActions().values())
    nonempty = 0
    for decision, _ in decisions:
        expected = sorted(
            int(row["actionNo"]) for row in actions
            if int(row.get("street") or 0) == decision.street and int(row["actionNo"]) < decision.action_no
        )
        assert [action.action_no for action in decision.prior_actions] == expected
        nonempty += bool(expected)
    assert nonempty


def test_batch_query_uses_only_bound_hand_ids(fresh_db):
    from fpdb_3_legacy.research_draw_batch import _BatchDatabase

    value = "1) OR 1=1 --"
    batch = _BatchDatabase(fresh_db, (value,))
    for key in ("hero_seat", "handActions", "get_hands_showdown"):
        sql = batch._query(key)
        assert value not in sql
        assert "?" in sql


def _automatic_report(db, config, expected_selects):
    """Trace only the cold request. Compare against a separately loaded full report."""
    db._gameinfo_cache.clear()
    statements = []
    db.connection.set_trace_callback(statements.append)
    try:
        actual = _run(db, config)
    finally:
        db.connection.set_trace_callback(None)
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    assert len(selects) == expected_selects
    db._gameinfo_cache.clear()
    expected = _run(db, config, lambda hid: hand_factory(hid, config, db))
    assert actual.as_dict() == expected.as_dict()
    return actual


def _check_committed_edit(db, config, before):
    # A local index mismatch invalidates only the selected decision.
    target = before.decision_ledger[-1]
    hid, action = target["database_hand_id"], target["action_no"]
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT id, streetActionNo FROM HandsActions WHERE handId = ? AND actionNo = ?", (hid, action)
    )
    [(row_id, original)] = cursor.fetchall()
    cursor.execute("UPDATE HandsActions SET streetActionNo = ? WHERE id = ?", (original + 10, row_id))
    db.connection.commit()
    changed = _automatic_report(db, config, 10)
    rejected = changed.coverage["unreconciled_decisions"]
    assert [(row["database_hand_id"], row["player_id"], row["action_no"]) for row in rejected] == [
        (hid, target["player_id"], action)
    ]
    assert {row["reason"] for row in rejected} == {"action_sequence_mismatch"}
    assert list(changed.decision_ledger) == [
        row for row in before.decision_ledger
        if (row["database_hand_id"], row["player_id"], row["action_no"]) != (hid, target["player_id"], action)
    ]
    cursor.execute("UPDATE HandsActions SET streetActionNo = ? WHERE id = ?", (original, row_id))
    db.connection.commit()
    assert _automatic_report(db, config, 10) == before


def test_automatic_batch_thresholds_and_committed_edit(importer, fresh_db, legacy_config, tmp_path):
    source = FIXTURE.read_text(encoding="utf-8")
    previous = 0
    for size, selects in ((1, 10), (39, 352), (40, 10), (127, 10), (128, 10), (129, 19), (257, 28)):
        path = tmp_path / f"increment-{size}.txt"
        hands = [source.replace("35839001292", str(98_000_000_000 + i), 1) for i in range(previous, size)]
        path.write_text("\n\n".join(hands), encoding="utf-8")
        importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
        assert importer.runImport()[0] == size - previous
        report = _automatic_report(fresh_db, legacy_config, selects)
        assert report.coverage["loaded_hands"] == size
        assert not report.coverage["exclusions"]
        assert len({row["database_hand_id"] for row in report.decision_ledger}) == size
        if size == 40:
            _check_committed_edit(fresh_db, legacy_config, report)
        previous = size


def test_missing_splash_column_preserves_caller_transaction(fresh_db, monkeypatch):
    from fpdb_3_legacy.research_draw_batch import _BatchDatabase

    cursor = fresh_db.get_cursor()
    cursor.execute("CREATE TEMP TABLE pending_entry (value INTEGER)")
    cursor.execute("INSERT INTO pending_entry VALUES (73)")
    key = "get_hands_splash"
    query = fresh_db.sql.query[key].replace("hp.splashWinnings", "hp.missing_splash")
    monkeypatch.setitem(fresh_db.sql.query, key, query)
    original_query = _BatchDatabase._query
    monkeypatch.setattr(
        _BatchDatabase, "_query",
        lambda self, operation: original_query(self, operation).replace("hp.splashWinnings", "hp.missing_splash")
        if operation == key else original_query(self, operation),
    )
    batch = _BatchDatabase(fresh_db, (1,))
    result = batch.get_hands_splash(1)
    assert isinstance(result, dict) and not result
    assert batch.disabled == {key}
    cursor.execute("SELECT value FROM pending_entry")
    assert cursor.fetchone()[0] == 73


def test_unprovable_prefix_keeps_selected_decisions_in_ledger(importer, fresh_db, legacy_config, tmp_path, monkeypatch):
    from fpdb_3_legacy.research_action_index import ResearchActionIndex
    from fpdb_3_legacy.research_draw_advantage import _hand_decisions

    ids = _import_hands(importer, fresh_db, tmp_path)
    hand = hand_factory(ids[0], legacy_config, fresh_db)
    original, _, _ = _hand_decisions(hand, _profile(hand), database_hand_id=ids[0])
    monkeypatch.setattr(ResearchActionIndex, "cutoff", lambda self, key: None)
    unknown, _, _ = _hand_decisions(hand, _profile(hand), database_hand_id=ids[0])
    assert original
    assert [decision.context.decision_key for decision, _ in unknown] == [
        decision.context.decision_key for decision, _ in original
    ]
    assert all(decision.prior_actions is None for decision, _ in unknown)


def test_indexed_prefix_matches_validated_linear_prefix(importer, fresh_db, legacy_config, tmp_path):
    from dataclasses import replace

    from fpdb_3_legacy.draw_response_advantage import _strict_action_prefix
    from fpdb_3_legacy.research_draw_advantage import _hand_decisions

    ids = _import_hands(importer, fresh_db, tmp_path)
    hand = hand_factory(ids[0], legacy_config, fresh_db)
    decisions, _, _ = _hand_decisions(hand, _profile(hand), database_hand_id=ids[0])
    assert decisions
    for decision, _ in decisions:
        indexed = _strict_action_prefix(decision)
        linear = _strict_action_prefix(replace(decision, prior_actions=tuple(decision.prior_actions)))
        assert tuple(indexed) == tuple(linear)
