"""Check native A-5 replay decisions against the independent source ledger."""

import csv
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_native_a5_replay import SOURCES

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION, STEP_ACTION
from tools.wave10_statistical_diff import SOURCE_WAGERS

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
LEDGER = Path(__file__).resolve().parents[2] / "docs/wave10-decision-ledger.csv"


@pytest.mark.parametrize(
    ("site", "source", "_parser", "external_id", "seats", "_button", "draws", "_cards", "_bets"),
    SOURCES,
    ids=["KingsClub", "Merge"],
)
def test_native_replay_pre_action_source_facts(
    qtbot, importer, fresh_db, legacy_config, site, source, _parser, external_id, seats, _button, draws, _cards, _bets
):
    with LEDGER.open(newline="", encoding="utf-8") as file:
        ledger = [row for row in csv.DictReader(file) if row["site"] == site]
    assert len(ledger) == len(SOURCE_WAGERS[site])
    importer.addImportFile(str(source), site)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    ((hand_id, stored_id),) = cursor.fetchall()
    assert int(stored_id) == external_id

    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(widget)
    widget.play_hand(0)
    by_action, taken = _collect_replay_actions(widget, site)
    _check_source_decisions(widget, ledger, by_action, taken, seats, draws)
    widget.close()


def _collect_replay_actions(widget, site):
    steps = widget.replay_model.steps
    by_action = {}
    taken = {}
    for index, step in enumerate(steps):
        if step.kind != STEP_ACTION or step.actions_applied not in SOURCE_WAGERS[site]:
            continue
        action_no = step.actions_applied
        widget.select_frame(index)
        after = widget.replay_context()
        assert after.last_action.action_no == action_no
        seat, wager, raise_to = SOURCE_WAGERS[site][action_no]
        assert (after.last_action.seat, after.last_action.amount) == (seat, raise_to or wager)
        taken[action_no] = after.last_action
        for before_index in range(index - 1, -1, -1):
            before = widget.replay_context(before_index)
            if before.phase == PHASE_PRE_ACTION and before.next_action.action_no == action_no:
                break
        else:
            pytest.fail(f"No pre-action frame for {site} action {action_no}")
        assert action_no not in by_action
        by_action[action_no] = before
        # The next action has not yet entered the visible history.
        assert all(event.action_no < action_no for event in before.history)
        assert before.decision is not None
        assert before.decision.response == ""
        assert before.decision.pot_after == before.decision.pot_before

    assert set(by_action) == set(SOURCE_WAGERS[site])
    return by_action, taken


def _check_source_decisions(widget, ledger, by_action, taken, seats, draws):
    hand = widget.shared_hand
    hand.stats.getStats(hand)
    decisions = {c.action_no: c for c in decision_contexts(hand)}
    draw_facts = {number: (actor, street, count) for number, street, actor, _word, count in draws}
    for row in ledger:
        number = int(row["action_index"])
        context = by_action[number]
        decision = context.decision
        assert taken[number].action == row["action"]
        assert (context.actor, context.next_action.seat, context.street) == (
            row["player"],
            seats[row["player"]],
            ("DRAWONE", "DRAWTWO", "DRAWTHREE")[int(row["round"]) - 1],
        )
        assert (decision.player, decision.facing_player) == (row["player"], row["facing_player"] or None)
        # Match the replay's visible draw actions to the independently transcribed source.
        visible_draws = {
            event.action_no: (event.actor, event.street)
            for event in context.history
            if event.action in {"discards", "stands pat"}
        }
        assert visible_draws == {n: (actor, street) for n, (actor, street, _count) in draw_facts.items() if n < number}
        canonical = decisions[number]
        assert (decision.player, decision.street, decision.to_call, decision.facing_player) == (
            canonical.player_id,
            canonical.street,
            canonical.to_call,
            canonical.facing_player,
        )
        expected_count = int(row["draw_count"]) if row["draw_count"] else None
        assert canonical.cards_drawn == expected_count
        opponents = dict(item.split(":") for item in row["opponent_counts"].split("|") if item)
        assert dict(canonical.opponent_cards_drawn) == {
            name: int(count) if count not in {"", "?"} else None for name, count in opponents.items()
        }
