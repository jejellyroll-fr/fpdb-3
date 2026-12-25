"""Synthetic draw controls for #1495, #1499 and #1504.

These are independently specified action sequences, not community hand histories.
They exercise the existing decision context and legacy check-response producers.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import derived_stats_postflop
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.player_situations import decision_contexts, enumerate_situations


def _contexts(events, variant="27_3draw", *, with_situations=False):
    hand = SimpleNamespace(
        handid=1619,
        sitename="synthetic",
        gametype={"category": variant, "limitType": "fl"},
        maxseats=3,
        hero="A",
        board={},
        actionStreets=["BLINDSANTES", "DRAWONE", "DRAWTWO", "DRAWTHREE"],
    )
    rows = [
        {"actionNo": index, "street": street, "player": player, "actionType": action, **extra}
        for index, (street, player, action, extra) in enumerate(events, 1)
    ]
    players = {name: {"position": i} for i, name in enumerate("ABC")}
    contexts = decision_contexts(hand, players, rows)
    return (contexts, enumerate_situations(hand, players, rows)) if with_situations else contexts


def _event(street, player, action, **extra):
    return street, player, action, extra


def test_three_way_checked_through_pat_and_exact_exchanges():
    # D02 and D03: all three check; a later draw cannot create a response to a bet.
    contexts = _contexts(
        [
            _event(0, "A", "stands pat"),
            _event(0, "B", "discards", numDiscarded=1),
            _event(0, "C", "discards", numDiscarded=2),
            _event(0, "A", "checks", toCall=0),
            _event(0, "B", "checks", toCall=0),
            _event(0, "C", "checks", toCall=0),
            _event(1, "A", "discards", numDiscarded=4),
            _event(1, "A", "checks", toCall=0),
        ]
    )
    first = [c for c in contexts if c.draw_number == 1]
    assert [(c.player_id, c.cards_drawn, c.to_call) for c in first] == [("A", 0, 0), ("B", 1, 0), ("C", 2, 0)]
    assert all(c.facing_action is None for c in first)
    later = next(c for c in contexts if c.draw_number == 2)
    assert (later.player_id, later.previous_cards_drawn, later.cards_drawn) == ("A", 0, 4)


def test_exact_three_and_four_discard_counts_survive_context():
    contexts = _contexts(
        [
            _event(0, "A", "discards", numDiscarded=3),
            _event(0, "B", "discards", numDiscarded=4),
            _event(0, "A", "checks", toCall=0),
            _event(0, "B", "checks", toCall=0),
        ]
    )
    counts = [c.cards_drawn for c in contexts if c.draw_number == 1]
    assert counts == [3, 4]
    assert sum(counts) / len(counts) == 3.5
    assert sum(count >= 3 for count in counts) == 2


@pytest.mark.parametrize("checked", [True, False])
def test_check_raise_requires_a_prior_check_and_preserves_intervening_call(checked, monkeypatch):
    # D01/D05: B calls between the opening bet and A's raise.
    actions = [(name, "stands pat", None, None, False) for name in "ABC"]
    if checked:
        actions.append(("A", "checks", None, None, False))
    actions.extend([("B", "bets", 2, None, False), ("C", "calls", 2, None, False), ("A", "raises", 4, None, False)])
    raise_index = len(actions) - 1
    monkeypatch.setattr(
        derived_stats_postflop,
        "hand_decision_timeline",
        lambda hand: SimpleNamespace(decisions={("DRAWONE", raise_index): SimpleNamespace(can_raise=True)}),
    )
    hand = SimpleNamespace(
        actionStreets=["BLINDSANTES", "PREFLOP", "DRAWONE"], actions={"DRAWONE": actions}, gametype={"base": "draw"}
    )
    stats = DerivedStats()
    stats.handsplayers = {name: {} for name in "ABC"}
    stats.calcCheckCallRaise(hand)
    a = stats.handsplayers["A"]
    assert (a["street1CheckRaiseChanceV2"], a["street1CheckRaiseDoneV2"]) == (checked, checked)
    assert a.get("street1CheckRaiseDone", False) is checked


@pytest.mark.parametrize("pressure", ["checks", "bets", "raises"])
def test_pat_to_draw_keeps_prior_pressure_separate(pressure):
    # D14: a break can follow a check-through, a bet, or a raise.
    events = [_event(0, "A", "stands pat"), _event(0, "B", "discards", numDiscarded=1)]
    if pressure == "checks":
        events += [_event(0, "A", "checks", toCall=0), _event(0, "B", "checks", toCall=0)]
    elif pressure == "bets":
        events += [_event(0, "B", "bets", toCall=0), _event(0, "A", "calls", toCall=2, facingActionType="bets")]
    else:
        events += [
            _event(0, "A", "bets", toCall=0),
            _event(0, "B", "raises", toCall=2),
            _event(0, "A", "calls", toCall=4, facingActionType="raises"),
        ]
    events += [_event(1, "A", "discards", numDiscarded=2), _event(1, "A", "checks", toCall=0)]
    contexts = _contexts(events)
    next_draw = next(c for c in contexts if c.draw_number == 2)
    assert (next_draw.player_id, next_draw.previous_cards_drawn, next_draw.cards_drawn) == ("A", 0, 2)
    if pressure != "checks":
        response = next(c for c in contexts if c.player_id == "A" and c.facing_action is not None)
        assert response.facing_action == pressure
        assert response.action_no < next_draw.action_no
    else:
        assert not any(c.facing_action for c in contexts if c.draw_number == 1)


def test_terminal_pat_and_missing_draw_do_not_invent_a_break():
    contexts = _contexts(
        [
            _event(2, "A", "stands pat"),
            _event(2, "B", "discards", numDiscarded=1),
            _event(2, "B", "bets", toCall=0),
            _event(2, "A", "raises", toCall=2),
        ]
    )
    assert [(c.draw_number, c.cards_drawn) for c in contexts if c.player_id == "A"] == [(3, 0)]
    missing = _contexts(
        [
            _event(0, "A", "stands pat"),
            _event(0, "A", "checks", toCall=0),
            _event(1, "A", "checks", toCall=0),
        ]
    )
    second = next(c for c in missing if c.draw_number == 2)
    assert second.cards_drawn is None
    assert second.previous_cards_drawn == 0


@pytest.mark.parametrize("first_count,last_count", [(1, 1), (2, 0)])
def test_call_then_pat_keeps_the_callers_identity(first_count, last_count):
    # D15: A calls the raise in position; B also pats on the final draw.
    final_action = "stands pat" if last_count == 0 else "discards"
    contexts, situations = _contexts(
        [
            _event(0, "A", "discards", numDiscarded=first_count),
            _event(0, "B", "discards", numDiscarded=1),
            _event(0, "B", "checks", toCall=0),
            _event(0, "A", "checks", toCall=0),
            _event(1, "A", "stands pat"),
            _event(1, "B", "stands pat"),
            _event(1, "B", "bets", toCall=0),
            _event(1, "C", "raises", toCall=2, facingActionType="bets"),
            _event(1, "A", "calls", toCall=4, facingActionType="raises", inPosition=True),
            _event(1, "B", "calls", toCall=2, facingActionType="raises"),
            _event(2, "B", "stands pat"),
            _event(2, "A", final_action, numDiscarded=last_count),
            _event(2, "A", "checks", toCall=0),
            _event(2, "B", "checks", toCall=0),
        ],
        with_situations=True,
    )
    call = next(c for c in contexts if c.player_id == "A" and c.facing_action == "raises")
    final = next(c for c in contexts if c.player_id == "A" and c.draw_number == 3)
    assert (call.draw_number, call.cards_drawn, call.facing_player) == (2, 0, "C")
    assert next(s for s in situations if s.action_no == call.action_no).in_position
    assert (final.previous_cards_drawn, final.cards_drawn) == (0, last_count)
    assert call.action_no < final.action_no
    assert next(c for c in contexts if c.player_id == "B" and c.draw_number == 3).cards_drawn == 0


def test_fold_after_raise_has_no_subsequent_draw():
    contexts = _contexts(
        [
            _event(0, "A", "discards", numDiscarded=2),
            _event(0, "B", "stands pat"),
            _event(0, "A", "checks", toCall=0),
            _event(0, "B", "bets", toCall=0),
            _event(0, "C", "raises", toCall=2, facingActionType="bets"),
            _event(0, "A", "folds", toCall=4, facingActionType="raises"),
            _event(1, "B", "discards", numDiscarded=1),
            _event(1, "B", "checks", toCall=0),
        ]
    )
    fold = next(c for c in contexts if c.player_id == "A" and c.facing_action == "raises")
    assert (fold.draw_number, fold.cards_drawn, fold.facing_player) == (1, 2, "C")
    assert not any(c.player_id == "A" and c.draw_number == 2 for c in contexts)


@pytest.mark.parametrize("response", ["raise", "through"])
def test_synthetic_pat_check_persists_without_inventing_legal_rights(response, importer, fresh_db, tmp_path):
    # Derived from the synthetic 5 Card Draw control, with a different action
    # sequence and a distinct hand ID. No fixed-limit profile is supplied.
    fixture = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
    raw = fixture.read_text(encoding="utf-8")
    raw = raw.replace("#4234567890", "#999999991619", 1)
    raw = raw.replace("Player2: discards 3 cards", "Player2: stands pat", 1)
    old = "Player2: checks\nPlayer1: bets $1.00\nPlayer2: calls $1.00"
    new = (
        "Player2: checks\nPlayer1: bets $1.00\nPlayer2: raises $1.00 to $2.00\nPlayer1: calls $1.00"
        if response == "raise"
        else "Player2: checks\nPlayer1: checks"
    )
    assert old in raw
    path = tmp_path / "synthetic-pat.txt"
    path.write_text(raw.replace(old, new, 1), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT HP.street1CheckCallRaiseChance, HP.street1CheckCallDone, HP.street1CheckRaiseDone, "
        "HP.street1CheckRaiseChanceV2, HP.street1CheckRaiseDoneV2 FROM HandsPlayers HP "
        "JOIN Players P ON P.id = HP.playerId WHERE P.name = 'Player2'"
    )
    expected = (1, 0, 1, None, None) if response == "raise" else (0, 0, 0, 0, 0)
    assert cursor.fetchall() == [expected]

    def hud_rows():
        cursor.execute(
            "SELECT HC.street1CheckCallRaiseChance, HC.street1CheckCallDone, HC.street1CheckRaiseDone, "
            "HC.street1CheckRaiseChanceV2, HC.street1CheckRaiseDoneV2 FROM HudCache HC "
            "JOIN Players P ON P.id = HC.playerId WHERE P.name = 'Player2'"
        )
        return cursor.fetchall()

    assert hud_rows() == [expected]
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert hud_rows() == [expected]
