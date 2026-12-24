"""Draw Advantage contract test through the native PokerStars producer path."""

from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.draw_advantage import estimate_draw_rate, summarize_heads_up_draw_decisions
from fpdb_3_legacy.fixed_limit_eligibility import fixed_limit_timeline
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def test_native_five_card_draw_check_and_bet_share_legal_opportunity() -> None:
    fixture = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    config = Configuration.Config(file="HUD_config.xml")
    (hand,) = PokerStars(config=config, in_path=str(fixture), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)

    players = hand.stats.getHandsPlayers()
    actions = hand.stats.getHandsActions()
    starting_stacks = {name: Decimal(stack) for _seat, name, stack, *_rest in hand.players}
    legal = fixed_limit_timeline(
        hand.actions,
        hand.actionStreets,
        starting_stacks,
        {0: Decimal("1"), 1: Decimal("1")},
        max_full_bets=4,
    )
    contexts = decision_contexts(hand, players, actions, legal)
    rows_by_action_no = {int(row["actionNo"]): row for row in actions.values()}
    observed = [context for context in contexts if context.action_no in {7, 8}]

    assert [(context.player_id, context.action_no) for context in observed] == [
        ("Player2", 7),
        ("Player1", 8),
    ]
    check, bet = observed
    assert (check.cards_drawn, check.opponent_cards_drawn, check.draw_number) == (
        3,
        (("Player1", 0),),
        1,
    )
    raw_draw_rows = [
        row
        for row in sorted(actions.values(), key=lambda item: int(item["actionNo"]))
        if int(row["actionNo"]) < check.action_no
        and str(row.get("actionType")) in {"discards", "stands pat"}
    ]
    expected_source = tuple(
        (
            str(row["player"]),
            int(row["actionNo"]),
            str(row["actionType"]) == "stands pat",
            row.get("numDiscarded"),
        )
        for row in raw_draw_rows
    )
    actual_source = tuple(
        (
            observation.player_id,
            observation.source_action_no,
            observation.explicit_pat,
            observation.reported_num_discarded,
        )
        for observation in check.draw_observations
    )
    assert actual_source == expected_source
    assert bet.draw_observations == check.draw_observations
    assert (bet.cards_drawn, bet.opponent_cards_drawn, bet.draw_number) == (
        0,
        (("Player2", 3),),
        1,
    )
    assert check.can_check is True and check.can_bet is True
    assert bet.can_check is True and bet.can_bet is True
    observed_decisions = [
        (context, str(rows_by_action_no[context.action_no]["actionType"])) for context in observed
    ]

    summary = summarize_heads_up_draw_decisions(observed_decisions)["fivedraw"]
    ledger = {
        "check Player2, D3 vs PAT": summary["bet_draw_disadvantage"],
        "bet Player1, PAT vs D3": summary["bet_draw_advantage"],
        "bet Player1, PAT vs D3 (PAT subset)": summary["bet_pat_vs_draw"],
    }
    assert ledger == {
        "check Player2, D3 vs PAT": {"numerator": 0, "denominator": 1, "unknown": 0, "unsupported": 0},
        "bet Player1, PAT vs D3": {"numerator": 1, "denominator": 1, "unknown": 0, "unsupported": 0},
        "bet Player1, PAT vs D3 (PAT subset)": {
            "numerator": 1,
            "denominator": 1,
            "unknown": 0,
            "unsupported": 0,
        },
    }
    assert estimate_draw_rate(summary["bet_draw_disadvantage"]).rate == 0
    assert estimate_draw_rate(summary["bet_draw_advantage"]).rate == 1

    # Without a supported legal timeline, the same native decisions stay
    # unknown rather than letting an observed bet alone enter its denominator.
    no_legal_contexts = decision_contexts(hand, players, actions)
    no_legal_observed = [context for context in no_legal_contexts if context.action_no in {7, 8}]
    assert all(context.can_bet is None for context in no_legal_observed)
    unknown_summary = summarize_heads_up_draw_decisions(
        [
            (context, str(rows_by_action_no[context.action_no]["actionType"]))
            for context in no_legal_observed
        ]
    )["fivedraw"]
    assert unknown_summary["bet_draw_disadvantage"]["denominator"] == 0
    assert unknown_summary["bet_draw_advantage"]["denominator"] == 0
    assert unknown_summary["bet_draw_disadvantage"]["unknown"] == 2
    assert unknown_summary["bet_draw_advantage"]["unknown"] == 2
