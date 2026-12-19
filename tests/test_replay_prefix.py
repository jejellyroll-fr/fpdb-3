"""The visible prefix of a hand cut immediately before a selected decision (#1113).

The renderer is the Replayer's own timeline (``GuiReplayer._build_replay_model``,
no widget) over real parsed hands, so the frame mapping under test is the one
the desktop uses. The export path is the #1111 allowlist (:mod:`replay_share`).
"""

from __future__ import annotations

import copy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.replay_context import KIND_DRAW, ReplayContexts
from fpdb_3_legacy.replay_prefix import (
    DecisionCutoff,
    PrefixRefused,
    decision_cutoff,
    prefix_hand,
    prefix_view,
)
from fpdb_3_legacy.replay_share import (
    ExportRefused,
    build_export_view,
    export_metadata,
    export_view_to_json,
    render_export,
    suggested_filename,
)
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]
STARS = ROOT / "regression-test-files" / "cash" / "Stars"

HOLDEM = STARS / "Flop" / "NLHE-9max-USD-0.25-0.50-200801.4.way.split.unequal.rake.txt"
ALLIN_PREFLOP = STARS / "Flop" / "NLHE-6max-USD-0.05-0.10-200912.Allin-pre.txt"
STUD = STARS / "Stud" / "7-Stud-USD-0.04-0.08-200911.txt"
STUD_HI_LO = STARS / "Stud" / "7-StudHL-USD-0.04-0.08-200911.txt"
TRIPLE_DRAW = STARS / "Draw" / "3-Draw-Limit-USD-0.10-0.20-200911.txt"
CASHOUT = STARS / "Flop" / "6-Card-PLO-6max-USD-0.05-0.10-202111.cash.out.txt"
RUN_IT_TWICE = STARS / "Flop" / "NLHE-6max-EUR-1.00-2.00-201212.RunItTwice.txt"


# -- building hands and timelines -----------------------------------------------------------------


@pytest.fixture(scope="module")
def config(tmp_path_factory: Any) -> Any:
    return golden.build_config(tmp_path_factory.mktemp("replay-prefix"))


def parse(config: Any, path: Path, index: int = 0) -> Any:
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    hand = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()[index]
    hand.stats.getStats(hand)
    return hand


def replay_model(hand: Any) -> Any:
    """The Replayer's timeline for ``hand``, built by the Replayer's own code (no widget)."""
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
    replayer._format_hand_info = lambda _hand: ""
    return GuiReplayer._build_replay_model(replayer, hand)


def contexts_of(hand: Any, model: Any = None) -> ReplayContexts:
    model = model or replay_model(hand)
    return ReplayContexts(hand, model.states, model.steps)


def frame_waiting(contexts: ReplayContexts, **wanted: Any) -> Any:
    """The first frame whose next action matches every wanted attribute."""
    for context in contexts.all():
        next_action = context.next_action
        if next_action is not None and all(getattr(next_action, key) == value for key, value in wanted.items()):
            return context
    raise AssertionError(f"no frame waiting for {wanted}")


def cutoff_at(hand: Any, model: Any, context: Any) -> DecisionCutoff:
    return decision_cutoff(hand, model.states, model.steps, context.frame_index)


# -- the frame mapping ------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [HOLDEM, STUD, TRIPLE_DRAW], ids=lambda p: p.name)
def test_cutoff_maps_each_frame_to_the_action_it_waits_for(config: Any, path: Path) -> None:
    hand = parse(config, path)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    assert contexts.consistent
    order = [str(street) for street in hand.allStreets]
    checked = 0
    for context in contexts.all():
        if context.next_action is None:
            continue
        cutoff = cutoff_at(hand, model, context)
        assert cutoff.action_no == context.next_action.action_no
        assert cutoff.street == context.next_action.street
        assert cutoff.actor == context.next_action.actor
        assert cutoff.actions_applied == cutoff.action_no - 1
        assert cutoff.streets == tuple(order[: order.index(cutoff.street) + 1])
        assert cutoff.frame_index == context.frame_index
        checked += 1
    assert checked > 0


# -- what the prefix shows -------------------------------------------------------------------------


def test_prefix_shows_only_the_actions_before_the_cutoff(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="TURN", street_action_no=1)
    cutoff = cutoff_at(hand, model, context)
    view = prefix_view(hand, cutoff)

    taken = sum(len(street.actions) for street in view.streets)
    assert taken == cutoff.action_no - 1
    assert [street.street for street in view.streets] == list(cutoff.streets)
    # The cutoff street is a phase marker: it opens with its board and no action yet.
    last = view.streets[-1]
    assert last.street == "TURN" and not last.actions and last.board == ("Kd",)
    # The kept streets read exactly as the whole hand's export reads them.
    full = build_export_view(hand)
    for prefix_street, full_street in zip(view.streets, full.streets, strict=False):
        assert prefix_street.board == full_street.board
        assert [a.word for a in prefix_street.actions] == [a.word for a in full_street.actions][
            : len(prefix_street.actions)
        ]


def test_prefix_excludes_the_ending(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    context = frame_waiting(contexts_of(hand, model), street="RIVER", street_action_no=1)
    cutoff = cutoff_at(hand, model, context)
    view = prefix_view(hand, cutoff)
    assert not view.winnings
    assert not view.returned
    assert not view.showdown
    assert view.total_pot is None
    text = render_export(view)
    assert "collects" not in text
    assert hand.collectees  # the whole hand did have a winner; the prefix must not


def test_prefix_drops_the_future_board(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)

    preflop = frame_waiting(contexts, street="PREFLOP", street_action_no=1)
    prefix = prefix_hand(hand, cutoff_at(hand, model, preflop))
    assert set(prefix.board) <= {"BLINDSANTES", "PREFLOP"}
    assert hand.board.get("FLOP")  # the whole hand did deal a flop

    turn = frame_waiting(contexts, street="TURN", street_action_no=1)
    prefix = prefix_hand(hand, cutoff_at(hand, model, turn))
    assert set(prefix.board) == {"BLINDSANTES", "PREFLOP", "FLOP", "TURN"}
    assert "RIVER" not in prefix.board


def test_first_and_last_actions(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    total = len(contexts.stream)

    first = frame_waiting(contexts, action_no=1)
    cutoff = cutoff_at(hand, model, first)
    assert cutoff.action_no == 1
    prefix = prefix_hand(hand, cutoff)
    assert all(not actions for actions in prefix.actions.values())
    assert prefix_view(hand, cutoff).streets  # the deal street still opens as a phase marker

    last = frame_waiting(contexts, action_no=total)
    cutoff = cutoff_at(hand, model, last)
    view = prefix_view(hand, cutoff)
    assert sum(len(street.actions) for street in view.streets) == total - 1


# -- stud: sixth street, face-up cards only ---------------------------------------------------------


def test_stud_prefix_keeps_only_face_up_cards(config: Any) -> None:
    hand = parse(config, STUD, index=1)  # a hand that reached SEVENTH and a showdown
    assert hand.holecards.get("SEVENTH") and hand.shown
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="SIXTH", street_action_no=1)
    cutoff = cutoff_at(hand, model, context)
    prefix = prefix_hand(hand, cutoff)

    assert set(prefix.holecards) <= {"THIRD", "FOURTH", "FIFTH", "SIXTH"}
    hero = hand.hero
    for rows in prefix.holecards.values():
        for name, held in rows.items():
            if name == hero:
                assert held[1]  # the hero keeps their own down cards
            else:
                assert held[1] == []  # opponents keep no down card
                assert len(held[0]) == 1  # exactly the street's face-up card
    view = prefix_view(hand, cutoff)
    assert not view.showdown and not view.winnings
    # The kept streets read exactly as the whole hand's export reads them.
    full = build_export_view(hand)
    for prefix_street, full_street in zip(view.streets, full.streets, strict=False):
        assert prefix_street.reveals == full_street.reveals
        assert [a.word for a in prefix_street.actions] == [a.word for a in full_street.actions][
            : len(prefix_street.actions)
        ]


def test_stud8_sixth_street(config: Any) -> None:
    hand = parse(config, STUD_HI_LO)
    assert hand.gametype.get("category") == "studhilo"
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="SIXTH")
    cutoff = cutoff_at(hand, model, context)
    assert cutoff.street == "SIXTH"
    prefix = prefix_hand(hand, cutoff)
    assert "SEVENTH" not in prefix.holecards
    view = prefix_view(hand, cutoff)
    assert view.category == "studhilo"
    assert not view.winnings and view.total_pot is None


# -- draw: the exchange -----------------------------------------------------------------------------


def test_draw_exchange_cut_before_the_discards(config: Any) -> None:
    hand = parse(config, TRIPLE_DRAW)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="DRAWONE", kind=KIND_DRAW)
    cutoff = cutoff_at(hand, model, context)
    assert cutoff.kind == KIND_DRAW
    prefix = prefix_hand(hand, cutoff)

    assert prefix.allStreets == ["BLINDSANTES", "DEAL", "DRAWONE"]
    assert list(prefix.holecards) == ["DEAL"]  # no replacement, no showdown filing
    assert list(prefix.holecards["DEAL"]) == [hand.hero]
    assert not prefix.discards  # no discard has happened yet
    assert not prefix.actions["DRAWONE"]  # the exchange itself is the future
    view = prefix_view(hand, cutoff)
    assert [street.street for street in view.streets] == ["BLINDSANTES", "DEAL", "DRAWONE"]
    assert not view.streets[-1].actions
    assert not view.winnings and not view.showdown


# -- all-in run-outs and refusals -------------------------------------------------------------------


def test_all_in_runout_frames_are_refused(config: Any) -> None:
    hand = parse(config, ALLIN_PREFLOP)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    waiting = [c for c in contexts.all() if c.next_action is None]
    assert waiting  # the run-out frames wait for nothing
    for context in waiting:
        with pytest.raises(PrefixRefused, match="waits for no action"):
            cutoff_at(hand, model, context)


def test_all_in_prefix_drops_the_runout_board(config: Any) -> None:
    hand = parse(config, ALLIN_PREFLOP)
    assert hand.board.get("FLOP")  # the run-out was dealt
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="PREFLOP")
    cutoff = cutoff_at(hand, model, context)
    prefix = prefix_hand(hand, cutoff)
    assert set(prefix.board) <= {"BLINDSANTES", "PREFLOP"}
    assert not prefix_view(hand, cutoff).winnings


def test_ambiguous_mappings_are_refused(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="FLOP", street_action_no=1)

    with pytest.raises(PrefixRefused, match="does not exist"):
        decision_cutoff(hand, model.states, model.steps, 10_000)

    with pytest.raises(PrefixRefused, match="waits for no action"):
        decision_cutoff(hand, model.states, model.steps, len(model.states) - 1)  # the end frame

    with pytest.raises(PrefixRefused, match="disagrees"):
        decision_cutoff(hand, model.states[:-1], model.steps, context.frame_index)  # steps out of sync

    tampered = list(model.steps)
    action_steps = [i for i, step in enumerate(tampered) if step.kind == "action"]
    index = action_steps[0]
    tampered[index] = replace(tampered[index], actor="NotASeatedPlayer")  # same actions_applied, wrong identity
    with pytest.raises(PrefixRefused, match="disagrees"):
        decision_cutoff(hand, model.states, tampered, context.frame_index)

    cutoff = cutoff_at(hand, model, context)
    alien = DecisionCutoff(
        action_no=cutoff.action_no,
        street="NOWHERE",
        street_index=0,
        street_action_no=1,
        actor=cutoff.actor,
        seat=cutoff.seat,
        kind=cutoff.kind,
        frame_index=cutoff.frame_index,
        phase=cutoff.phase,
        actions_applied=cutoff.actions_applied,
        streets=cutoff.streets,
        diagnostics=(),
    )
    with pytest.raises(PrefixRefused, match="street order"):
        prefix_hand(hand, alien)


# -- different endings, same prefix ------------------------------------------------------------------


def _alternative(action: tuple[Any, ...]) -> tuple[Any, ...]:
    """Another choice in the same spot: the action the prefix must not depend on."""
    if action[1] in ("folds",):
        return (action[0], "checks")
    if action[1] in ("checks", "calls", "bets", "raises", "completes"):
        return (action[0], "folds")
    return action


def _changed_ending(hand: Any, cutoff: DecisionCutoff) -> Any:
    """``hand`` with everything after the cutoff changed: the cutoff action answered
    differently, later actions gone, unseen board cards replaced, the result given
    to someone else. Everything before the cutoff action is untouched."""
    changed = copy.deepcopy(hand)
    number = 0
    for street in changed.actionStreets:
        kept = []
        for action in changed.actions.get(street, []):
            number += 1
            if number < cutoff.action_no:
                kept.append(action)
            elif number == cutoff.action_no:
                kept.append(_alternative(tuple(action)))
        changed.actions[street] = kept
    for street in list(changed.board):
        if street not in cutoff.streets and changed.board[street]:
            changed.board[street] = ["2c" if card != "2c" else "3c" for card in changed.board[street]]
    if changed.collectees:
        winner = next(iter(changed.collectees))
        other = next(str(p[1]) for p in changed.players if str(p[1]) != winner)
        changed.collectees = {other: changed.collectees[winner]}
        changed.collected = [[other, "1.00"]]
    changed.shown = set()
    return changed


def test_different_endings_yield_equal_prefixes(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="TURN", street_action_no=1)
    cutoff = cutoff_at(hand, model, context)

    changed = _changed_ending(hand, cutoff)
    changed_model = replay_model(changed)
    changed_contexts = ReplayContexts(changed, changed_model.states, changed_model.steps, hand.stats.getHandsPlayers())
    changed_frame = frame_waiting(changed_contexts, action_no=cutoff.action_no)
    changed_cutoff = decision_cutoff(changed, changed_model.states, changed_model.steps, changed_frame.frame_index)

    # Captions and navigation: the cutoff records and the phase markers are equal.
    assert changed_cutoff == cutoff
    prefix = prefix_hand(hand, cutoff)
    changed_prefix = prefix_hand(changed, changed_cutoff)
    assert changed_prefix.allStreets == prefix.allStreets
    assert changed_prefix.actionStreets == prefix.actionStreets
    # The public content is equal, while the whole hands plainly differ.
    assert prefix_view(changed, changed_cutoff) == prefix_view(hand, cutoff)
    assert render_export(prefix_view(changed, changed_cutoff)) == render_export(prefix_view(hand, cutoff))
    assert build_export_view(changed) != build_export_view(hand)


# -- ending payouts and flags ------------------------------------------------------------------------


def test_post_decision_cashout_payout_is_absent_and_inert(config: Any) -> None:
    """A payout after the decision stays out of the prefix and out of the export."""
    hand = parse(config, CASHOUT)
    assert hand.cashOutAmounts  # the hand really carries an insurance payout
    with pytest.raises(ExportRefused, match="cash-out"):
        build_export_view(hand)  # the whole-hand export refuses it: non-vacuous
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="FLOP", street_action_no=1)  # before the showdown payout
    cutoff = cutoff_at(hand, model, context)

    prefix = prefix_hand(hand, cutoff)
    assert not prefix.cashOutAmounts  # (a) the payout is absent from the prefix
    assert not prefix.splashWinnings

    # (b) the text path behaves identically with and without the later payout.
    twin = copy.deepcopy(hand)
    twin.cashOutAmounts = {}
    twin.splashWinnings = {}
    assert prefix_view(hand, cutoff) == prefix_view(twin, cutoff)
    assert render_export(prefix_view(hand, cutoff)) == render_export(prefix_view(twin, cutoff))
    assert "6.63" not in render_export(prefix_view(hand, cutoff))  # no payout amount leaks

    splashed = copy.deepcopy(twin)
    splashed.splashWinnings = {hand.hero: Decimal("3.50")}  # a splash payout after the decision
    assert not prefix_hand(splashed, cutoff).splashWinnings
    assert prefix_view(splashed, cutoff) == prefix_view(twin, cutoff)


def test_run_it_twice_flag_follows_the_prefix_streets(config: Any) -> None:
    """runItTimes is set when the runs are dealt: a prefix before them must not carry it."""
    hand = parse(config, RUN_IT_TWICE)
    assert hand.runItTimes == 2  # the whole hand ran it twice
    model = replay_model(hand)
    contexts = contexts_of(hand, model)
    context = frame_waiting(contexts, street="PREFLOP")  # before the runs are dealt
    cutoff = cutoff_at(hand, model, context)
    prefix = prefix_hand(hand, cutoff)

    assert prefix.allStreets == ["BLINDSANTES", "PREFLOP"]  # no numbered run street reached
    assert prefix.runItTimes == 0  # derived from the prefix, not copied from the ending
    view = prefix_view(hand, cutoff)  # must not refuse on the later run
    assert [street.street for street in view.streets] == ["BLINDSANTES", "PREFLOP"]


# -- hygiene -----------------------------------------------------------------------------------------


def test_prefix_does_not_mutate_the_hand(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    context = frame_waiting(contexts_of(hand, model), street="FLOP", street_action_no=1)
    snapshot = {
        key: copy.deepcopy(getattr(hand, key))
        for key in (
            "actions",
            "board",
            "holecards",
            "discards",
            "collectees",
            "collected",
            "shown",
            "totalpot",
            "players",
        )
    }
    cutoff = cutoff_at(hand, model, context)
    prefix_view(hand, cutoff)
    for key, before in snapshot.items():
        assert getattr(hand, key) == before, key


def test_prefix_carries_no_private_identifiers() -> None:
    from types import SimpleNamespace

    hand = SimpleNamespace(
        gametype={"limitType": "nl", "base": "hold", "category": "holdem", "type": "ring", "currency": "USD"},
        players=[[1, "Alice", "100.00"], [2, "Bob", "100.00"]],
        sitout=set(),
        hero="Alice",
        buttonpos=1,
        maxseats=2,
        handText="SECRET HISTORY TEXT",
        handid="SECRET-HAND-ID",
        sitename="SecretSite",
        allStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
        actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
        holeStreets=["PREFLOP"],
        actions={
            "BLINDSANTES": [
                ("Alice", "small blind", Decimal("0.50"), False),
                ("Bob", "big blind", Decimal("1.00"), False),
            ],
            "PREFLOP": [("Alice", "calls", Decimal("0.50"), False), ("Bob", "checks")],
            "FLOP": [("Bob", "bets", Decimal("2.00"), False), ("Alice", "calls", Decimal("2.00"), False)],
        },
        board={"BLINDSANTES": [], "PREFLOP": [], "FLOP": ["As", "Ks", "2d"]},
        holecards={"PREFLOP": {"Alice": [[], ["Ah", "Kh"]], "Bob": [[], ["2s", "2c"]]}},
        shown={"Bob"},
        mucked=set(),
        discards={},
        pot=SimpleNamespace(stp=Decimal("0"), returned={"Bob": Decimal("1.00")}),
        collected=[["Bob", "5.00"]],
        collectees={"Bob": Decimal("5.00")},
        totalpot=Decimal("5.00"),
        totalcollected=Decimal("5.00"),
        sym="$",
        sb=Decimal("0.50"),
        bb=Decimal("1.00"),
        runItTimes=0,
        cashOutAmounts={},
        splashWinnings={},
    )
    cutoff = DecisionCutoff(
        action_no=3,
        street="PREFLOP",
        street_index=0,
        street_action_no=1,
        actor="Alice",
        seat=1,
        kind="decision",
        frame_index=0,
        phase="pre_action",
        actions_applied=2,
        streets=("BLINDSANTES", "PREFLOP"),
        diagnostics=(),
    )
    prefix = prefix_hand(hand, cutoff)
    assert not hasattr(prefix, "handid") and not hasattr(prefix, "sitename")
    assert prefix.handText == ""
    assert not prefix.shown and prefix.totalpot is None and not prefix.pot.returned
    assert "Bob" not in prefix.holecards.get("PREFLOP", {})  # the opponent's down cards are gone
    assert prefix.holecards["PREFLOP"]["Alice"] == [[], ["Ah", "Kh"]]
    assert set(prefix.board) == {"BLINDSANTES", "PREFLOP"}  # the flop is the future

    view = prefix_view(hand, cutoff)
    outputs = [
        render_export(view),
        export_view_to_json(view),
        str(export_metadata(view)),
        suggested_filename(view, "txt"),
    ]
    for output in outputs:
        assert "SECRET" not in output and "SecretSite" not in output
    assert "2s" not in outputs[0] and "2c" not in outputs[0]  # no opponent hole card leaks
