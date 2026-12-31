"""Synthetic transition dependency regression for persisted Draw identities."""

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.test_hh1619_draw_sql_parity import _triple
from tests.test_wave10_backend_parity import _config


def _assert_corrupt_next_draw_is_rejected(db, hid, target, collect):
    # A corrupt next draw cannot support a transition from a valid call.
    next_action = target["next_action_no"]
    assert next_action is not None
    cursor = db.get_cursor()
    cursor.execute("SELECT id, streetActionNo FROM HandsActions WHERE handId=? AND actionNo=?", (hid, next_action))
    next_row, next_original = cursor.fetchall()[0]
    cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (int(next_original) + 1000, next_row))
    db.commit()
    try:
        _, _, invalid_transition = collect({})
        assert not invalid_transition[0]
        assert any(row["source_action_no"] == target["source_action_no"] for row in invalid_transition[1])
    finally:
        cursor = db.get_cursor()
        cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (next_original, next_row))
        db.commit()


def _import_triple_draw(db, config, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(_triple(991000000001))
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.addImportFile(
        str(source), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 1


def test_invalid_selected_call_cannot_enter_transitions_or_disappear_from_coverage(tmp_path):
    from fpdb_3_legacy.research_draw_advantage import _collect_draw_decisions

    config = _config(tmp_path, "sqlite")
    db = Database(config)
    db.recreate_tables()
    try:
        _import_triple_draw(db, config, tmp_path)
        report = run_draw_advantage_research(db, {"game": ["27_3draw"]})
        target = next(row for row in report.transition_ledger if row["kind"] == "call_then_pat")
        hid, actor, action = target["database_hand_id"], target["player_id"], target["source_action_no"]
        selected = {hid: {(actor, action)}}

        def collect(filters):
            hand = hand_factory(hid, config, db)
            transitions = ([], [], {})
            decisions, _, _, coverage = _collect_draw_decisions(
                {hid: hand}, None, selected, filters, transition_data=transitions
            )
            return decisions, coverage, transitions

        assert any(row["source_action_no"] == action for row in collect({})[2][0])
        _assert_corrupt_next_draw_is_rejected(db, hid, target, collect)
        db.disconnect()
        db = Database(config)
        assert run_draw_advantage_research(db, {"game": ["27_3draw"]}).as_dict() == report.as_dict()
        cursor = db.get_cursor()
        cursor.execute("SELECT id, streetActionNo FROM HandsActions WHERE handId=? AND actionNo=?", (hid, action))
        row_id, original = cursor.fetchall()[0]
        cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (int(original) + 1000, row_id))
        db.commit()
        db.disconnect()
        db = Database(config)
        try:
            decisions, coverage, transitions = collect({})
            assert not decisions
            assert not transitions[0]
            assert coverage["unreconciled_decisions"][0]["action_no"] == action
            _, filtered_coverage, _ = collect({"draw_number": 999})
            assert filtered_coverage["unreconciled_decisions"][0]["action_no"] == action
        finally:
            cursor = db.get_cursor()
            cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (original, row_id))
            db.commit()
            db.disconnect()
            db = Database(config)
        assert run_draw_advantage_research(db, {"game": ["27_3draw"]}).as_dict() == report.as_dict()
        assert any(row["source_action_no"] == action for row in collect({})[2][0])
    finally:
        db.disconnect()
