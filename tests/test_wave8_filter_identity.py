"""A selected action number must also belong to the selected player."""

from collections import Counter
from types import SimpleNamespace

from fpdb_3_legacy import research_draw_advantage as research


def test_selected_action_number_cannot_select_another_player(monkeypatch):
    hero = SimpleNamespace(player_id="Hero", action_no=5)
    other = SimpleNamespace(player_id="Other", action_no=5)
    next_action = SimpleNamespace(player_id="Hero", action_no=6)
    hand = SimpleNamespace(handid_selected=81, gametype={"base": "draw"})
    monkeypatch.setattr(
        research, "_hand_decisions",
        lambda *_args, **_kwargs: ([(hero, "bets"), (other, "bets"), (next_action, "checks")], True, Counter()),
    )

    decisions, excluded, _, coverage = research._collect_draw_decisions(
        {81: hand}, None, {81: {("Hero", 5)}}
    )

    assert decisions == [(hero, "bets")]
    assert not excluded
    assert coverage["decision_contexts"] == 1


def test_multiway_matrix_counts_the_hero_decision_once():
    context = SimpleNamespace(
        database_hand_id=81, hand_id=90001, site_name="Fixture", player_id="Hero", variant="27_td", draw_number=1,
        action_no=5, street="DRAW", street_action_index=2, cards_drawn=1,
        active_opponents=("B", "C"), opponent_cards_drawn=(("B", 2), ("C", 3)),
        opponent_draw_rounds=(("B", 1), ("C", 1)),
    )
    matrix = research._matrix_generation_row([(context, "bets")], "27_td", "fixture", 1, None)

    assert matrix["decision_count"] == 1
    assert matrix["pairwise_cell_count"] == 2
    assert matrix["multiway_counts"] == {"strictly_fewer_than_all": 1}
