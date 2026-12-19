"""The visible prefix of a hand, cut immediately before a selected decision (#1113).

Parent epic #1108 (replay sharing). Two different things must not be confused:

* **starting playback at a selected frame** -- navigating the replay of a whole
  hand, what #1109/#1154 added and :class:`fpdb_3_legacy.replay_context.ReplayContexts`
  serves frame by frame. The hand is untouched and every frame stays reachable;
* **permanently truncating an exercise** -- this module: deriving the *content*
  a player may see when the exercise ends immediately before the decision they
  are asked to make, so that text, images and interactive output all show the
  same cutoff.

:func:`decision_cutoff` maps the frame a player selected to the action the frame
waits for, reusing the #984 contract (:mod:`fpdb_3_legacy.replay_context`): the
Replayer's own timeline stamps every state with the number of actions applied,
so a frame means "after N actions" and the cutoff is the next action. A mapping
the timeline cannot vouch for -- steps out of sync with the states, an action
count or order that disagrees with the hand's stream, a frame that waits for no
action -- is **refused** (:class:`PrefixRefused`) with every reason, never
guessed.

:class:`PrefixHand` derives the visible prefix from the applied actions: only
the actions before the cutoff, the streets the prefix reaches (its phase
markers), the board and the cards dealt up to the cutoff street, and nothing of
the ending -- no future boards, no draw replacements, no opponents' down cards,
no showdown, no winners, no returned bets, no insurance or splash payouts, no
final pot, no history text, no private identifiers. Card visibility inside the
prefix follows the canonical
model of :mod:`fpdb_3_legacy.replay_down_cards` and the allowlist of
:mod:`fpdb_3_legacy.replay_share` (#1111): the hero keeps their own cards,
opponents keep only what the game deals face up, and a renderer draws card
backs from :func:`fpdb_3_legacy.replay_down_cards.down_card_slots`, not from
stored cards.

The prefix is a new, independent object: the original hand is only read, never
mutated, and two hands identical through the decision but with different
endings yield equal prefixes -- the cutoff content is a function of the prefix
alone, which is what makes the same cutoff usable in text (:func:`prefix_view`),
images and interactive output.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final

from fpdb_3_legacy.replay_context import ReplayContexts, action_stream
from fpdb_3_legacy.replay_down_cards import face_up_cards
from fpdb_3_legacy.replay_share import UNKNOWN_CARDS, ExportOptions, PublicHandView, build_export_view

#: Bumped whenever the cutoff record changes meaning, so a consumer can refuse
#: a cutoff it was not written for.
PREFIX_VERSION: Final = 1

#: Numbered board streets (FLOP1, TURN2, ...): a multi-board hand, whose
#: visibility the export refuses -- mirrors replay_share's multi-board rule.
_NUMBERED_STREET: Final = re.compile(r"^(FLOP|TURN|RIVER)\d+$")


class PrefixRefused(ValueError):
    """The cutoff was refused: the mapping is ambiguous, with every reason listed."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons: tuple[str, ...] = tuple(reasons)


@dataclass(frozen=True)
class DecisionCutoff:  # pylint: disable=too-many-instance-attributes  # one flat record per cutoff
    """The decision an exercise ends before: its identity, never its content.

    Like :class:`fpdb_3_legacy.replay_context.NextAction`, the word, the amount
    and the all-in flag of the action are deliberately absent: they are the
    future. ``streets`` are the phase markers the prefix reaches -- the streets
    whose opening the exercise still shows, in the hand's street order.
    """

    action_no: int
    street: str
    street_index: int
    street_action_no: int
    actor: str
    seat: int | None
    kind: str
    frame_index: int
    phase: str
    actions_applied: int
    streets: tuple[str, ...]
    diagnostics: tuple[str, ...]
    version: int = PREFIX_VERSION


def _street_order(hand: Any) -> list[str]:
    """The hand's street order: ``allStreets``, falling back to ``actionStreets``."""
    order = getattr(hand, "allStreets", None) or getattr(hand, "actionStreets", None) or []
    return [str(street) for street in order]


def decision_cutoff(
    hand: Any,
    states: Any,
    steps: Any,
    frame_index: int,
    handsplayers: Any = None,
    table_size: int | None = None,
) -> DecisionCutoff:
    """The decision the selected frame waits for, as a cutoff record.

    Reuses the #984 contract: the Replayer's timeline stamps every state with
    the actions applied, so the frame's next action is the cutoff action.
    Raises :class:`PrefixRefused` -- with every reason -- when the timeline
    disagrees with the hand, the frame does not exist, or the frame waits for
    no action (the end of the hand, a run-out after the last action): there is
    no decision to cut before, and guessing one would show the future.
    """
    contexts = ReplayContexts(hand, states, steps, handsplayers, table_size)
    if not contexts.consistent:
        reasons = [f"the replay timeline disagrees with the hand: {d}" for d in contexts.hand_diagnostics]
        raise PrefixRefused(reasons or ["the replay timeline is inconsistent with the hand"])
    context = contexts.at(frame_index)
    if context is None:
        raise PrefixRefused([f"frame {frame_index} does not exist (the replay has {len(contexts)} frames)"])
    if context.next_action is None:
        raise PrefixRefused(
            [f"frame {frame_index} waits for no action (phase {context.phase}): no decision to cut before"]
        )
    order = _street_order(hand)
    next_action = context.next_action
    if next_action.street not in order:
        raise PrefixRefused([f"the cutoff street {next_action.street!r} is not in the hand's street order"])
    return DecisionCutoff(
        action_no=next_action.action_no,
        street=next_action.street,
        street_index=next_action.street_index,
        street_action_no=next_action.street_action_no,
        actor=next_action.actor,
        seat=next_action.seat,
        kind=next_action.kind,
        frame_index=frame_index,
        phase=context.phase,
        actions_applied=context.actions_applied,
        streets=tuple(order[: order.index(next_action.street) + 1]),
        diagnostics=context.diagnostics,
    )


def _is_card_pair(held: Any) -> bool:
    """Whether a hole-card entry is a (visible, down) pair of card lists."""
    if not isinstance(held, (list, tuple)) or len(held) != 2:
        return False
    return all(isinstance(side, (list, tuple)) and all(isinstance(card, str) for card in side) for side in held)


def _prefix_actions(
    hand: Any, kept: list[str], action_no: int, reasons: list[str]
) -> tuple[dict[str, list[Any]], list[Any]]:
    """The actions before the cutoff action, and the stream items the prefix takes."""
    action_streets = {str(street) for street in (getattr(hand, "actionStreets", None) or [])}
    keep = set(kept)
    for street in getattr(hand, "actions", None) or {}:
        if str(street) in keep and str(street) not in action_streets:
            reasons.append(f"actions on {street!r} sit outside the hand's action streets")
    actions: dict[str, list[Any]] = {street: [] for street in kept if street in action_streets}
    taken: list[Any] = []
    for item in action_stream(hand):
        if item.action_no >= action_no:
            break  # the stream is in action order; everything after is the future
        taken.append(item)
        if item.street in keep:
            actions.setdefault(item.street, []).append(item.raw)
    return actions, taken


def _prefix_board(hand: Any, order: list[str], kept: list[str], reasons: list[str]) -> dict[str, list[str]]:
    """The board of the streets the prefix reaches, dealt at their opening."""
    original = getattr(hand, "board", None) or {}
    for street in original:
        if str(street) not in order:
            reasons.append(f"board cards on {street!r} sit outside the hand's street order")
    keep = set(kept)
    return {str(street): list(cards) for street, cards in original.items() if str(street) in keep}


def _public_stud_cards(held: Any, base: str, category: str, street: str) -> list[str]:
    """The face-up cards one opponent shows on a street, per the canonical model.

    A street records its down cards first and its up cards last in deal order,
    so the face-up cards are the last ``face_up_cards`` of the open slot --
    which is what keeps a parser that files a down card in the open slot (iPoker
    does, for every non-hero) from leaking it.
    """
    count = face_up_cards(base, category, street)
    visible = [str(card) for card in held[0] if str(card) not in UNKNOWN_CARDS]
    return visible[-count:] if count else []


def _hole_row(name: str, held: Any, base: str, category: str, street: str, hero: str) -> tuple[str, Any] | None:
    """One player's hole-card entry in the prefix, or None when nothing public remains."""
    if not _is_card_pair(held):
        return (name, held) if name == hero else None  # the export refuses what it cannot read
    if name == hero:
        return name, [list(held[0]), list(held[1])]  # their own cards, both slots
    if base != "stud":
        return None  # no public hole cards before a showdown, and the prefix carries none
    public = _public_stud_cards(held, base, category, street)
    return (name, [public, []]) if public else None


def _prefix_holecards(
    hand: Any,
    kept: list[str],
    order: list[str],
    base: str,
    category: str,
    hero: str,
    reasons: list[str],
) -> dict[str, dict[str, Any]]:
    """The hole cards dealt up to the cutoff street, opponents stripped to face-up cards."""
    original = getattr(hand, "holecards", None) or {}
    hole_streets = [str(street) for street in (getattr(hand, "holeStreets", None) or [])]
    for street in list(original) + hole_streets:
        if str(street) not in order:
            reasons.append(f"hole cards on {street!r} sit outside the hand's street order")
    keep = set(kept)
    holecards: dict[str, dict[str, Any]] = {}
    for street in hole_streets:
        if street not in keep:
            continue
        if base == "draw" and street != hole_streets[0]:
            # Draw streets file replacements and showdown holdings, dealt after
            # the street's actions: their timing inside the street cannot be
            # established, so they stay out (fail closed).
            continue
        row: dict[str, Any] = {}
        for name, held in (original.get(street) or {}).items():
            entry = _hole_row(str(name), held, base, category, street, hero)
            if entry is not None:
                row[entry[0]] = entry[1]
        if row:
            holecards[street] = row
    return holecards


def _prefix_discards(hand: Any, taken: list[Any], kept: list[str]) -> dict[str, dict[str, Any]]:
    """The discards of the actions the prefix keeps, and nothing later."""
    original = getattr(hand, "discards", None) or {}
    keep = set(kept)
    discards: dict[str, dict[str, Any]] = {}
    for item in taken:
        if item.street not in keep or len(item.raw) < 2 or str(item.raw[1]) != "discards":
            continue
        recorded = (original.get(item.street) or {}).get(item.actor)
        if recorded:
            discards.setdefault(item.street, {})[item.actor] = set(recorded)
    return discards


class _PrefixPot:
    """The pot of a prefix: the room's seed money, known from the deal; no returns."""

    def __init__(self, stp: Any) -> None:
        self.stp = stp
        self.returned: dict[str, Any] = {}


class PrefixHand:  # pylint: disable=too-many-instance-attributes  # a hand carries one attribute per field
    """The hand truncated immediately before a cutoff: what the exercise shows.

    Derived by :func:`prefix_hand`. Carries only what was known when the cutoff
    action comes up: the game and its stakes, the seats with their starting
    stacks, the actions before the cutoff, the streets the prefix reaches (its
    phase markers), the board and the cards dealt up to the cutoff street, the
    hero's own cards and the opponents' face-up cards. Ending state (showdown,
    winners, returned bets, insurance and splash payouts, final pot), raw
    history text and private identifiers (hand id, site, table, time) are
    absent, so no consumer can read them into an output. A renderer draws card
    backs from
    :func:`fpdb_3_legacy.replay_down_cards.down_card_slots`, not from stored
    cards. The original hand is only read, never mutated.
    """

    def __init__(self, hand: Any, cutoff: DecisionCutoff, hero: str | None = None) -> None:
        order = _street_order(hand)
        if cutoff.street not in order:
            raise PrefixRefused([f"the cutoff street {cutoff.street!r} is not in the hand's street order"])
        kept = order[: order.index(cutoff.street) + 1]
        reasons: list[str] = []
        gametype = dict(getattr(hand, "gametype", None) or {})
        base = str(gametype.get("base", ""))
        category = str(gametype.get("category", ""))
        # A caller that resolved the hero itself (the Replayer reads it from
        # the configuration for legacy hands whose hand.hero is empty) passes
        # it here; the original hand is only read, never mutated.
        hero = str(hero or getattr(hand, "hero", "") or "")
        actions, taken = _prefix_actions(hand, kept, cutoff.action_no, reasons)
        board = _prefix_board(hand, order, kept, reasons)
        holecards = _prefix_holecards(hand, kept, order, base, category, hero, reasons)
        discards = _prefix_discards(hand, taken, kept)
        if reasons:
            raise PrefixRefused(reasons)
        action_streets = {str(street) for street in (getattr(hand, "actionStreets", None) or [])}
        hole_streets = [str(street) for street in (getattr(hand, "holeStreets", None) or [])]

        self.cutoff = cutoff
        self.gametype = gametype
        self.players = [list(player) for player in (getattr(hand, "players", None) or [])]
        self.sitout = set(getattr(hand, "sitout", None) or set())
        self.hero = hero
        self.buttonpos = getattr(hand, "buttonpos", 0)
        self.maxseats = getattr(hand, "maxseats", None)
        self.sym = getattr(hand, "sym", "") or ""
        self.sb = getattr(hand, "sb", None)
        self.bb = getattr(hand, "bb", None)
        # Attribute names follow Hand's own API, so consumers read them unchanged.
        # pylint: disable=invalid-name
        self.allStreets = list(kept)
        self.actionStreets = [street for street in kept if street in action_streets]
        self.holeStreets = [street for street in hole_streets if street in holecards]
        self.actions = actions
        self.board = board
        self.holecards = holecards
        self.discards = discards
        self.shown: set[str] = set()
        self.mucked: set[str] = set()
        self.pot = _PrefixPot(getattr(getattr(hand, "pot", None), "stp", 0) or 0)
        self.totalpot = None
        self.totalcollected = None
        # Payouts are result data, paid at the end of the hand (Hand.addCashOutPot
        # records insurance payouts in cashOutAmounts; splash winnings likewise):
        # the prefix carries none, so the text export does not depend on a later
        # payout. The whole-hand export still refuses cash-out and splash hands
        # (replay_share._visibility_problems); only the prefix drops them.
        self.cashOutAmounts: dict[str, Any] = {}
        self.splashWinnings: dict[str, Any] = {}
        # runItTimes is set when the run-it-twice boards are dealt, after the
        # all-in: derive it from the prefix's own streets so the export does not
        # depend on a later run. A prefix that itself reaches numbered streets
        # still refuses through the export's multi-board check.
        self.runItTimes = (
            getattr(hand, "runItTimes", 0) if any(_NUMBERED_STREET.match(street) for street in kept) else 0
        )
        self.handText = ""  # the raw history never rides along
        # pylint: enable=invalid-name


def prefix_hand(hand: Any, cutoff: DecisionCutoff, hero: str | None = None) -> PrefixHand:
    """The visible prefix of *hand* cut immediately before *cutoff*'s action.

    ``hero`` optionally overrides the hand's own hero record (a caller that
    resolved the hero from the configuration passes it; the hand is not
    mutated).
    """
    return PrefixHand(hand, cutoff, hero=hero)


def prefix_view(
    hand: Any, cutoff: DecisionCutoff, options: ExportOptions | None = None, hero: str | None = None
) -> PublicHandView:
    """The #1111 allowlisted view of the prefix -- the text path of the same cutoff.

    The encoders of :mod:`fpdb_3_legacy.replay_share` take this view exactly as
    they take a whole hand's: the cutoff changes what the view contains, never
    how it is built. ``hero`` threads a caller-resolved hero through to the
    prefix, so the view labels and card visibility follow it.
    """
    return build_export_view(PrefixHand(hand, cutoff, hero=hero), options)
