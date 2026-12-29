"""Public Razz decision controls for #1502."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_razz_public import (
    _door_relation,
    _fifth_choices,
    _fourth_choices,
    _rank_key,
    _third_board,
    _third_choices,
    razz_public_decisions,
    summarize_razz_doors,
    summarize_razz_public,
)

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/stud/razz.txt"


def context(**changes):
    facts = dict(active_opponents=("V",), facing_action="bets", facing_player="V", to_call=1,
                 rule_provenance="synthetic control", can_fold=True, can_call=True, can_raise=False,
                 can_bet=True, can_check=True)
    return SimpleNamespace(**(facts | changes))


def test_third_door_controls_and_ties():
    first = SimpleNamespace(can_complete=True, completed=True)
    assert [row[0] for row in _third_choices((4,), (("V", (9,)),), 0, first)] == [
        "razz_low_door_complete", "razz_steal_high"
    ]
    assert [row[0] for row in _third_choices((4,), (("V", (6,)),), 1, first)] == [
        "razz_low_door_complete", "razz_complete_low_behind"
    ]
    assert _door_relation((1,), (("V", (2,)),)) == "best_low"
    assert _door_relation((4,), (("V", (4,)),)) == "tied"
    assert _door_relation((4,), (("V", (4,)), ("W", (1,)))) == "lower_door_behind"
    assert _door_relation((4,), (("V", (2,)),)) == "lower_door_behind"
    assert _third_choices(None, (), None, first)[0][0] == "razz_third_unknown"


def test_third_door_count_excludes_all_in_and_folded_players():
    context = SimpleNamespace(
        variant="razz", street=0, player_id="Hero", opponents_able_to_respond=("Live",),
        active_opponents=("Live", "AllIn"),
        exposed_upcards=(("Hero", "THIRD", ("4s",)), ("Live", "THIRD", ("Kd",)),
                         ("AllIn", "THIRD", ("2c",)), ("Folded", "THIRD", ("3h",))),
    )
    board = _third_board(context)
    assert board.low_count_behind("Hero") == 0
    assert board.ranks("AllIn") is None and board.ranks("Folded") is None
    first = SimpleNamespace(can_complete=True, completed=True)
    assert [row[0] for row in _third_choices(board.ranks("Hero"), (("Live", board.ranks("Live")),), 0, first)] == [
        "razz_low_door_complete", "razz_steal_high"
    ]
    context.opponents_able_to_respond = None
    assert _third_board(context) is None


def test_fourth_response_reverse_pair_and_rights():
    ctx = context()
    rows = _fourth_choices(ctx, "calls", (4, 13), (("V", (6, 2)),))
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("razz_fold_brick_4th", True, False),
        ("razz_call_brick_4th", True, True),
        ("razz_raise_brick_4th", False, False),
    ]
    assert _fourth_choices(ctx, "calls", (4, 4), (("V", (6, 2)),))[0][0] == "razz_continue_pair"
    assert not _fourth_choices(ctx, "calls", (4, 13), (("V", (6, 13)),))
    opening = context(facing_action=None, facing_player=None, to_call=0, rule_provenance=None)
    assert _fourth_choices(opening, "bets", (6, 2), (("V", (4, 13)),))[0][1] is None
    assert not _fourth_choices(opening, "bets", (6, 2), (("V", (4, 13)), ("W", (3, 5))))


def test_fifth_public_rank_and_double_brick():
    assert _rank_key((2, 2, 13)) < _rank_key((3, 3, 4))
    assert _rank_key((7, 4, 6)) < _rank_key((8, 13, 10))
    ctx = context()
    assert _fifth_choices(ctx, "folds", (4, 13, 10), (("V", (6, 2, 5)),))[0][0] == "razz_double_brick_fold"
    assert not _fifth_choices(ctx, "folds", (4, 13, 13), (("V", (6, 2, 5)),))
    opening = context(facing_action=None, facing_player=None, to_call=0)
    assert not _fifth_choices(opening, "bets", (4, 5, 6), (("V", (6, 5, 4)),))


def test_only_decision_actions_enter_opening_or_response_denominators():
    opening = context(facing_action=None, facing_player=None, to_call=0)
    fourth = ((4, 2), (("V", (6, 13)),))
    fifth = ((2, 4, 6), (("V", (7, 9, 12)),))
    assert _fourth_choices(opening, "checks", *fourth)[0][2] is False
    assert _fifth_choices(opening, "checks", *fifth)[0][2] is False
    for action in ("folds", "calls", "raises", "unknown"):
        assert not _fourth_choices(opening, action, *fourth)
        assert not _fifth_choices(opening, action, *fifth)
    assert not _fourth_choices(context(), "checks", (4, 13), (("V", (6, 2)),))
    assert not _fifth_choices(context(), "checks", (2, 9, 12), (("V", (6, 2, 5)),))


def test_native_fixture_reconciles_ledger_and_keeps_private_and_later_cards_out(legacy_config):
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]
    rules = {
        i: FixedLimitRules(Decimal(size), 4, rule_provenance="synthetic control", stud_bring_in=Decimal(".02"))
        for i, size in enumerate((".04", ".04", ".08"))
    }
    rows = razz_public_decisions(hand, rules_by_street=rules)
    assert rows is not None
    rates = summarize_razz_public([hand], rules_for_hand=lambda _: rules)
    assert (rates[("razz_low_door_complete", "unopened")].numerator,
            rates[("razz_low_door_complete", "unopened")].denominator) == (1, 1)
    assert rates[("razz_call_brick_4th", "single_completion")].value == 1
    assert rates[("razz_fold_brick_4th", "single_completion")].value == 0
    assert rates[("razz_raise_brick_4th", "single_completion")].value == 0
    assert rates[("razz_bet_vs_brick_4th", "single_completion")].value == 1
    assert summarize_razz_doors(rows)
    assert all(row.eligible is None for row in razz_public_decisions(hand) or ())
    # Change private cards and later public streets without changing the fourth-street prefix.
    hand.holecards["THIRD"]["Player1"][1][:] = ["Ac", "Kd"]
    hand.holecards["FIFTH"]["Player1"][0][:] = ["Jh"]
    changed = razz_public_decisions(hand, rules_by_street=rules)
    assert [r for r in changed if r.street == 1] == [r for r in rows if r.street == 1]
