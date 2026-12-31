"""Decision contexts share normalized rows and strict pre-action views."""

from pathlib import Path

import pytest

from fpdb_3_legacy import player_situations as model
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_action_index import PrefixView
from tests.helpers import analytics_golden as golden

FIXTURES = Path(__file__).parent / "fixtures/hands/pokerstars"


@pytest.mark.parametrize("fixture", [
    "draw/5card_draw.txt", "draw/triple_draw.txt", "stud/7stud.txt",
    "stud/razz.txt", "holdem/cash_nl_6max.txt",
])
def test_contexts_share_one_normalization_and_strict_prefixes(tmp_path, monkeypatch, fixture):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    hand, = PokerStars(config=config, in_path=str(FIXTURES / fixture), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    players = hand.stats.getHandsPlayers()
    actions = hand.stats.getHandsActions()
    rows = model._betting_prefix_rows(hand, model._ordered_rows(actions))
    expected = []
    for position, row in enumerate(rows):
        if row.get("_sourceActionNo") is not None:
            expected.append((row["actionNo"], tuple(rows[:position])))
    normalizations = []
    prefixes = []
    original_order = model._ordered_rows
    original_facts = model._draw_context_facts

    def order(values):
        normalizations.append(1)
        return original_order(values)

    def facts(prefix, *args):
        if not fixture.startswith("holdem/"):
            assert isinstance(prefix, PrefixView)
        prefixes.append(tuple(prefix))
        return original_facts(prefix, *args)

    monkeypatch.setattr(model, "_ordered_rows", order)
    monkeypatch.setattr(model, "_draw_context_facts", facts)
    contexts = model.decision_contexts(hand, players, actions)
    assert normalizations == [1]
    assert contexts
    by_number = dict(expected)
    assert prefixes == [by_number[context.action_no] for context in contexts]
    for context in contexts:
        before = by_number[context.action_no]
        assert context.street_action_index == sum(row["street"] == context.street for row in before)
