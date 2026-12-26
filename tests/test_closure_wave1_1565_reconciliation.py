"""A corrupt local street index must invalidate only its own decision."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from fpdb_3_legacy.research_draw_batch import BatchHandLoader
from tests.test_wave10_backend_parity import _config


def _reports(db, config, ids):
    def profile(_hand):
        return DrawRuleProfile("test", {i: Decimal("0.10" if i < 2 else "0.20") for i in range(4)}, 4)

    def run(loader=None):
        return run_draw_advantage_research(db, {"game": ["27_3draw"]}, rule_profile_for_hand=profile, load_hand=loader)

    individual = run(lambda hid: hand_factory(hid, config, db))
    forced = run(BatchHandLoader(db, ids))
    automatic = run()
    assert individual.as_dict() == forced.as_dict() == automatic.as_dict()
    return automatic


def _keyed(report):
    result = {}
    for row in report.decision_ledger:
        key = tuple(row[k] for k in ("site_hand_id", "player_id", "draw_number", "action_no", "metric"))
        assert key not in result
        result[key] = row
    return result


def test_persisted_street_index_rejects_only_the_selected_decision(tmp_path):
    config = _config(tmp_path, "sqlite")
    db = Database(config)
    db.recreate_tables()
    try:
        fixture = (Path(__file__).parent / "fixtures/hands/pokerstars/draw/triple_draw.txt").read_text()
        source = tmp_path / "synthetic.txt"
        source.write_text("\n\n".join(fixture.replace("35839001292", str(98_000_000_000 + i), 1) for i in range(40)))
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        importer.addImportFile(str(source), "PokerStars")
        assert importer.runImport()[0] == 40
        cur = db.get_cursor()
        cur.execute("SELECT id FROM Hands ORDER BY id")
        ids = tuple(int(row[0]) for row in cur.fetchall())

        before = _reports(db, config, ids)
        target = before.decision_ledger[0]
        cur = db.get_cursor()
        cur.execute(
            "SELECT id, streetActionNo FROM HandsActions WHERE handId=? AND actionNo=?",
            (int(target["database_hand_id"]), int(target["action_no"])),
        )
        row_id, old = cur.fetchall()[0]
        cur.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (int(old) + 1000, int(row_id)))
        db.commit()
        db.disconnect()
        db = Database(config)
        try:
            changed = _reports(db, config, ids)
            rejected = changed.coverage.get("unreconciled_decisions", [])
            assert [(r["database_hand_id"], r["player_id"], r["action_no"]) for r in rejected] == [
                (target["database_hand_id"], target["player_id"], target["action_no"])
            ]
            a, b = _keyed(before), _keyed(changed)
            removed = a.keys() - b.keys()
            target_key = (target["site_hand_id"], target["player_id"], target["draw_number"], target["action_no"])
            assert len(removed) == len({key[-1] for key in a})
            assert {key[:4] for key in removed} == {target_key}
            assert not b.keys() - a.keys()
            assert all(a[key] == value for key, value in b.items())
            # Evidence filters apply after SQL selection. They cannot hide a
            # selected persisted identity mismatch, even when no rows pass.
            filtered = run_draw_advantage_research(db, {"game": ["27_3draw"], "draw_number": [99, 99]})
            assert not filtered.decision_ledger
            assert filtered.coverage["unreconciled_decisions"] == rejected
        finally:
            cur = db.get_cursor()
            cur.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (int(old), int(row_id)))
            db.commit()
        db.disconnect()
        db = Database(config)
        assert _reports(db, config, ids).as_dict() == before.as_dict()
    finally:
        db.disconnect()


def test_local_index_mismatch_requires_the_complete_remaining_stream_to_match():
    from fpdb_3_legacy.research_draw_advantage import _DecisionIdentityError, _verify_persisted_actions

    rows = {
        1: {
            "actionNo": 1,
            "streetActionNo": 0,
            "street": 1,
            "player": "A",
            "actionId": 2,
            "amount": 1,
            "raiseTo": None,
            "numDiscarded": None,
            "allIn": False,
        },
        2: {
            "actionNo": 2,
            "streetActionNo": 1,
            "street": 1,
            "player": "B",
            "actionId": 3,
            "amount": 2,
            "raiseTo": None,
            "numDiscarded": None,
            "allIn": False,
        },
    }
    source = ((1, 0, 1, "A", 10, 2, 1, None, None, False), (2, 9, 1, "B", 11, 3, 2, None, None, False))
    hand = SimpleNamespace(_persisted_action_identities=source)
    assert _verify_persisted_actions(hand, rows, required=True, allow_street_index_mismatch=True) == {2}
    rows[2]["amount"] = 3
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(hand, rows, required=True)
    rows[2]["amount"] = 2
    del rows[2]
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(hand, rows, required=True)


def test_invalid_action_reporting_honors_selected_actor_and_action():
    from collections import Counter

    from fpdb_3_legacy.research_draw_advantage import _exclude_invalid_actions

    excluded, coverage, rejected = Counter(), Counter(), []
    source = ((1, 0, 0, "A"), (2, 1, 0, "B"), (3, 2, 0, "C"))
    assert _exclude_invalid_actions(42, [], {1, 2, 3}, excluded, coverage, rejected,
                                    {("B", 2), ("wrong actor", 3)}, source) == []
    assert rejected == [{"database_hand_id": 42, "player_id": "B", "action_no": 2,
                         "reason": "action_sequence_mismatch"}]
    assert coverage["unreconciled_selected_actions"] == 1
