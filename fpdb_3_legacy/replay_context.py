"""What is known before each replayed action: the replay context contract (#984).

The dynamic replay HUD (#983) shows, for a frame of the Replayer, each player's
historical tendencies *in the spot the frame is about*. That needs one fact the
Replayer never had to state: which action of the hand a frame is waiting for,
and what was known at that instant -- and nothing that only became known later.

This module states it, without Qt and without a second poker engine:

* the **frame mapping** comes from the Replayer's own timeline. Every replay
  state is stamped with a :class:`ReplayStep` (phase start, action, end of hand)
  and the number of actions applied so far, so frame ``i`` means "after N
  actions" and the next action is ``actionNo`` N+1 -- the hand-wide number
  ``DerivedStats.assembleHandsActions`` gives the same action in
  ``HandsActions``;
* the **decision context** is the canonical :class:`PlayerSituation` (#294),
  derived by the canonical walks (``action_events`` #293 then
  ``player_situations``) over a **truncated stream**: the actions before the
  decision, the board dealt so far, and a neutral stand-in for the action not
  yet chosen. Every field that encodes the choice (the response, the all-in
  flag, the pot after it, the role, the labels that read the response) is then
  blanked and the situation re-named by the rule table, so a pre-action context
  cannot depend on the action it precedes;
* the **table** (board, pot, stacks, who is still in) is read from the frame's
  replay state, keeping only what the frame shows: the board of the streets
  already dealt, never the whole ``hand.board``, and no hole cards at all.

Anything the contract cannot establish is reported in ``diagnostics`` and left
unknown rather than guessed. The vocabulary, the phases and the refusals are
documented in ``docs/replay-context.md``.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

from fpdb_3_legacy.action_events import (
    FORCED_ACTIONS,
    WPN_SITENAME,
    action_chips,
    chips_to_cents,
    position_code,
)
from fpdb_3_legacy.hud_situation import HudSituationContext
from fpdb_3_legacy.player_situations import DECISION_ACTIONS, PlayerSituation, classify, enumerate_situations

#: Bumped whenever a field changes meaning, so a consumer can refuse a context
#: it was not written for.
REPLAY_CONTEXT_VERSION = 1

# -- the Replayer's timeline ------------------------------------------------

#: A replay state opening a street (or a group of parallel bomb-pot streets).
STEP_PHASE = "phase"
#: A replay state showing one action just applied.
STEP_ACTION = "action"
#: The last replay state: pots pushed, uncalled bets returned.
STEP_END = "end"

# -- what a frame is waiting for --------------------------------------------

#: The very next replay step applies ``next_action``: its context is complete.
PHASE_PRE_ACTION = "pre_action"
#: Actions remain, but a street opens first (cards to deal): the decision
#: context would need cards the frame has not shown, so it is not given.
PHASE_AWAITING_STREET = "awaiting_street"
#: Every action is applied; the frame is a run-out or the last action itself.
PHASE_AFTER_LAST_ACTION = "after_last_action"
#: The end-of-hand frame.
PHASE_TERMINAL = "terminal"
#: The timeline and the hand's action stream disagree: nothing is asserted.
PHASE_UNAVAILABLE = "unavailable"

# -- what kind of action comes next -----------------------------------------

#: A blind, an ante, a bring-in, a straddle: money nobody chose to put in.
KIND_FORCED = "forced"
#: Fold, check, call, bet, raise or complete: the spot a HUD is about.
KIND_DECISION = "decision"
#: A draw (discards / stands pat): no situation model exists for it.
KIND_DRAW = "draw"
#: Anything else the parsers record (a cash-out, an unknown word).
KIND_OTHER = "other"

DRAW_ACTIONS = frozenset({"discards", "stands pat"})

# -- where each seat stands --------------------------------------------------

#: The seat whose decision is next. The only one given a decision context.
SEAT_ACTOR = "actor"
#: Still in the hand, with chips behind, not acting now.
SEAT_IN_HAND = "in_hand"
#: Still in the hand, nothing behind: cannot act again.
SEAT_ALL_IN = "all_in"
#: Out of the hand.
SEAT_FOLDED = "folded"

#: The word standing in for the action not chosen yet. Any decision word gives
#: the same pre-action facts (only forced words change the price); a check puts
#: no chips in, so nothing after it can depend on an amount nobody chose.
PROBE_ACTION = "checks"

# -- diagnostics ------------------------------------------------------------

DIAG_STEPS_OUT_OF_SYNC = "steps_out_of_sync"
DIAG_ACTION_ORDER_MISMATCH = "action_order_mismatch"
DIAG_ACTION_COUNT_MISMATCH = "action_count_mismatch"
DIAG_POSITIONS_UNKNOWN = "positions_unknown"
DIAG_VARIANT_NOT_POSITIONAL = "variant_not_positional"
DIAG_MULTI_BOARD = "multi_board"
DIAG_CAP_FROM_HAND = "cap_known_from_hand"
DIAG_AWAITING_STREET = "awaiting_street"
DIAG_FORCED_ACTION = "forced_action"
DIAG_DRAW_ACTION = "draw_action_not_modelled"
DIAG_OTHER_ACTION = "action_not_modelled"
DIAG_NO_SITUATION = "situation_not_derived"
DIAG_TABLE_SIZE_UNKNOWN = "table_size_unknown"

# Streets of a run-it-twice/three or double-board hand: board, never betting.
_NUMBERED_STREETS = frozenset(f"{street}{run}" for street in ("FLOP", "TURN", "RIVER") for run in (1, 2, 3))
# The minimum length of an action tuple carrying the all-in flag last
# (``DerivedStats.assembleHandsActions`` reads ``act[-1]`` from here on).
_MIN_ACTION_LENGTH_FOR_ALLIN = 4


@dataclass(frozen=True)
class ReplayStep:
    """What one replay state is, stamped by the Replayer when it builds it.

    ``actions_applied`` counts the actions of the hand already applied when the
    state is shown, so an action step carries the ``actionNo`` it shows. The
    action's own street, actor and word are kept only so the contract can check
    that the Replayer walked the same stream ``HandsActions`` numbers -- they
    are never exposed as the *next* action.
    """

    kind: str
    group_index: int
    street: str | None
    actions_applied: int
    action_street: str | None = None
    actor: str | None = None
    action: str | None = None


@dataclass(frozen=True)
class NextAction:
    """Which action of the hand comes next -- its identity, never its content.

    ``action_no`` and ``street_action_no`` are the ``HandsActions`` keys;
    ``street_index`` is the pipeline's street number (-1 blinds and antes, 0 the
    first betting round, then 1, 2, ...). The word, the amount and the all-in
    flag of the action are deliberately absent: they are the future.
    """

    action_no: int
    street: str
    street_index: int
    street_action_no: int
    actor: str
    seat: int | None
    kind: str


@dataclass(frozen=True)
class TakenAction:  # pylint: disable=too-many-instance-attributes  # one record per action
    """One action already shown, as the history of a frame lists it.

    ``amount`` is the chips it put in, in cents (a raise counts the raise and
    the call it contains); ``all_in`` is the parser's flag.
    """

    action_no: int
    street: str
    street_index: int
    actor: str
    seat: int | None
    action: str
    amount: int
    all_in: bool


@dataclass(frozen=True)
class SeatContext:
    """One seat at the frame: where it stands, and nothing it has not shown.

    Money is in cents. ``committed`` is what left the stack in this hand so
    far, uncalled bets already returned excluded. ``position`` is the
    ``HandsPlayers`` code the event rows use (0 button, 1 cutoff, ..., -1 small
    blind, -2 big blind), ``None`` when no position is known. No hole cards:
    the context is public information plus what the actor's situation needs.
    """

    name: str
    seat: int | None
    position: int | None
    is_hero: bool
    status: str
    stack: int
    committed: int


@dataclass(frozen=True)
class ReplayContext:  # pylint: disable=too-many-instance-attributes  # a frame is one record
    """What one replay frame knows: the contract of #984.

    * ``frame_index`` is the Replayer's slider value; ``actions_applied`` the
      number of actions the frame shows as taken.
    * ``last_action`` is the action the frame shows just taken (post-action),
      ``next_action`` the one it waits for (pre-action), either may be ``None``.
    * ``phase`` says whether the decision context is given (``pre_action``) or
      why not.
    * ``decision`` is the actor's canonical situation with every field that
      encodes the choice blanked; ``hud`` is the same, as the panel resolver
      reads it -- ``None`` where the variant has no positional vocabulary.
    """

    version: int
    db_hand_id: int | None
    site_hand_no: str
    frame_index: int
    phase: str
    street: str | None
    actions_applied: int
    last_action: TakenAction | None
    next_action: NextAction | None
    board: tuple[tuple[str, tuple[str, ...]], ...]
    pot: int
    seats: tuple[SeatContext, ...]
    history: tuple[TakenAction, ...]
    decision: PlayerSituation | None
    hud: HudSituationContext | None
    diagnostics: tuple[str, ...]

    def seat(self, name: str) -> SeatContext | None:
        """The seat of one player, or ``None`` when they are not at the table."""
        return next((seat for seat in self.seats if seat.name == name), None)

    @property
    def actor(self) -> str | None:
        """The player whose action comes next, if any."""
        return self.next_action.actor if self.next_action is not None else None

    def hud_for(self, name: str) -> HudSituationContext | None:
        """The decision context of one seat: the actor's, and nobody else's.

        A seat that is not acting has no decision in front of it, so it gets
        no context -- never the actor's -- and a HUD shows its profile core or
        an explicit "not acting" state for it.
        """
        return self.hud if self.actor == name and self.phase == PHASE_PRE_ACTION else None


@dataclass(frozen=True)
class _StreamAction:
    """One action of the hand, numbered as ``HandsActions`` numbers it."""

    action_no: int
    street: str
    street_index: int
    street_action_no: int
    actor: str
    word: str
    raw: tuple[Any, ...]


def action_kind(word: str | None) -> str:
    """The kind of an action word: forced, decision, draw or other."""
    if word in FORCED_ACTIONS:
        return KIND_FORCED
    if word in DECISION_ACTIONS:
        return KIND_DECISION
    if word in DRAW_ACTIONS:
        return KIND_DRAW
    return KIND_OTHER


def action_stream(hand: Any) -> tuple[_StreamAction, ...]:
    """Every action of the hand in ``HandsActions`` order.

    The numbering is ``DerivedStats.assembleHandsActions``'s: one global
    ``actionNo`` over ``hand.actionStreets`` in order, a ``streetActionNo``
    restarting on each street, and the street index ``i - 1`` (the blinds and
    antes street is -1).
    """
    streets = getattr(hand, "actionStreets", None) or []
    actions = getattr(hand, "actions", None) or {}
    stream: list[_StreamAction] = []
    for index, street in enumerate(streets):
        for position, action in enumerate(actions.get(street, []) or []):
            stream.append(
                _StreamAction(
                    action_no=len(stream) + 1,
                    street=str(street),
                    street_index=index - 1,
                    street_action_no=position + 1,
                    actor=str(action[0]),
                    word=str(action[1]) if len(action) > 1 else "",
                    raw=tuple(action),
                ),
            )
    return tuple(stream)


def replay_handsplayers(hand: Any) -> dict[str, dict[str, Any]]:
    """The per-player context the canonical walks read: position and stack.

    A hand that went through ``DerivedStats`` already has it, in the cents and
    position codes the walks expect. A hand rebuilt from the database
    (``Hand.select``, what the Replayer loads) carries the stored
    ``HandsPlayers.position`` beside each player, and its stack in chips.
    """
    stats = getattr(hand, "stats", None)
    computed = getattr(stats, "handsplayers", None) if stats is not None else None
    if computed and all(isinstance(row, dict) and "position" in row for row in computed.values()):
        return {name: dict(row) for name, row in computed.items()}
    rows: dict[str, dict[str, Any]] = {}
    for player in getattr(hand, "players", []) or []:
        position = player[3] if len(player) > 3 else None  # noqa: PLR2004 - Hand.players layout
        rows[str(player[1])] = {
            "position": None if position in (None, "None", "") else position,
            "startCash": chips_to_cents(player[2]),
            "seatNo": player[0],
        }
    return rows


def pre_action_situation(situation: PlayerSituation) -> PlayerSituation:
    """The situation as it stood *before* the decision: the response removed.

    The canonical situation describes a decision already made: its response,
    its all-in flag, the pot after it, the role the response gave the player,
    and the labels of every rule that reads the response. All of them are
    blanked and the situation is named again by the same rule table, so only
    the *opportunities* remain -- the labels a rule gives the spot whatever
    the player then does.
    """
    blank = replace(
        situation,
        response="",
        is_all_in=False,
        pot_after=situation.pot_before,
        role="",
        labels=(),
        primary="",
        group="",
        enum_key=None,
        enum_response=None,
        enum_answers=(),
    )
    return classify(blank)


def hud_context(situation: PlayerSituation) -> HudSituationContext:
    """The resolver's view of a pre-action situation.

    Nothing the player chose is passed on (no ``action_taken``, no role), and a
    seat with no known position has no known ``in_position`` either: a rule
    asking ``in_position: false`` must not match an unknown.
    """
    overrides: dict[str, Any] = {"action_taken": "", "role": ""}
    if situation.position is None:
        overrides["in_position"] = None
        overrides["in_position_vs_facing"] = None
    return HudSituationContext.from_situation(situation, **overrides)


class _PrefixHand:  # pylint: disable=too-many-instance-attributes  # a frame is one record
    """The hand as it stood before one action: what the canonical walks read.

    Only the actions before the decision (plus the neutral stand-in for it)
    and the board of the streets dealt up to the decision's street are
    present. Showdown, collections and later streets do not exist here, so the
    walks cannot read them even by accident.
    """

    def __init__(
        self,
        hand: Any,
        actions: dict[str, list[Any]],
        board: dict[str, list[str]],
        table_size: int | None,
    ) -> None:
        self.handid = getattr(hand, "handid", 0)
        self.handid_selected = getattr(hand, "handid_selected", 0)
        self.sitename = getattr(hand, "sitename", "")
        self.gametype = getattr(hand, "gametype", {}) or {}
        self.actionStreets = list(getattr(hand, "actionStreets", []) or [])  # pylint: disable=invalid-name
        self.allStreets = list(getattr(hand, "allStreets", self.actionStreets) or [])  # pylint: disable=invalid-name
        self.actions = actions
        self.board = board
        self.pot = SimpleNamespace(stp=getattr(getattr(hand, "pot", None), "stp", 0))
        self.capAmount = getattr(hand, "capAmount", 0)  # pylint: disable=invalid-name
        self.hero = getattr(hand, "hero", "") or ""
        self.maxseats = table_size
        self.bb = getattr(hand, "bb", None)
        self.ACTION = getattr(hand, "ACTION", {}) or {}  # pylint: disable=invalid-name


def derive_pre_action_situation(
    hand: Any,
    handsplayers: Mapping[str, Mapping[str, Any]],
    stream: Sequence[_StreamAction],
    applied: int,
    table_size: int | None = None,
) -> PlayerSituation | None:
    """The canonical situation of action ``applied + 1``, from its prefix only.

    The truncated stream is the ``applied`` actions before the decision and a
    :data:`PROBE_ACTION` by the actor in its place; the board holds the streets
    up to the decision's street. ``DerivedStats.assembleHandsActions`` and
    ``enumerate_situations`` -- the import path's own code -- derive the rows
    and the situation, and :func:`pre_action_situation` removes the probe.
    ``table_size`` defaults to the hand's own ``maxseats``.
    """
    from fpdb_3_legacy.DerivedStats import DerivedStats  # noqa: PLC0415 - heavy import, only on demand

    if applied >= len(stream):
        return None
    decision = stream[applied]
    streets = list(getattr(hand, "actionStreets", []) or [])
    actions: dict[str, list[Any]] = {street: [] for street in streets}
    for item in stream[:applied]:
        actions[item.street].append(item.raw)
    actions[decision.street].append((decision.actor, PROBE_ACTION))
    dealt = streets[: streets.index(decision.street) + 1] if decision.street in streets else []
    full_board = getattr(hand, "board", None) or {}
    board = {street: list(full_board.get(street) or []) for street in dealt}
    view = _PrefixHand(hand, actions, board, table_size if table_size is not None else getattr(hand, "maxseats", None))
    rows = {name: dict(row) for name, row in handsplayers.items()}
    stats = DerivedStats()
    stats.handsplayers = copy.deepcopy(rows)
    stats.assembleHandsActions(view)
    situations = enumerate_situations(view, rows, stats.handsactions)
    found = [situation for situation in situations if situation.action_no == decision.action_no]
    if not found or found[0].player != decision.actor:
        return None
    return pre_action_situation(found[0])


def _seat_of(handsplayers: Mapping[str, Mapping[str, Any]], hand: Any, name: str) -> int | None:
    for player in getattr(hand, "players", []) or []:
        if str(player[1]) == name:
            try:
                return int(player[0])
            except (TypeError, ValueError):
                return None
    seat = handsplayers.get(name, {}).get("seatNo")
    return int(seat) if isinstance(seat, int) else None


def _built_from_database(hand: Any) -> bool:
    """A hand ``Hand.hand_factory`` rebuilt from the database (its table size is not restored)."""
    return getattr(hand, "handid_selected", None) is not None


def stored_table_size(db: Any, hand_id: int) -> int | None:
    """The table size stored for a hand (``Gametypes.maxSeats``), ``None`` when it cannot be read."""
    query = db.sql.query["replayerTableSize"].replace("%s", db.sql.query["placeholder"])
    cursor = db.get_cursor()
    cursor.execute(query, (hand_id,))
    row = cursor.fetchone()
    if not row or row[0] is None:
        return None
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return None


def _all_in_flag(action: Sequence[Any], word: str) -> bool:
    if len(action) < _MIN_ACTION_LENGTH_FOR_ALLIN or word in DRAW_ACTIONS:
        return False
    return action[-1] is True


class ReplayContexts:  # pylint: disable=too-many-instance-attributes  # a frame is one record
    """The context of every frame of one replayed hand, computed on demand.

    ``states`` and ``steps`` are the Replayer's (``ReplayModel``); ``hand`` is
    the hand they were built from. Frames are computed when first asked for
    and cached, so seeking costs one derivation per frame at most and a frame
    asked twice -- forward, backward, in any order -- is the same object.
    """

    def __init__(
        self,
        hand: Any,
        states: Sequence[Any],
        steps: Sequence[ReplayStep],
        handsplayers: Mapping[str, Mapping[str, Any]] | None = None,
        table_size: int | None = None,
    ) -> None:
        self.hand = hand
        self.table_size = table_size
        self.states = list(states)
        self.steps = list(steps)
        self.stream = action_stream(hand)
        self.handsplayers = {name: dict(row) for name, row in (handsplayers or replay_handsplayers(hand)).items()}
        self.consistent, self.hand_diagnostics = self._check()
        self._next_group = self._next_groups()
        self._cache: dict[int, ReplayContext] = {}

    def __len__(self) -> int:
        return len(self.steps)

    # -- checks, once per hand ------------------------------------------------

    def _check(self) -> tuple[bool, tuple[str, ...]]:
        diagnostics: list[str] = []
        consistent = True
        if len(self.states) != len(self.steps):
            diagnostics.append(DIAG_STEPS_OUT_OF_SYNC)
            consistent = False
        action_steps = [step for step in self.steps if step.kind == STEP_ACTION]
        if len(action_steps) != len(self.stream):
            diagnostics.append(DIAG_ACTION_COUNT_MISMATCH)
            consistent = False
        for step in action_steps:
            index = step.actions_applied - 1
            item = self.stream[index] if 0 <= index < len(self.stream) else None
            if item is None or (item.street, item.actor, item.word) != (step.action_street, step.actor, step.action):
                diagnostics.append(DIAG_ACTION_ORDER_MISMATCH)
                consistent = False
                break
        if any(position_code(row.get("position")) is None for row in self.handsplayers.values()):
            diagnostics.append(DIAG_POSITIONS_UNKNOWN)
        gametype = getattr(self.hand, "gametype", {}) or {}
        if gametype.get("base") != "hold":
            diagnostics.append(f"{DIAG_VARIANT_NOT_POSITIONAL}:{gametype.get('category', '')}")
        bomb_pot = bool(getattr(self.hand, "bombPot", None))
        if bomb_pot or any(item.street in _NUMBERED_STREETS for item in self.stream):
            diagnostics.append(DIAG_MULTI_BOARD)
        if gametype.get("buyinType") == "cap" and str(getattr(self.hand, "sitename", "")) != WPN_SITENAME:
            diagnostics.append(DIAG_CAP_FROM_HAND)
        if self.table_size is None and _built_from_database(self.hand):
            diagnostics.append(DIAG_TABLE_SIZE_UNKNOWN)
        return consistent, tuple(diagnostics)

    def _next_groups(self) -> dict[int, int]:
        """The replay group (street) of each action, keyed by its ``actionNo``."""
        return {step.actions_applied: step.group_index for step in self.steps if step.kind == STEP_ACTION}

    @property
    def hud_supported(self) -> bool:
        """Whether the panel resolver's vocabulary applies to this hand at all."""
        refused = (DIAG_VARIANT_NOT_POSITIONAL, DIAG_MULTI_BOARD, DIAG_POSITIONS_UNKNOWN, DIAG_CAP_FROM_HAND)
        return self.consistent and not any(diag.split(":")[0] in refused for diag in self.hand_diagnostics)

    # -- one frame ------------------------------------------------------------

    def at(self, frame_index: int) -> ReplayContext | None:
        """The context of one frame, or ``None`` for a frame that does not exist."""
        if not 0 <= frame_index < min(len(self.steps), len(self.states)):
            return None
        cached = self._cache.get(frame_index)
        if cached is None:
            cached = self._cache[frame_index] = self._build(frame_index)
        return cached

    def all(self) -> tuple[ReplayContext, ...]:
        """Every frame's context, in frame order."""
        return tuple(context for index in range(len(self)) if (context := self.at(index)) is not None)

    def _taken(self, item: _StreamAction) -> TakenAction:
        return TakenAction(
            action_no=item.action_no,
            street=item.street,
            street_index=item.street_index,
            actor=item.actor,
            seat=_seat_of(self.handsplayers, self.hand, item.actor),
            action=item.word,
            amount=action_chips(item.raw),
            all_in=_all_in_flag(item.raw, item.word),
        )

    def _board(self, state: Any) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """The board the frame shows: the streets it has rendered, in deal order."""
        board = getattr(state, "board", None) or {}
        rendered = set(getattr(state, "renderBoard", ()) or ())
        order = list(getattr(self.hand, "allStreets", None) or getattr(self.hand, "actionStreets", []) or [])
        # A board hybrid (Drawmaha) reveals a flop, turn or river on each draw
        # round: name the board street those rounds run in (#1157).
        draw_board = getattr(self.hand, "drawBoardStreets", None) or {}
        named = [draw_board.get(street, street) for street in order]
        visible = tuple(
            (street, tuple(board.get(street) or ())) for street in named if street in rendered and board.get(street)
        )
        category = str((getattr(self.hand, "gametype", {}) or {}).get("category", "")).lower()
        if not visible and category.startswith("cour") and board.get("FLOP"):
            # Courchevel deals the first flop card face up before the betting.
            return (("FLOP", (board["FLOP"][0],)),)
        return visible

    def _seats(self, state: Any, actor: str | None) -> tuple[SeatContext, ...]:
        hero = getattr(self.hand, "hero", "") or ""
        seats = []
        for player in getattr(state, "players", {}).values():
            if getattr(player, "folded", False):
                status = SEAT_FOLDED
            elif player.name == actor:
                status = SEAT_ACTOR
            elif getattr(player, "allin", False) or player.stack <= 0:
                status = SEAT_ALL_IN
            else:
                status = SEAT_IN_HAND
            row = self.handsplayers.get(player.name, {})
            seats.append(
                SeatContext(
                    name=player.name,
                    seat=getattr(player, "seat", None),
                    position=position_code(row.get("position")),
                    is_hero=bool(hero) and player.name == hero,
                    status=status,
                    stack=chips_to_cents(player.stack),
                    committed=chips_to_cents(player.startStack - player.stack),
                ),
            )
        return tuple(seats)

    def _build(self, frame_index: int) -> ReplayContext:
        step = self.steps[frame_index]
        state = self.states[frame_index]
        applied = step.actions_applied if self.consistent else 0
        diagnostics = list(self.hand_diagnostics)
        last_action = self._taken(self.stream[applied - 1]) if self.consistent and step.kind == STEP_ACTION else None
        next_action: NextAction | None = None
        decision: PlayerSituation | None = None
        hud: HudSituationContext | None = None

        if not self.consistent:
            phase = PHASE_UNAVAILABLE
        elif step.kind == STEP_END:
            phase = PHASE_TERMINAL
        elif applied >= len(self.stream):
            phase = PHASE_AFTER_LAST_ACTION
        else:
            item = self.stream[applied]
            kind = action_kind(item.word)
            next_action = NextAction(
                action_no=item.action_no,
                street=item.street,
                street_index=item.street_index,
                street_action_no=item.street_action_no,
                actor=item.actor,
                seat=_seat_of(self.handsplayers, self.hand, item.actor),
                kind=kind,
            )
            if self._next_group.get(item.action_no) != step.group_index:
                phase = PHASE_AWAITING_STREET
                diagnostics.append(DIAG_AWAITING_STREET)
            else:
                phase = PHASE_PRE_ACTION
                decision, hud = self._decision(kind, applied, diagnostics)

        actor = next_action.actor if next_action is not None and phase == PHASE_PRE_ACTION else None
        seats = self._seats(state, actor)
        room = chips_to_cents(getattr(state, "room_money", 0) or 0)
        return ReplayContext(
            version=REPLAY_CONTEXT_VERSION,
            db_hand_id=getattr(self.hand, "handid_selected", None),
            site_hand_no=str(getattr(self.hand, "handid", "")),
            frame_index=frame_index,
            phase=phase,
            street=step.street,
            actions_applied=applied,
            last_action=last_action,
            next_action=next_action,
            board=self._board(state),
            pot=sum(seat.committed for seat in seats) + room,
            seats=seats,
            history=tuple(self._taken(item) for item in self.stream[:applied]),
            decision=decision,
            hud=hud,
            diagnostics=tuple(dict.fromkeys(diagnostics)),
        )

    def _decision(
        self,
        kind: str,
        applied: int,
        diagnostics: list[str],
    ) -> tuple[PlayerSituation | None, HudSituationContext | None]:
        if kind == KIND_FORCED:
            diagnostics.append(DIAG_FORCED_ACTION)
            return None, None
        if kind == KIND_DRAW:
            diagnostics.append(DIAG_DRAW_ACTION)
            return None, None
        if kind != KIND_DECISION:
            diagnostics.append(DIAG_OTHER_ACTION)
            return None, None
        situation = derive_pre_action_situation(self.hand, self.handsplayers, self.stream, applied, self.table_size)
        if situation is None:
            diagnostics.append(DIAG_NO_SITUATION)
            return None, None
        if DIAG_TABLE_SIZE_UNKNOWN in self.hand_diagnostics:
            # Hand.select gives every stored hand ten seats; 0 says "unknown".
            situation = replace(situation, table_size=0)
        return situation, hud_context(situation) if self.hud_supported else None


def build_replay_contexts(
    hand: Any,
    states: Sequence[Any],
    steps: Sequence[ReplayStep],
    handsplayers: Mapping[str, Mapping[str, Any]] | None = None,
    table_size: int | None = None,
) -> tuple[ReplayContext, ...]:
    """Every frame's context at once (tests, tools); the Replayer uses :class:`ReplayContexts`."""
    return ReplayContexts(hand, states, steps, handsplayers, table_size).all()
