"""Persisted action identities must survive the Research reconstruction boundary."""

import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import (
    _DecisionIdentityError,
    _verify_persisted_actions,
    run_draw_advantage_research,
)

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
TRIPLE_DRAW = (
    Path(__file__).parents[1]
    / "regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt"
)


def test_unrestored_persisted_action_cannot_shift_selected_decisions(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    source = tmp_path / FIXTURE.name
    shutil.copy(FIXTURE, source)
    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    def loader(selected):
        return hand_factory(selected, legacy_config, fresh_db)
    original = run_draw_advantage_research(fresh_db, {}, load_hand=loader)
    assert original.decision_ledger
    assert not original.coverage["exclusions"]
    # Hand.select does not restore action 18. Later reconstructed action
    # numbers are consequently no longer the persisted action numbers.
    cursor.execute("SELECT id, actionNo FROM HandsActions ORDER BY actionNo")
    rows = cursor.fetchall()
    assert len(rows) > 3
    cursor.execute("UPDATE HandsActions SET actionId = 18 WHERE id = ?", (rows[0][0],))
    fresh_db.connection.commit()

    report = run_draw_advantage_research(fresh_db, {}, load_hand=loader)

    assert report.coverage["exclusions"].get("decision_identity_unreconciled") == 1
    assert not report.decision_ledger
    assert not report.draw_matrix
    assert report.coverage["unreconciled_selected_actions"] > 0
    assert {row["reason"] for row in report.coverage["unreconciled_decisions"]} == {
        "action_sequence_mismatch"
    }
    assert all(row["database_hand_id"] > 0 for row in report.coverage["unreconciled_decisions"])


def test_loaded_hand_must_match_selected_database_key(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    source = tmp_path / FIXTURE.name
    shutil.copy(FIXTURE, source)
    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 1

    def wrong_loader(hand_id):
        hand = hand_factory(hand_id, legacy_config, fresh_db)
        hand.handid_selected = hand_id + 1
        return hand

    report = run_draw_advantage_research(fresh_db, {}, load_hand=wrong_loader)
    assert report.coverage["exclusions"] == {"decision_identity_unreconciled": 1}
    assert not report.decision_ledger


def test_normal_triple_draw_history_reconciles_every_selected_hand(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    source = tmp_path / TRIPLE_DRAW.name
    shutil.copy(TRIPLE_DRAW, source)
    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] > 1
    report = run_draw_advantage_research(
        fresh_db, {}, load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db)
    )
    assert report.coverage["selected_hands"] > 1
    assert not report.coverage["exclusions"]
    assert report.decision_ledger and report.draw_matrix


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("actionNo", 3), ("streetActionNo", 2), ("street", 1),
        ("player", "Other"), ("actionId", 6), ("amount", 200),
        ("raiseTo", 200), ("numDiscarded", 1), ("allIn", True),
    ],
)
def test_each_reconstructed_identity_component_is_checked(field, replacement) -> None:
    class Hand:
        # Source values are independently specified in persisted column order.
        _persisted_action_identities = ((2, 1, 0, "Hero", 42, 8, 100, 0, 0, False),)

    row = {
        "actionNo": 2, "streetActionNo": 1, "street": 0, "player": "Hero",
        "actionId": 8, "amount": 100, "raiseTo": 0, "numDiscarded": 0, "allIn": False,
    }
    _verify_persisted_actions(Hand(), {2: row}, required=True)
    if field == "streetActionNo":
        assert _verify_persisted_actions(Hand(), {2: {**row, field: replacement}}, required=True, allow_street_index_mismatch=True) == {2}
    else:
        with pytest.raises(_DecisionIdentityError):
            _verify_persisted_actions(Hand(), {2: {**row, field: replacement}}, required=True)


def test_ambiguous_persisted_player_names_are_rejected() -> None:
    class Hand:
        _persisted_action_identities = (
            (1, 1, 0, "Hero", 42, 11, 0, 0, 0, False),
            (2, 2, 0, "Hero", 43, 11, 0, 0, 0, False),
        )

    with pytest.raises(_DecisionIdentityError, match="ambiguous"):
        _verify_persisted_actions(Hand(), {}, required=True)


def test_missing_persisted_provenance_is_rejected() -> None:
    with pytest.raises(_DecisionIdentityError, match="missing"):
        _verify_persisted_actions(object(), {}, required=True)
