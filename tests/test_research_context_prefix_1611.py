"""Decision contexts share normalized rows and strict pre-action views."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import player_situations as model
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_action_index import PrefixView, ResearchActionIndex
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


@pytest.mark.parametrize("fixture", [
    "draw/triple_draw.txt", "stud/7stud.txt", "holdem/cash_nl_6max.txt",
])
def test_active_opponents_match_independent_strict_fold_scan(tmp_path, fixture):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    hand, = PokerStars(config=config, in_path=str(FIXTURES / fixture), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    players = hand.stats.getHandsPlayers()
    actions = hand.stats.getHandsActions()
    rows = model._betting_prefix_rows(hand, model._ordered_rows(actions))
    for context in model.decision_contexts(hand, players, actions):
        position = next(i for i, row in enumerate(rows) if row["actionNo"] == context.action_no)
        folded = {str(row.get("player")) for row in rows[:position] if row.get("actionType") == "folds"}
        expected = tuple(sorted(str(name) for name in players if str(name) != context.player_id and str(name) not in folded))
        assert context.active_opponents == expected


def test_later_fold_does_not_change_earlier_active_opponents():
    hand = SimpleNamespace(
        handid=1611, sitename="synthetic", gametype={"category": "holdem", "limitType": "nl"},
        maxseats=3, hero="A", board={}, actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
    )
    players = {name: {"position": index} for index, name in enumerate(("A", "B", "C"))}
    actions = [
        {"actionNo": 1, "street": 0, "player": "A", "actionType": "checks"},
        {"actionNo": 2, "street": 0, "player": "B", "actionType": "folds"},
        {"actionNo": 3, "street": 0, "player": "C", "actionType": "checks"},
        {"actionNo": 4, "street": 1, "player": "A", "actionType": "checks"},
    ]
    contexts = model.decision_contexts(hand, players, actions)
    assert [(c.action_no, c.active_opponents) for c in contexts] == [
        (1, ("B", "C")), (2, ("A", "C")), (3, ("A",)), (4, ("C",)),
    ]


@pytest.mark.parametrize("fixture", [
    "draw/triple_draw.txt",
    "stud/7stud.txt",
    "stud/razz.txt",
    "holdem/cash_nl_6max.txt",
    "review/plo_bu_unopened_6max.txt",
])
def test_real_family_index_matches_linear_prefixes(tmp_path, fixture):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    hand, = PokerStars(config=config, in_path=str(FIXTURES / fixture), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    rows = hand.stats.getNormalizedActionRows()
    contexts = model.decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions(),
                                      normalized_rows=rows)
    assert contexts
    index = ResearchActionIndex(contexts[0].hand_id, rows)
    for context in contexts:
        positions = [i for i, row in enumerate(rows) if row.get("_sourceActionNo") == context.action_no]
        assert len(positions) == 1
        earlier = rows[:positions[0]]
        street_earlier = [row for row in earlier if row["street"] == context.street]
        hand_prefix = index.before_hand(context.decision_key)
        street_prefix = index.before_street(context.decision_key)
        assert hand_prefix is not None and street_prefix is not None
        assert [event.source for event in hand_prefix] == list(earlier)
        assert [event.source for event in street_prefix] == street_earlier
