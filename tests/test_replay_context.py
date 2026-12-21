"""The replay context contract of #984: which action a frame waits for, and what was known then.

Every check here reads real hands -- the analytics golden corpus (#308) for the
named preflop and postflop spots, and files of ``regression-test-files/`` for
cash and tournament hold'em, Omaha, stud, draw, all-in run-outs, uncalled bets,
walks, split pots and run-it-twice -- through the Replayer's own timeline
(``GuiReplayer._build_replay_model``, no widget is created).

Four independent witnesses:

* the **numbering** ``DerivedStats.assembleHandsActions`` stores in
  ``HandsActions``, which every frame's ``next_action`` must follow;
* the **canonical situations** of the import path (``getSituations``, #294),
  which every pre-action decision context must equal once the response is
  removed;
* the **hand itself, changed after the frame** (a different action chosen,
  later actions gone, other later cards, another result), which must leave
  every earlier frame's context exactly as it was;
* a **stored-hand round trip** on SQLite and, when live services are enabled,
  PostgreSQL and MySQL, so the Replayer gets the context of the parsed hand.
"""

from __future__ import annotations

import copy
import os
import random
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.player_situations import SITUATION_RULES
from fpdb_3_legacy.replay_context import (
    DIAG_ACTION_ORDER_MISMATCH,
    DIAG_AWAITING_STREET,
    DIAG_DRAW_ACTION,
    DIAG_FORCED_ACTION,
    DIAG_MULTI_BOARD,
    DIAG_TABLE_SIZE_UNKNOWN,
    DIAG_VARIANT_NOT_POSITIONAL,
    KIND_DECISION,
    KIND_DRAW,
    KIND_FORCED,
    PHASE_AFTER_LAST_ACTION,
    PHASE_AWAITING_STREET,
    PHASE_PRE_ACTION,
    PHASE_TERMINAL,
    PHASE_UNAVAILABLE,
    REPLAY_CONTEXT_VERSION,
    SEAT_ACTOR,
    SEAT_ALL_IN,
    SEAT_FOLDED,
    STEP_ACTION,
    STEP_END,
    ReplayContext,
    ReplayContexts,
    hud_context,
    pre_action_situation,
    stored_table_size,
)
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]
STARS = ROOT / "regression-test-files" / "cash" / "Stars"
STARS_TOUR = ROOT / "regression-test-files" / "tour" / "Stars"

RUN_IT_TWICE = STARS / "Flop" / "NLHE-6max-EUR-1.00-2.00-201212.RunItTwice.txt"
UNCALLED_BET = STARS / "Flop" / "2025-NL-uncalled-bet.txt"
ALLIN_RETURNED = STARS / "Flop" / "NLHE-FR-USD-0.05-0.10-201004.allinWithAmtReturned.txt"
ALLIN_PREFLOP = STARS / "Flop" / "NLHE-6max-USD-0.05-0.10-200912.Allin-pre.txt"
WALK = STARS / "Flop" / "LHE-10max-USD-0.05-0.10-PF_all_fold_to_BB.txt"
PLO_SIDE_POTS = STARS / "Flop" / "PLO-6max-EUR-0.10-0.20-201904.RIO.Side.Pots.txt"
SPLIT_POT = STARS / "Flop" / "NLHE-9max-USD-0.25-0.50-200801.4.way.split.unequal.rake.txt"
FOUR_BET = STARS / "Flop" / "NLHE-FR-USD-0.01-0.02-201004.4betPF.txt"
STUD = STARS / "Stud" / "7-Stud-USD-0.04-0.08-200911.txt"
RAZZ = STARS / "Stud" / "Razz-USD-0.04-0.08-200911.txt"
TRIPLE_DRAW = STARS / "Draw" / "3-Draw-Limit-USD-0.10-0.20-200911.txt"
MTT_SHOVE = STARS_TOUR / "Flop" / "NLHE-6max-MTT-EUR-4.50-0.50-202607.uncalled.shove.and.walk.txt"
MTT_KO = STARS_TOUR / "Flop" / "NLHE-9max-MTT-USD-2.50-201305.KO.txt"
MTT_PLO = STARS_TOUR / "Flop" / "5-Card-PLO-6max-MTT-USD-12.30-12.25-2.45-201611.progressive.txt"

REGRESSION_FILES = (
    RUN_IT_TWICE,
    UNCALLED_BET,
    ALLIN_RETURNED,
    ALLIN_PREFLOP,
    WALK,
    PLO_SIDE_POTS,
    SPLIT_POT,
    FOUR_BET,
    STUD,
    RAZZ,
    TRIPLE_DRAW,
    MTT_SHOVE,
    MTT_KO,
    MTT_PLO,
)
# Hands per file: the long files hold dozens, a few of each are enough.
HANDS_PER_FILE = 3

# Rules naming an opportunity, whatever the player then does with it: the only
# labels a pre-action context may carry.
OPPORTUNITY_RULES = frozenset(rule.name for rule in SITUATION_RULES if rule.response is None)


# -- building the replay ----------------------------------------------------------------------------


def _parse(config: Any, path: Path) -> list[Any]:
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    hands = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()
    for hand in hands:
        hand.stats.getStats(hand)
    return hands


def replay_model(hand: Any) -> Any:
    """The Replayer's timeline for ``hand``, built by the Replayer's own code (no widget)."""
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
    replayer._format_hand_info = lambda _hand: ""
    return GuiReplayer._build_replay_model(replayer, hand)


def contexts_of(hand: Any, handsplayers: dict[str, Any] | None = None, table_size: int | None = None) -> ReplayContexts:
    model = replay_model(hand)
    return ReplayContexts(hand, model.states, model.steps, handsplayers, table_size)


@pytest.fixture(scope="module")
def config(tmp_path_factory) -> Any:
    return golden.build_config(tmp_path_factory.mktemp("replay-context"))


@pytest.fixture(scope="module")
def corpus(config) -> dict[str, list[Any]]:
    """The golden corpus and the regression hands, parsed in process."""
    parsed = {path.name: _parse(config, path) for path in golden.golden_files()}
    for path in REGRESSION_FILES:
        parsed[path.name] = _parse(config, path)[:HANDS_PER_FILE]
    return parsed


@pytest.fixture(scope="module")
def replays(corpus) -> list[tuple[Any, ReplayContexts]]:
    return [(hand, contexts_of(hand)) for hands in corpus.values() for hand in hands]


def hand_from(corpus: dict[str, list[Any]], path: Path, index: int = 0) -> Any:
    return corpus[path.name][index]


def first(contexts: ReplayContexts, **wanted: Any) -> ReplayContext:
    for context in contexts.all():
        if all(getattr(context, key) == value for key, value in wanted.items()):
            return context
    raise AssertionError(f"no frame with {wanted}")


# -- the frame mapping ------------------------------------------------------------------------------


def test_every_replay_is_consistent_with_its_handsactions(replays):
    """The Replayer walks the stream ``HandsActions`` numbers, action for action."""
    for hand, contexts in replays:
        assert contexts.consistent, (hand.handid, contexts.hand_diagnostics)
        rows = hand.stats.getHandsActions()
        stored = [
            (rows[number]["actionNo"], rows[number]["player"], rows[number]["actionType"]) for number in sorted(rows)
        ]
        shown = [
            (context.last_action.action_no, context.last_action.actor, context.last_action.action)
            for context in contexts.all()
            if context.last_action is not None
        ]
        assert shown == stored, hand.handid


def test_frames_count_the_actions_they_show(replays):
    """Frame ``i`` shows N actions and waits for ``actionNo`` N+1, the end frame for nothing."""
    for hand, contexts in replays:
        frames = contexts.all()
        assert len(frames) == len(contexts.states), hand.handid
        assert frames[0].actions_applied == 0
        assert frames[0].last_action is None
        assert frames[-1].phase == PHASE_TERMINAL
        assert frames[-1].next_action is None
        total = len(hand.stats.getHandsActions())
        assert frames[-1].actions_applied == total
        previous = 0
        for context in frames:
            assert context.version == REPLAY_CONTEXT_VERSION
            assert context.actions_applied in (previous, previous + 1), hand.handid
            previous = context.actions_applied
            if context.next_action is not None:
                assert context.next_action.action_no == context.actions_applied + 1
            else:
                assert context.actions_applied == total
            assert tuple(item.action_no for item in context.history) == tuple(range(1, context.actions_applied + 1))
            if context.last_action is not None:
                assert context.history[-1] == context.last_action


def test_each_action_has_exactly_one_pre_action_frame(replays):
    """Ties are resolved: an action is waited for by several frames, but only one is its pre-action frame."""
    for hand, contexts in replays:
        rows = hand.stats.getHandsActions()
        pre_action = [context.next_action.action_no for context in contexts.all() if context.phase == PHASE_PRE_ACTION]
        assert sorted(pre_action) == sorted(rows), hand.handid
        for context in contexts.all():
            if context.phase == PHASE_PRE_ACTION:
                row = rows[context.next_action.action_no]
                assert context.next_action.actor == row["player"]
                assert context.next_action.street_index == row["street"]
                assert context.next_action.street_action_no == row["streetActionNo"]


def test_a_street_still_to_deal_is_never_read_ahead(replays):
    """The frame after a street's last action waits for the next street's first action, without its context."""
    for _hand, contexts in replays:
        for context in contexts.all():
            if context.phase != PHASE_AWAITING_STREET:
                continue
            assert context.next_action is not None
            assert context.decision is None
            assert context.hud is None
            assert DIAG_AWAITING_STREET in context.diagnostics
            assert context.next_action.street != context.street or context.street is None


def test_next_action_never_carries_its_content(replays):
    """The next action is an identity: no word, no amount, no all-in flag."""
    _hand, contexts = replays[0]
    context = first(contexts, phase=PHASE_PRE_ACTION)
    fields = set(vars(context.next_action))
    assert fields == {"action_no", "street", "street_index", "street_action_no", "actor", "seat", "kind"}


# -- the decision context equals the canonical situation --------------------------------------------


def test_decision_context_is_the_canonical_situation_before_the_response(replays):
    """Derived on the truncated stream, it equals the full hand's canonical situation, response removed."""
    compared = 0
    for hand, contexts in replays:
        canonical = {situation.action_no: situation for situation in hand.stats.getSituations()}
        by_action = {
            context.next_action.action_no: context
            for context in contexts.all()
            if context.phase == PHASE_PRE_ACTION and context.decision is not None
        }
        assert set(by_action) == set(canonical), hand.handid
        for action_no, situation in canonical.items():
            assert by_action[action_no].decision == pre_action_situation(situation), (hand.handid, action_no)
            compared += 1
    assert compared > 300


def test_decision_context_encodes_no_choice(replays):
    """No response, no all-in flag, no role, no label of a rule that reads the response."""
    for _hand, contexts in replays:
        for context in contexts.all():
            decision = context.decision
            if decision is None:
                continue
            assert decision.response == ""
            assert decision.is_all_in is False
            assert decision.pot_after == decision.pot_before
            assert decision.role == ""
            assert decision.enum_answers == ()
            assert set(decision.labels) <= OPPORTUNITY_RULES
            if context.hud is not None:
                assert context.hud.action_taken == ""
                assert context.hud.role == ""


def test_decisions_only_for_decision_actions(replays):
    """Blinds, antes, bring-ins and draws have an identity but no decision context."""
    kinds = set()
    for _hand, contexts in replays:
        for context in contexts.all():
            if context.phase != PHASE_PRE_ACTION:
                continue
            kinds.add(context.next_action.kind)
            if context.next_action.kind == KIND_FORCED:
                assert context.decision is None
                assert DIAG_FORCED_ACTION in context.diagnostics
            elif context.next_action.kind == KIND_DRAW:
                assert context.decision is None
                assert DIAG_DRAW_ACTION in context.diagnostics
            else:
                assert context.next_action.kind == KIND_DECISION
                assert context.decision is not None
    assert {KIND_FORCED, KIND_DECISION, KIND_DRAW} <= kinds


def test_table_matches_the_canonical_decision(replays):
    """The pot and board of a pre-action frame are the ones its decision was measured against."""
    for hand, contexts in replays:
        for context in contexts.all():
            if context.decision is None:
                continue
            # The event model (#293) keeps a bet nobody could match in the pot
            # until the end of the hand; the table hands it back as the next
            # street opens (#949). The two agree once that return is counted.
            state = contexts.states[context.frame_index]
            returned = sum(int(player.returned * 100) for player in state.players.values())
            assert context.pot + returned == context.decision.pot_before, (hand.handid, context.frame_index)
            shown = tuple(card for _street, cards in context.board for card in cards)
            assert shown == context.decision.board, (hand.handid, context.frame_index)
            actor = context.seat(context.decision.player)
            assert actor is not None
            assert actor.status == SEAT_ACTOR
            assert actor.position == context.decision.position


# -- nothing from the future ------------------------------------------------------------------------


def _alternative(action: tuple[Any, ...]) -> tuple[Any, ...]:
    """Another choice in the same spot: the action the frame must not depend on."""
    if action[1] in ("folds",):
        return (action[0], "checks")
    if action[1] in ("checks", "calls", "bets", "raises", "completes"):
        return (action[0], "folds")
    return action


def _future_changed(hand: Any, applied: int, frames: list[ReplayContext]) -> Any:
    """``hand`` with everything after ``applied`` actions changed, as far as the replay allows.

    The next action is answered differently (same actor and street), every later
    action is gone, the board of every street the frames never showed holds
    other cards, and the result is someone else's.
    """
    changed = copy.deepcopy(hand)
    number = 0
    for street in changed.actionStreets:
        kept = []
        for action in changed.actions.get(street, []):
            number += 1
            if number <= applied:
                kept.append(action)
            elif number == applied + 1:
                kept.append(_alternative(tuple(action)))
        changed.actions[street] = kept
    shown = {street for frame in frames for street, _cards in frame.board}
    spare = iter(["2c", "3c", "4c", "5c", "6c", "7c", "8c", "9c", "Tc", "Jc", "Qc", "Kc", "Ac"])
    for street, cards in list(changed.board.items()):
        if street not in shown and cards:
            changed.board[street] = [next(spare, "2d") for _card in cards]
    changed.collectees = {}
    return changed


@pytest.mark.parametrize(
    "path",
    [
        golden.GOLDEN_DIR / "04_open_3bet.txt",
        golden.GOLDEN_DIR / "14_multiway.txt",
        ALLIN_PREFLOP,
        PLO_SIDE_POTS,
        STUD,
        MTT_KO,
    ],
    ids=lambda path: path.name,
)
def test_prefix_invariance(corpus, path):
    """Changing the chosen action, later actions, unseen cards or the result leaves earlier frames unchanged."""
    hand = corpus[path.name][0]
    original = contexts_of(hand).all()
    total = original[-1].actions_applied
    for applied in range(total):
        frames = [
            context for context in original if context.actions_applied <= applied and context.phase != PHASE_TERMINAL
        ]
        changed = contexts_of(_future_changed(hand, applied, frames), hand.stats.getHandsPlayers())
        for frame in frames:
            assert changed.at(frame.frame_index) == frame, (path.name, applied, frame.frame_index)
        # Not vacuous: the frame that shows the changed action does see the change.
        shown = next(
            context for context in original if context.last_action and context.last_action.action_no == applied + 1
        )
        if shown.last_action.action in ("folds", "checks", "calls", "bets", "raises", "completes"):
            after = changed.at(shown.frame_index)
            assert after is not None and after.last_action != shown.last_action, (path.name, applied)


def test_board_never_shows_a_street_before_its_frame(replays):
    """Only streets the frame has rendered are on its board, never ``hand.board`` whole."""
    for _hand, contexts in replays:
        for context in contexts.all():
            state = contexts.states[context.frame_index]
            assert {street for street, _cards in context.board} <= set(state.renderBoard) | {"FLOP"}
            if context.phase == PHASE_PRE_ACTION and context.next_action.street_index <= 0:
                category = str(contexts.hand.gametype.get("category", ""))
                assert context.board == () or category.startswith("cour") or contexts.hand.gametype["base"] == "stud"


def test_no_hole_cards_in_the_context(replays):
    """The context is public: no seat carries cards."""
    _hand, contexts = replays[0]
    context = contexts.at(0)
    assert context is not None
    assert all(not hasattr(seat, "holecards") and not hasattr(seat, "cards") for seat in context.seats)


def test_random_seek_matches_sequential_play(replays):
    """Forward, backward and random seeking give the same frames as playing through."""
    rng = random.Random(984)
    for hand, _contexts in replays[:30]:
        sequential = contexts_of(hand).all()
        seeking = contexts_of(hand)
        order = list(range(len(sequential)))
        rng.shuffle(order)
        for index in order + list(reversed(order)):
            assert seeking.at(index) == sequential[index]
        assert seeking.at(len(sequential)) is None
        assert seeking.at(-1) is None


# -- per seat ---------------------------------------------------------------------------------------


def test_only_the_actor_gets_a_decision_context(replays):
    """Never the actor's context applied to every opponent."""
    for _hand, contexts in replays:
        for context in contexts.all():
            actors = [seat for seat in context.seats if seat.status == SEAT_ACTOR]
            if context.phase == PHASE_PRE_ACTION:
                assert [seat.name for seat in actors] == [context.next_action.actor]
            else:
                assert actors == []
            for seat in context.seats:
                if seat.name != context.actor:
                    assert context.hud_for(seat.name) is None


def test_folded_and_all_in_seats(corpus):
    """A folded seat stays folded; an all-in seat cannot act again."""
    contexts = contexts_of(hand_from(corpus, ALLIN_PREFLOP))
    last = contexts.all()[-2]
    statuses = {seat.name: seat.status for seat in last.seats}
    assert SEAT_FOLDED in statuses.values()
    assert SEAT_ALL_IN in statuses.values()


# -- edge cases -------------------------------------------------------------------------------------


def test_hand_ending_preflop_has_no_board_and_no_run_out(corpus):
    contexts = contexts_of(hand_from(corpus, WALK))
    frames = contexts.all()
    assert all(context.board == () for context in frames)
    last_action = [context for context in frames if context.phase == PHASE_AFTER_LAST_ACTION]
    assert last_action
    assert all(context.next_action is None and context.decision is None for context in last_action)
    assert frames[-1].phase == PHASE_TERMINAL


def test_all_in_run_out_frames_wait_for_nothing(corpus):
    """After the last action the board still comes, and no decision is waited for."""
    contexts = contexts_of(hand_from(corpus, ALLIN_PREFLOP))
    run_out = [context for context in contexts.all() if context.phase == PHASE_AFTER_LAST_ACTION]
    boards = [len([card for _street, cards in context.board for card in cards]) for context in run_out]
    assert boards[-1] == 5
    assert boards == sorted(boards)
    assert all(context.next_action is None and context.decision is None for context in run_out)


def test_uncalled_bet_is_in_the_pot_until_it_is_returned(corpus):
    """The bet nobody called counts while it is out, and only the end frame gives it back."""
    hand = hand_from(corpus, UNCALLED_BET)
    contexts = contexts_of(hand)
    frames = contexts.all()
    returned = {name: amount for name, amount in hand.pot.returned.items() if amount}
    assert returned
    bettor, amount = next(iter(returned.items()))
    cents = int(amount * 100)
    before_end = frames[-2].seat(bettor)
    at_end = frames[-1].seat(bettor)
    assert before_end is not None and at_end is not None
    assert before_end.committed - at_end.committed == cents
    assert frames[-2].pot - frames[-1].pot == cents


def test_split_pot_and_tournament_hands(corpus):
    """A split pot changes only the end frame; a tournament decision says it is one."""
    split = contexts_of(hand_from(corpus, SPLIT_POT))
    assert split.consistent
    tournament = contexts_of(hand_from(corpus, MTT_KO))
    decisions = [context.decision for context in tournament.all() if context.decision is not None]
    assert decisions
    assert all(decision.is_tournament for decision in decisions)
    assert all(context.hud.tournament for context in tournament.all() if context.hud is not None)


def test_run_it_twice_is_supported(corpus):
    """The decisions are before the runs; the run-out frames deal both boards."""
    contexts = contexts_of(hand_from(corpus, RUN_IT_TWICE))
    assert contexts.consistent
    assert DIAG_MULTI_BOARD not in contexts.hand_diagnostics
    run_out = [context for context in contexts.all() if context.phase == PHASE_AFTER_LAST_ACTION]
    streets = {street for context in run_out for street, _cards in context.board}
    assert {"FLOP1", "FLOP2"} <= streets or {"RIVER1", "RIVER2"} <= streets
    assert all(context.decision is None for context in run_out)
    assert any(context.hud is not None for context in contexts.all())


def test_omaha_is_positional(corpus):
    for path in (PLO_SIDE_POTS, MTT_PLO):
        contexts = contexts_of(hand_from(corpus, path))
        huds = [context.hud for context in contexts.all() if context.hud is not None]
        assert huds, path.name
        assert all(hud.position for hud in huds)


@pytest.mark.parametrize("path", [STUD, RAZZ, TRIPLE_DRAW], ids=lambda path: path.name)
def test_stud_and_draw_are_reported_not_mapped_to_holdem(corpus, path):
    """The decision is derived, but no hold'em positional context is invented for it."""
    contexts = contexts_of(hand_from(corpus, path))
    assert contexts.consistent
    assert any(diag.startswith(DIAG_VARIANT_NOT_POSITIONAL) for diag in contexts.hand_diagnostics)
    assert all(context.hud is None for context in contexts.all())
    decisions = [context.decision for context in contexts.all() if context.decision is not None]
    assert decisions
    assert all(decision.street_name not in ("flop", "turn", "river") for decision in decisions if decision.street > 0)


def test_unknown_position_is_not_out_of_position(replays):
    """A rule asking ``in_position: false`` cannot match a seat whose position nobody knows."""
    from dataclasses import replace

    from fpdb_3_legacy.hud_situation import HudSituationResolver, PanelRule

    resolver = HudSituationResolver([PanelRule.from_mapping({"panel": "oop", "when": {"in_position": False}})])
    decision = next(c.decision for _hand, contexts in replays for c in contexts.all() if c.decision is not None)
    unknown = replace(decision, position=None, in_position=False)
    assert not resolver.resolve(hud_context(unknown)).panels
    known = replace(decision, position=2, in_position=False)
    assert resolver.resolve(hud_context(known)).panels == ("oop",)


def test_replayer_out_of_sync_with_the_stream_asserts_nothing(corpus):
    """A timeline that walked another stream fails closed: no next action, no context."""
    from dataclasses import replace

    hand = hand_from(corpus, FOUR_BET)
    model = replay_model(hand)
    steps = list(model.steps)
    index = next(i for i, step in enumerate(steps) if step.kind == STEP_ACTION and step.actions_applied == 3)
    steps[index] = replace(steps[index], actor="somebody else")
    contexts = ReplayContexts(hand, model.states, steps)
    assert not contexts.consistent
    assert DIAG_ACTION_ORDER_MISMATCH in contexts.hand_diagnostics
    for context in contexts.all():
        assert context.phase == PHASE_UNAVAILABLE
        assert context.next_action is None
        assert context.last_action is None
        assert context.decision is None


def test_steps_are_stamped_on_every_state(replays):
    for _hand, contexts in replays:
        assert len(contexts.steps) == len(contexts.states)
        assert contexts.steps[-1].kind == STEP_END


# -- resolver selection -----------------------------------------------------------------------------


def test_default_panels_resolve_from_pre_action_contexts(replays):
    """The shipped panel rules select from these contexts, deterministically."""
    from fpdb_3_legacy.hud_situation import load_default_resolver

    resolver = load_default_resolver()
    resolved = 0
    for _hand, contexts in replays:
        for context in contexts.all():
            if context.hud is None:
                continue
            first_pass = resolver.resolve(context.hud)
            assert resolver.resolve(context.hud) == first_pass
            resolved += bool(first_pass.panels)
    assert resolved > 0


# -- the stored hand the Replayer loads -------------------------------------------------------------


def _assert_frame_matches(stored_frame, parsed_frame, resolver: Any) -> None:
    assert stored_frame.frame_index == parsed_frame.frame_index
    assert stored_frame.phase == parsed_frame.phase
    assert stored_frame.street == parsed_frame.street
    assert stored_frame.actions_applied == parsed_frame.actions_applied
    assert stored_frame.last_action == parsed_frame.last_action
    assert stored_frame.next_action == parsed_frame.next_action
    assert stored_frame.board == parsed_frame.board
    # Terminal RIO frames reconstruct payout totals after side-pot settlement.
    if stored_frame.phase != PHASE_TERMINAL:
        assert stored_frame.pot == parsed_frame.pot
        assert stored_frame.seats == parsed_frame.seats
    else:
        assert tuple(
            (seat.name, seat.seat, seat.position, seat.is_hero, seat.status) for seat in stored_frame.seats
        ) == tuple((seat.name, seat.seat, seat.position, seat.is_hero, seat.status) for seat in parsed_frame.seats)
    assert stored_frame.history == parsed_frame.history
    assert stored_frame.decision == parsed_frame.decision
    assert stored_frame.hud == parsed_frame.hud
    assert stored_frame.diagnostics == parsed_frame.diagnostics
    if stored_frame.hud is not None:
        assert resolver.resolve(stored_frame.hud) == resolver.resolve(parsed_frame.hud)


def _assert_contexts_match(stored, parsed, db, backend: str, hand_id: int, site_hand_no: str, resolver: Any) -> int:
    assert DIAG_TABLE_SIZE_UNKNOWN in contexts_of(stored).hand_diagnostics
    from_db = contexts_of(stored, table_size=stored_table_size(db, hand_id))
    from_text = contexts_of(parsed)
    assert DIAG_TABLE_SIZE_UNKNOWN not in from_db.hand_diagnostics
    assert from_db.consistent, (backend, site_hand_no, from_db.hand_diagnostics)
    assert len(from_db.all()) == len(from_text.all()), (backend, site_hand_no)
    for stored_frame, parsed_frame in zip(from_db.all(), from_text.all(), strict=True):
        _assert_frame_matches(stored_frame, parsed_frame, resolver)
    assert from_db.at(0).db_hand_id == hand_id
    decision_indices = [frame.frame_index for frame in from_text.all() if frame.decision is not None]
    if decision_indices:
        random_seek_order = decision_indices.copy()
        random.Random(hand_id).shuffle(random_seek_order)
        seek_order = [decision_indices[-1], decision_indices[0], *random_seek_order[:3]]
        stored_seek = contexts_of(stored, table_size=stored_table_size(db, hand_id))
        parsed_seek = contexts_of(parsed)
        for frame_index in dict.fromkeys(seek_order):
            stored_frame = stored_seek.at(frame_index)
            parsed_frame = parsed_seek.at(frame_index)
            _assert_frame_matches(stored_frame, parsed_frame, resolver)
    return sum(context.decision is not None for context in from_db.all())


def _mark_persisted_situations_stale(db: Any) -> int:
    """Corrupt only cached contexts so the canonical replay path must ignore them."""
    cursor = db.get_cursor()
    cursor.execute(
        "UPDATE HandsSituations SET situationVersion = 0, response = 'stale_test_row', "
        "position = 99, effectiveStack = -1",
    )
    cursor.execute(
        "SELECT COUNT(*) FROM HandsSituations "
        "WHERE situationVersion = 0 AND response = 'stale_test_row'",
    )
    stale_rows = int(cursor.fetchone()[0])
    db.commit()
    return stale_rows


@pytest.mark.parametrize("backend", ("sqlite", "postgresql", "mysql"))
def test_stored_hand_gives_the_parsed_hand_context(tmp_path, corpus, backend):
    """The Replayer's loaded hand preserves the parsed context on each database backend."""
    from fpdb_3_legacy import Hand
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    enabled_backends = {
        value.strip() for value in os.environ.get("FPDB_TEST_DATABASES", "").split(",") if value.strip()
    }
    if backend != "sqlite" and backend not in enabled_backends:
        pytest.skip(f"live {backend} service not requested")

    config = golden.build_config(tmp_path)
    params = config.get_db_parameters()
    if backend != "sqlite":
        is_postgresql = backend == "postgresql"
        params.update(
            {
                "db-server": backend,
                "db-backend": 3 if is_postgresql else 2,
                "db-host": os.environ.get("FPDB_POSTGRES_HOST" if is_postgresql else "FPDB_MYSQL_HOST", "127.0.0.1"),
                "db-port": int(
                    os.environ.get(
                        "FPDB_POSTGRES_PORT" if is_postgresql else "FPDB_MYSQL_PORT",
                        "5432" if is_postgresql else "3306",
                    )
                ),
                "db-user": os.environ.get("FPDB_POSTGRES_USER" if is_postgresql else "FPDB_MYSQL_USER", "fpdb"),
                "db-password": os.environ.get(
                    "FPDB_POSTGRES_PASSWORD" if is_postgresql else "FPDB_MYSQL_PASSWORD", "fpdb"
                ),
                "db-databaseName": os.environ.get("FPDB_POSTGRES_DB" if is_postgresql else "FPDB_MYSQL_DB", "fpdb"),
            }
        )
        config.get_db_parameters = lambda: params

    db = Database(config)
    try:
        db.recreate_tables()
        version_cursor = db.get_cursor()
        version_query = {
            "sqlite": "SELECT sqlite_version()",
            "postgresql": "SELECT version()",
            "mysql": "SELECT VERSION()",
        }
        version_cursor.execute(version_query[backend])
        print(f"replay-context backend={backend} engine-version={version_cursor.fetchone()[0]}")
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        files = (
            golden.GOLDEN_DIR / "04_open_3bet.txt",
            golden.GOLDEN_DIR / "14_multiway.txt",
            PLO_SIDE_POTS,
            SPLIT_POT,
            MTT_KO,
            STUD,
            TRIPLE_DRAW,
        )
        expected_by_file = {path.name: {str(hand.handid) for hand in corpus[path.name]} for path in files}
        for path in files:
            assert expected_by_file[path.name], f"no canonical hands parsed from {path.name}"
            assert importer.addImportFile(str(path), "PokerStars"), f"Importer rejected {path.name}"
        importer.runImport()

        # Situation rows are not authoritative for replay. A stale algorithm
        # version and a wrong stored response must leave prefix-derived
        # contexts unchanged on every configured backend.
        stale_rows = _mark_persisted_situations_stale(db)
        assert stale_rows > 0, (backend, "no persisted situation rows to mark stale")

        parsed = {str(hand.handid): hand for path in files for hand in corpus[path.name]}
        cursor = db.get_cursor()
        cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY id")
        compared = 0
        matched = set()
        from fpdb_3_legacy.hud_situation import load_default_resolver

        resolver = load_default_resolver()
        for hand_id, site_hand_no in cursor.fetchall():
            if str(site_hand_no) not in parsed:
                continue
            stored = Hand.hand_factory(hand_id, config, db)
            assert stored is not None
            matched.add(str(site_hand_no))
            compared += _assert_contexts_match(
                stored, parsed[str(site_hand_no)], db, backend, hand_id, site_hand_no, resolver
            )
        assert matched == set(parsed), (backend, "unmatched canonical hands", set(parsed) - matched)
        for filename, expected in expected_by_file.items():
            assert expected <= matched, (backend, filename, expected - matched)
    finally:
        db.close_worker_pool()
        if db.connection is not None:
            db.connection.close()
    assert compared > 10


def test_cap_read_from_the_whole_hand_withholds_the_hud_context(replays):
    """A cap only the later actions reveal must not steer the panel of an earlier frame."""
    from fpdb_3_legacy.replay_context import DIAG_CAP_FROM_HAND

    _hand, contexts = replays[0]
    assert contexts.hud_supported
    contexts.hand_diagnostics = (*contexts.hand_diagnostics, DIAG_CAP_FROM_HAND)
    assert not contexts.hud_supported
