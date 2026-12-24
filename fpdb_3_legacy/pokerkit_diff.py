"""Differential validation of PHH hands against PokerKit (#385).

PokerKit -- the reference implementation of PHH, and not a dependency of fpdb --
plays a hand independently of fpdb's importer. Both engines derive the money
meaning from the actions, so comparing their snapshots catches what a
round-trip cannot: an importer and an exporter sharing the same business
error produce a perfectly consistent round-trip, while an independent engine
plays the hand differently.

The snapshot compares what both engines derive from the actions, never what a
document declares: PokerKit's ``winnings`` field merely echoes the declaration,
so the snapshot reads the played final state (per-player net results) instead.
On the fpdb side the importer verifies the declared winnings against its own
derivation before the snapshot is taken, so a hand fpdb refuses never reaches
the comparison. The gross totals each engine also derives are kept in the
snapshot for debugging but not compared: their attribution conventions differ
on a fold-out (see :func:`compare_snapshots`).

When the money agrees, :func:`diff_hand` goes on to compare the action streams
of both engines -- both canonicalized to (street, player, verb, amount) entries
with the verb in post / bring-in / raise-to / call / fold / stand / discard, so
blind kind labels, the bets-raises-completes distinction, check-versus-call-zero,
all-in flags and the discarded cards' identities drop away as representation.
Forced posts are canonicalized to the money both engines actually moved:
zero-sized bookkeeping rows drop out, and a trimmed ante's returned excess is
netted against its posting (PokerKit records the raw posting and returns the
excess at the ante collection, while fpdb records the trimmed amount directly).
A divergence reports the first differing entry with its street, player and
amounts. Hold'em streets are told by the board deals; stud and draw streets are
told by the street index of the state each action started from (PokerKit's
operations carry no street label of their own), mapped to fpdb's street names.
Discards compare as a count, not as card identities: the cards themselves are
the semantic digest's job.

PokerKit is optional: every entry point imports it lazily, and
:func:`available` tells a caller whether the comparison can run at all.

Measured on the registered ``phh-dataset-v4`` corpus (10,088 hands): 10,073
agree, 6 are refused by the fpdb importer (five televised hands declare no
winnings or finishing stacks, which fpdb refuses to guess, and one heads-up
small-blind-only structure), 1 PokerKit cannot repair, and 8 diverge -- all
Pluribus hands whose odd pot splits in half chips: fpdb keeps the exact
decimal split and matches the dataset's own declared finishing stacks, while
PokerKit plays in integer chips and rounds the odd half chip away. Those
eight are a representation limit of the reference engine, not an fpdb error.

Run the tests with PokerKit installed, from the repository root:

    uv run --no-project --with pokerkit python -m pytest tests/test_pokerkit_diff.py
"""

from __future__ import annotations

import importlib.util
import logging
import tomllib
from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fpdb_3_legacy.phh_import import PHHTournamentContext

log = logging.getLogger("pokerkit_diff")


def available() -> bool:
    """Whether PokerKit can be imported in this environment."""
    return importlib.util.find_spec("pokerkit") is not None


def _money(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


#: Hold'em streets by board-deal ordinal, for the action stream comparison.
_HOLDEM_STREETS = ("PREFLOP", "FLOP", "TURN", "RIVER")

#: Stud and draw streets by PokerKit street index, named as fpdb names them.
_STUD_STREETS = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
_DRAW_STREETS = ("DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE")

#: Forced-post action kinds on the fpdb side, and the simple verbs with the
#: position of their amount in the action tuple (None: no amount).
_POST_KINDS = {"ante", "small blind", "big blind", "straddle", "button blind", "secondsb", "both"}
_SIMPLE_VERBS = {
    "bringin": ("bring-in", 2),
    "calls": ("call", 2),
    "folds": ("fold", None),
    "stands pat": ("stand", None),
    "discards": ("discard", 2),
}


def _document_names(data: dict[str, Any]) -> list[str]:
    """Player names of a PHH document, by fpdb's own naming rule."""
    from fpdb_3_legacy.phh_import import _player_names

    starting = data["starting_stacks"]
    given = data.get("players")
    return _player_names(given if given is not None else [""] * len(starting))


def _record_forced_post(
    posts: list[tuple[str, str, str, Decimal | None]],
    ante_posts: list[tuple[int, int]],
    kind: str,
    operation: Any,
    names: list[str],
) -> None:
    """Append a forced post; an ante posting also joins the pending collection."""
    posts.append(("BLINDSANTES", names[operation.player_index], "post", _money(operation.amount)))
    if kind == "AntePosting":
        ante_posts.append((operation.player_index, len(posts) - 1))


def _net_ante_collection(
    posts: list[tuple[str, str, str, Decimal | None]],
    ante_posts: list[tuple[int, int]],
    bets: tuple[int, ...],
) -> None:
    """Net raw ante postings down to what the ante collection kept.

    PokerKit records the raw posting and returns the unmatched excess at the
    ante collection (ante trimming), which it plays after the last ante
    posting and before any blind posting, while fpdb's importer records the
    trimmed amount directly. The collection's recorded bets are the amounts
    actually kept per player, so netting to them compares like with like.
    Street collections return unmatched bets too, but both engines record
    those bets raw, so only the ante collection is netted.
    """
    for player_index, post_index in ante_posts:
        head, player, verb, _raw = posts[post_index]
        posts[post_index] = (head, player, verb, _money(bets[player_index]))


def _finish_posts(
    posts: list[tuple[str, str, str, Decimal | None]],
) -> list[tuple[str, str, str, Decimal | None]]:
    """Drop the zero rows and sort the forced posts, as the round-trip sorts them.

    A forced post that moves no money is bookkeeping, not an action: the
    importer books a blind as a zero row when an ante exhausts the stack, and
    an ante trimmed to nothing nets to a zero collected amount. PokerKit never
    posts a non-positive amount itself.
    """
    kept = [entry for entry in posts if entry[3] != 0]
    kept.sort(key=lambda entry: (entry[1], str(entry[3])))
    return kept


def _fpdb_stream_entry(
    street: str,
    player: str,
    kind: str,
    action: tuple,
) -> tuple[str, str, str, Decimal | None] | None:
    """One non-post fpdb action canonicalized, or None when it is not a stream action."""
    if kind in {"raises", "bets", "completes"}:
        # 'raises' and 'completes' carry (by, to, to-call); 'bets' carries the
        # bet size, which is the to-total when the street bet was zero.
        amount = action[2] if kind == "bets" else action[3]
        return (street, player, "raise-to", _money(amount))
    if kind == "checks":
        return (street, player, "call", Decimal(0))
    simple = _SIMPLE_VERBS.get(kind)
    if simple is None:
        return None
    verb, position = simple
    return (street, player, verb, None if position is None else _money(action[position]))


def fpdb_action_stream(hand: Any) -> list[tuple[str, str, str, Decimal | None]]:
    """The action stream of an fpdb hand, in play order.

    Each entry is ``(street, player, verb, amount)`` with the verb in
    ``post`` / ``bring-in`` / ``raise-to`` / ``call`` / ``fold`` / ``stand`` /
    ``discard`` -- the common vocabulary both engines are canonicalized to.
    Blind kind labels, the bets-raises-completes distinction, check-versus-
    call-zero, all-in flags and the discarded cards' identities are
    representation and are dropped (a discard compares as a card count).
    Dealing, showdown markers and chip movements are not actions of the
    stream. Forced posts are sorted, as the round-trip comparison sorts
    them: they are simultaneous; the bring-in is not a post and keeps its
    place in the third-street order. A forced post that moves no money is
    bookkeeping, not an action -- when an ante exhausts a stack the
    importer still books the blind as a zero row, which PokerKit never
    posts -- so zero rows are dropped.
    """
    stream: list[tuple[str, str, str, Decimal | None]] = []
    posts: list[tuple[str, str, str, Decimal | None]] = []
    for street in hand.actionStreets:
        for action in hand.actions.get(street, []):
            if len(action) < 2:
                continue
            player, kind = str(action[0]), str(action[1]).casefold()
            if street == "BLINDSANTES":
                if kind in _POST_KINDS:
                    posts.append((street, player, "post", _money(action[2])))
                continue
            entry = _fpdb_stream_entry(street, player, kind, action)
            if entry is not None:
                stream.append(entry)
    return _finish_posts(posts) + stream


def pokerkit_action_stream(text: str) -> list[tuple[str, str, str, Decimal | None]]:
    """The action stream of a PHH hand as PokerKit plays it.

    Same shape as :func:`fpdb_action_stream`. Hold'em streets are told by the
    board deals seen so far, as before. Stud and draw operations carry no
    street label of their own, so those games walk the ``state_actions``
    pairs instead: each pair's state is the state the action left behind,
    so an action belongs to the street of the *previous* pair's state --
    verified against fpdb's own street recording on every stud and draw
    fixture. Forced posts are collected and sorted like the fpdb side;
    the bring-in keeps its place in the third-street order. Operations that
    are not actions (dealing, burning, bet collection, showdown markers,
    chip movements, runout-count selection) are not part of the stream.
    Ante postings are the exception: PokerKit records the raw posting and
    returns the unmatched excess at the ante collection (ante trimming),
    while fpdb's importer records the trimmed amount directly, so the
    postings are netted to the collected amounts -- the money both engines
    actually moved.
    """
    from pokerkit import HandHistory

    from fpdb_3_legacy.phh_import import mapping_for

    data = tomllib.loads(text)
    names = _document_names(data)
    history = HandHistory.loads(text)
    base = mapping_for(data.get("variant")).base
    if base == "hold":
        return _pokerkit_holdem_stream(history, names)
    street_names = _STUD_STREETS if base == "stud" else _DRAW_STREETS
    return _pokerkit_state_walk_stream(history, names, street_names)


def _pokerkit_holdem_stream(history: Any, names: list[str]) -> list[tuple[str, str, str, Decimal | None]]:
    """The hold'em stream: streets told by the board deals of the final state."""
    state = None
    for state, _action in history.state_actions:
        pass
    if state is None:
        raise ValueError("PokerKit played no final state")
    stream: list[tuple[str, str, str, Decimal | None]] = []
    posts: list[tuple[str, str, str, Decimal | None]] = []
    ante_posts: list[tuple[int, int]] = []
    deals = 0
    for operation in state.operations:
        kind = type(operation).__name__
        if kind == "BoardDealing":
            deals += 1
            continue
        if kind in {"AntePosting", "BlindOrStraddlePosting"}:
            _record_forced_post(posts, ante_posts, kind, operation, names)
            continue
        if kind == "BetCollection" and ante_posts:
            _net_ante_collection(posts, ante_posts, operation.bets)
            ante_posts = []
            continue
        street = _HOLDEM_STREETS[min(deals, len(_HOLDEM_STREETS) - 1)] if deals else "PREFLOP"
        if kind == "CompletionBettingOrRaisingTo":
            stream.append((street, names[operation.player_index], "raise-to", _money(operation.amount)))
        elif kind == "CheckingOrCalling":
            stream.append((street, names[operation.player_index], "call", _money(operation.amount)))
        elif kind == "Folding":
            stream.append((street, names[operation.player_index], "fold", None))
    return _finish_posts(posts) + stream


#: PokerKit operation kinds that are stream actions, and forced posts.
_POST_OPERATIONS = {"AntePosting", "BlindOrStraddlePosting"}
_ACTION_OPERATIONS = {
    "BringInPosting",
    "StandingPatOrDiscarding",
    "CompletionBettingOrRaisingTo",
    "CheckingOrCalling",
    "Folding",
}


def _pokerkit_operation_entry(
    street: str,
    names: list[str],
    operation: Any,
) -> tuple[tuple[str, str, str, Decimal | None], bool] | None:
    """One PokerKit operation canonicalized as (entry, is_post), or None."""
    kind = type(operation).__name__
    if kind in _POST_OPERATIONS:
        return (("BLINDSANTES", names[operation.player_index], "post", _money(operation.amount)), True)
    if kind not in _ACTION_OPERATIONS:
        return None
    player = names[operation.player_index]
    entry: tuple[str, str, str, Decimal | None]
    if kind == "BringInPosting":
        entry = (street, player, "bring-in", _money(operation.amount))
    elif kind == "StandingPatOrDiscarding":
        if operation.cards:
            entry = (street, player, "discard", Decimal(len(operation.cards)))
        else:
            entry = (street, player, "stand", None)
    elif kind == "CompletionBettingOrRaisingTo":
        entry = (street, player, "raise-to", _money(operation.amount))
    elif kind == "CheckingOrCalling":
        entry = (street, player, "call", _money(operation.amount))
    else:
        entry = (street, player, "fold", None)
    return (entry, False)


def _pokerkit_state_walk_stream(
    history: Any,
    names: list[str],
    street_names: tuple[str, ...],
) -> list[tuple[str, str, str, Decimal | None]]:
    """The stud/draw stream: each action's street is its starting state's index.

    PokerKit's operations carry no street label, but every ``state_actions``
    pair holds the state the action left behind, and states log their
    operations cumulatively: the operations a pair adds are that action's,
    and the street the action started from is the previous pair's state
    index. The first state already carries the document's forced posts
    (antes, blinds), which is why the walk starts at operation zero. A state
    whose index is None (the hand is over) keeps the previous index, since
    no betting action follows it. Forced posts are canonicalized like the
    hold'em path: ante postings are netted to the collected amounts at the
    ante collection, and zero rows drop out.
    """
    stream: list[tuple[str, str, str, Decimal | None]] = []
    posts: list[tuple[str, str, str, Decimal | None]] = []
    ante_posts: list[tuple[int, int]] = []
    previous_index = 0
    previous_operations = 0
    for state, _action in history.state_actions:
        street = street_names[min(previous_index, len(street_names) - 1)]
        for operation in state.operations[previous_operations:]:
            if type(operation).__name__ == "BetCollection" and ante_posts:
                # The ante collection plays right after the last ante posting,
                # before any blind or bring-in, so netting here cannot catch a
                # street collection, which both engines record raw.
                _net_ante_collection(posts, ante_posts, operation.bets)
                ante_posts = []
                continue
            entry = _pokerkit_operation_entry(street, names, operation)
            if entry is None:
                continue
            canonical, is_post = entry
            if is_post:
                posts.append(canonical)
                if type(operation).__name__ == "AntePosting":
                    ante_posts.append((operation.player_index, len(posts) - 1))
            else:
                stream.append(canonical)
        if state.street_index is not None:
            previous_index = state.street_index
        previous_operations = len(state.operations)
    return _finish_posts(posts) + stream


def compare_action_streams(
    pokerkit: list[tuple[str, str, str, Decimal | None]],
    fpdb: list[tuple[str, str, str, Decimal | None]],
) -> dict[str, Any] | None:
    """First difference between two action streams, or None when they agree."""
    for index in range(max(len(pokerkit), len(fpdb))):
        left = pokerkit[index] if index < len(pokerkit) else None
        right = fpdb[index] if index < len(fpdb) else None
        if left != right:
            return {
                "field": "actions",
                "index": index,
                "pokerkit": None if left is None else [str(part) for part in left],
                "fpdb": None if right is None else [str(part) for part in right],
            }
    return None


def pokerkit_snapshot(text: str) -> dict[str, Any]:
    """Play a PHH hand with PokerKit and snapshot what its play derives.

    Returns ``payoffs`` (net result per player name), ``total_pushed`` (what
    the play distributed to winners) and ``derived_pot`` (the sum of the pot
    amounts the play pushed). Raises whatever PokerKit raises on a hand it
    cannot play.

    Player names come from the document through fpdb's own naming rule (an
    absent or empty name is pN), not from PokerKit's ``players`` field, which
    is None when the document omits it: both engines then name the same
    player the same way. Payoffs are the delta of the played final stacks
    against the document's starting stacks; PokerKit's player indices follow
    the document's player order, heads-up reversal included.
    """
    from pokerkit import HandHistory

    from fpdb_3_legacy.phh_import import _player_names

    data = tomllib.loads(text)
    starting = [_money(value) for value in data["starting_stacks"]]
    given = data.get("players")
    names = _player_names(given if given is not None else [""] * len(starting))

    history = HandHistory.loads(text)
    state = None
    for state, _action in history.state_actions:
        pass
    if state is None or state.stacks is None:
        raise ValueError("PokerKit played no final state")
    payoffs = {
        name: _money(stack) - start
        for name, stack, start in zip(names, state.stacks, starting, strict=True)
    }
    pushed = [_money(sum(op.amounts)) for op in state.operations if type(op).__name__ == "ChipsPushing"]
    return {
        "payoffs": payoffs,
        "total_pushed": _money(state.total_pushed_amount),
        "derived_pot": sum(pushed, Decimal(0)),
    }


def _fpdb_hand(text: str, tournament: PHHTournamentContext | None = None) -> Any:
    """Build the fpdb hand of a PHH document; raises on a hand fpdb refuses.

    *tournament* is the context the document's ``.tournament.toml`` sidecar
    carries: a hand that marks a ``level`` is refused without it, exactly as
    the reader refuses it, so the caller that read the hand passes the same
    context the reader used.
    """
    from fpdb_3_legacy.phh_import import PHHDocument, build_hand

    return build_hand(PHHDocument("memory.phh", "hand", 1, tomllib.loads(text)), None, None, tournament)


def _fpdb_snapshot_of(hand: Any) -> dict[str, Any]:
    derived = _money(hand.totalPot())
    payoffs = {}
    for player in hand.players:
        name = str(player[1])
        payoffs[name] = (
            hand.collectees.get(name, Decimal(0))
            - hand.pot.committed.get(name, Decimal(0))
            - hand.pot.common.get(name, Decimal(0))
        )
    return {
        "payoffs": payoffs,
        "total_pushed": _money(hand.totalcollected),
        "derived_pot": derived,
    }


def fpdb_snapshot(text: str) -> dict[str, Any]:
    """Import a PHH hand with fpdb and snapshot what its derivation gives.

    The importer verifies the declared winnings against its own pot derivation
    first, so a hand it refuses raises before any snapshot exists. Payoffs are
    computed from the money fields -- collected, committed net of returns, and
    common money (pooled antes and dead posts) -- never from the declaration
    alone. Raises :class:`PHHImportError` on a hand fpdb refuses.
    """
    return _fpdb_snapshot_of(_fpdb_hand(text))


def compare_snapshots(pokerkit: dict[str, Any], fpdb: dict[str, Any]) -> dict[str, Any] | None:
    """First semantic difference between two snapshots, or None when they agree.

    The comparison is the per-player net result. Gross totals are deliberately
    not compared: the engines attribute them differently on a fold-out --
    PokerKit returns the last aggressor's whole street bet and pushes only the
    other players' money, while fpdb nets just the unmatched surplus and counts
    the winner's matched chips in what he collected (measured on ``fl_holdem``
    and ``nl_holdem_heads_up_bb_ante``: identical payoffs, gross totals 17
    against 19 and 9 against 15). That is representation, not meaning; a real
    money error moves some player's net result, which the per-player comparison
    catches -- a phantom pot included, since it inflates some player's net.
    """
    for name in sorted(set(pokerkit["payoffs"]) | set(fpdb["payoffs"])):
        left = pokerkit["payoffs"].get(name)
        right = fpdb["payoffs"].get(name)
        if left != right:
            return {"field": "payoffs", "player": name, "pokerkit": str(left), "fpdb": str(right)}
    return None


def _failure(outcome: str, error: Exception) -> dict[str, Any]:
    if outcome == "fpdb-error":
        log.error("fpdb failed on a hand PokerKit plays", exc_info=error)
    return {"outcome": outcome, "detail": f"{type(error).__name__}: {error}"}


def diff_hand(text: str, tournament: PHHTournamentContext | None = None) -> dict[str, Any]:
    """Play a PHH hand with both engines and classify the outcome.

    Returns ``outcome`` -- ``match``, ``divergence``, ``fpdb-refused`` (the
    importer refused the hand, with ``detail``), ``fpdb-error`` (fpdb failed on
    it, which says nothing about the hand), ``pokerkit-error`` (PokerKit could
    not play it) or ``pokerkit-missing`` -- plus the first difference
    for a divergence: the money snapshot first, then the action stream.

    *tournament* is the sidecar context of the document the text comes from,
    passed through so the fpdb side is built with the same input context the
    reader used: a tournament hand whose identity lives in a sidecar rather
    than in the text is refused without it.
    """
    from fpdb_3_legacy.phh_import import PHHImportError

    if not available():
        return {"outcome": "pokerkit-missing", "detail": "pokerkit is not installed"}
    try:
        left = pokerkit_snapshot(text)
    except Exception as error:  # noqa: BLE001 - any PokerKit failure is a finding
        return _failure("pokerkit-error", error)
    try:
        hand = _fpdb_hand(text, tournament)
        right = _fpdb_snapshot_of(hand)
    except (PHHImportError, tomllib.TOMLDecodeError) as error:
        return _failure("fpdb-refused", error)
    except Exception as error:  # noqa: BLE001 - a crash of fpdb is a finding too, but another one
        return _failure("fpdb-error", error)
    difference = compare_snapshots(left, right)
    if difference is None:
        try:
            expected = pokerkit_action_stream(text)
        except Exception as error:  # noqa: BLE001 - as above
            return _failure("pokerkit-error", error)
        try:
            actions = fpdb_action_stream(hand)
        except Exception as error:  # noqa: BLE001 - as above
            return _failure("fpdb-error", error)
        difference = compare_action_streams(expected, actions)
    if difference is None:
        return {"outcome": "match", "detail": ""}
    return {"outcome": "divergence", "detail": difference}
