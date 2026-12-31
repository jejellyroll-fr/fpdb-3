"""Reconstruct synthetic Mavens tournament hands through the real replay model."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.poker_mavens_import import MavensImportResult
from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers
from tests.test_poker_mavens_acceptance_2147 import _import, _reload
from tests.test_poker_mavens_text_2147 import example


@pytest.mark.parametrize("refund", [False, True])
def test_imported_tournament_replay_preserves_actions_and_settlement(
    tmp_path, importer, fresh_db, legacy_config, refund,
):
    path = tmp_path / "synthetic.txt"
    path.write_text(example(refund), encoding="utf-8")
    assert _import(importer, path) == MavensImportResult(1, 0, 0, 0)
    hand = _reload(fresh_db, legacy_config)
    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
    replayer._format_hand_info = lambda _hand: ""
    model = replayer._build_replay_model(hand)
    contexts = ReplayContexts(hand, model.states, model.steps, replay_handsplayers(hand), None)
    assert contexts.consistent, contexts.hand_diagnostics
    actions = [frame.last_action for frame in contexts.all() if frame.last_action]
    unique = {action.action_no: action for action in actions}
    assert unique
    assert {a.actor for a in unique.values() if a.action == "raises"} == {"Aster"}
    assert any(a.actor == "Beryl" and a.action == "calls" for a in unique.values())
    assert hand.totalpot == (8150 if refund else 15027)
    assert sum(hand.collectees.values(), Decimal(0)) == hand.totalpot


def test_situation_identity_accepts_compound_and_unpersisted_site_tokens():
    from types import SimpleNamespace

    from fpdb_3_legacy.player_situations import _numeric_hand_id

    assert _numeric_hand_id(SimpleNamespace(handid="123")) == 123
    assert _numeric_hand_id(SimpleNamespace(handid="700-2", handid_selected=42)) == 42
    assert _numeric_hand_id(SimpleNamespace(handid="700-2")) == 0
