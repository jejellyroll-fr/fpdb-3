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
of hold'em-base games -- both engines canonicalized to (street, player, verb,
amount) entries with the verb in post / raise-to / call / fold, so blind kind
labels, the bets-raises distinction and check-versus-call-zero drop away as
representation. Forced posts are canonicalized to the money both engines
actually moved: zero-sized bookkeeping rows drop out, and a trimmed ante's
returned excess is netted against its posting (PokerKit records the raw
posting and returns the excess at the ante collection, while fpdb records the
trimmed amount directly). A divergence reports the first differing entry with
its street, player and amounts. Stud and draw games keep the money comparison
only, until their street structure gets its own canonicalization.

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
from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fpdb_3_legacy.phh_import import PHHTournamentContext


def available() -> bool:
    """Whether PokerKit can be imported in this environment."""
    return importlib.util.find_spec("pokerkit") is not None


def _money(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


#: Hold'em streets by board-deal ordinal, for the action stream comparison.
_HOLDEM_STREETS = ("PREFLOP", "FLOP", "TURN", "RIVER")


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


def fpdb_action_stream(hand: Any) -> list[tuple[str, str, str, Decimal | None]]:
    """The hold'em action stream of an fpdb hand, in play order.

    Each entry is ``(street, player, verb, amount)`` with the verb in
    ``post`` / ``raise-to`` / ``call`` / ``fold`` -- the common vocabulary
    both engines are canonicalized to. Blind kind labels, the bets-raises
    distinction, check-versus-call-zero and all-in flags are representation
    and are dropped. Dealing, showdown markers and chip movements are not
    actions of the stream. Forced posts are sorted, as the round-trip
    comparison sorts them: they are simultaneous. A forced post that moves
    no money is bookkeeping, not an action -- when an ante exhausts a
    stack the importer still books the blind as a zero row, which PokerKit
    never posts -- so zero rows are dropped.
    """
    stream: list[tuple[str, str, str, Decimal | None]] = []
    posts: list[tuple[str, str, str, Decimal | None]] = []
    for street in hand.actionStreets:
        for action in hand.actions.get(street, []):
            if len(action) < 2:
                continue
            player, kind = str(action[0]), str(action[1]).casefold()
            if street == "BLINDSANTES":
                if kind in {"ante", "small blind", "big blind", "straddle", "button blind", "secondsb", "both"}:
                    posts.append((street, player, "post", _money(action[2])))
                continue
            if kind in {"raises", "bets"}:
                # 'raises' carries (by, to, to-call); 'bets' carries the bet size,
                # which is the to-total when the street bet was zero.
                amount = action[3] if kind == "raises" else action[2]
                stream.append((street, player, "raise-to", _money(amount)))
            elif kind == "calls":
                stream.append((street, player, "call", _money(action[2])))
            elif kind == "checks":
                stream.append((street, player, "call", Decimal(0)))
            elif kind == "folds":
                stream.append((street, player, "fold", None))
    return _finish_posts(posts) + stream


def pokerkit_action_stream(text: str) -> list[tuple[str, str, str, Decimal | None]]:
    """The hold'em action stream of a PHH hand as PokerKit plays it.

    Same shape as :func:`fpdb_action_stream`. The street of a betting action
    is told by the board deals seen so far; forced posts are collected and
    sorted like the fpdb side. Operations that are not betting actions
    (dealing, burning, bet collection, showdown markers, chip movements,
    runout-count selection) are not part of the stream. Ante postings are
    the exception: PokerKit records the raw posting and returns the
    unmatched excess at the ante collection (ante trimming), while fpdb's
    importer records the trimmed amount directly, so the postings are netted
    to the collected amounts -- the money both engines actually moved.
    """
    import tomllib

    from pokerkit import HandHistory

    data = tomllib.loads(text)
    names = _document_names(data)
    history = HandHistory.loads(text)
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
    import tomllib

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
    import tomllib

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


def _action_difference(text: str, hand: Any) -> dict[str, Any] | None:
    """First action-stream difference for a hold'em-base hand, else None.

    Stud and draw games are not compared yet: their street structure and
    action vocabulary (bring-ins, discards) need their own canonicalization.
    """
    import tomllib

    from fpdb_3_legacy.phh_import import mapping_for

    data = tomllib.loads(text)
    if mapping_for(data.get("variant")).base != "hold":
        return None
    return compare_action_streams(pokerkit_action_stream(text), fpdb_action_stream(hand))


def diff_hand(text: str, tournament: PHHTournamentContext | None = None) -> dict[str, Any]:
    """Play a PHH hand with both engines and classify the outcome.

    Returns ``outcome`` -- ``match``, ``divergence``, ``fpdb-refused`` (the
    importer refused the hand, with ``detail``), ``pokerkit-error`` (PokerKit
    could not play it) or ``pokerkit-missing`` -- plus the first difference
    for a divergence: the money snapshot first, then the action stream.

    *tournament* is the sidecar context of the document the text comes from,
    passed through so the fpdb side is built with the same input context the
    reader used: a tournament hand whose identity lives in a sidecar rather
    than in the text is refused without it.
    """
    if not available():
        return {"outcome": "pokerkit-missing", "detail": "pokerkit is not installed"}
    try:
        left = pokerkit_snapshot(text)
    except Exception as error:  # noqa: BLE001 - any PokerKit failure is a finding
        return {"outcome": "pokerkit-error", "detail": f"{type(error).__name__}: {error}"}
    try:
        hand = _fpdb_hand(text, tournament)
    except Exception as error:  # noqa: BLE001 - the importer's refusal is a finding
        return {"outcome": "fpdb-refused", "detail": f"{type(error).__name__}: {error}"}
    right = _fpdb_snapshot_of(hand)
    difference = compare_snapshots(left, right)
    if difference is None:
        difference = _action_difference(text, hand)
    if difference is None:
        return {"outcome": "match", "detail": ""}
    return {"outcome": "divergence", "detail": difference}
