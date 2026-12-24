"""Compare batched Research with the original persisted hand loader."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, _draw_action_prefixes, run_draw_advantage_research
from fpdb_3_legacy.research_draw_batch import BatchHandLoader

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/triple_draw.txt"


def _profile(_hand):
    return DrawRuleProfile("batch-fixture-v1", {0: Decimal("0.10"), 1: Decimal("0.10"),
                                               2: Decimal("0.20"), 3: Decimal("0.20")}, 4)


def _import_hands(importer, db, tmp_path):
    source = FIXTURE.read_text(encoding="utf-8")
    for index in range(5):
        path = tmp_path / f"draw-{index}.txt"
        path.write_text(re.sub(r"(?<=#)\d+", str(98_000_000_000 + index), source, count=1), encoding="utf-8")
        importer.addImportFile(str(path), "PokerStars")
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
    # One selection and eight reads per batch, including the final partial batch.
    assert len(selects) == 1 + 8 * 3
    assert any(" IN (" in sql for sql in selects)
    assert _run(fresh_db, legacy_config).as_dict() == original.as_dict()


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


def test_prefix_index_excludes_future_and_other_streets():
    rows = {
        3: {"actionNo": 9, "street": 1, "player": "B", "actionType": "raises"},
        1: {"actionNo": 2, "street": 1, "player": "A", "actionType": "checks"},
        2: {"actionNo": 4, "street": 2, "player": "C", "actionType": "bets"},
    }
    from bisect import bisect_left

    index = _draw_action_prefixes(rows)
    numbers, actions = index[1]
    assert numbers == (2, 9)
    assert [(a.action_no, a.player_id, a.action_type) for a in actions[:bisect_left(numbers, 9)]] == [
        (2, "A", "checks"),
    ]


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
