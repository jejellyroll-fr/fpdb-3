"""Direct responses to a continuation bet in street action order."""

from collections.abc import Iterator, Sequence
from typing import Any


def continuation_aggressor(actions: Sequence[Sequence[Any]], previous: str | None) -> str | None:
    """Return the aggressor who can carry the continuation chain forward.

    A raise establishes a new aggressor. A lead by the previous aggressor
    preserves the chain. An unraised donk or a checked-through street ends it.
    """
    first = None
    last_raiser = None
    for action in actions:
        player, kind = action[:2]
        if kind in ("bets", "raises", "completes"):
            if first is None:
                first = player
            if kind in ("raises", "completes"):
                last_raiser = player
    return last_raiser if last_raiser is not None else (first if first == previous else None)


def direct_cbet_responses(actions: Sequence[Sequence[Any]], cbet_index: int) -> Iterator[Sequence[Any]]:
    """Yield first responses until another wager changes the bet being faced.

    The raising player still responds to the C-bet. Players acting after that
    raise face the new wager, even when they have yet to respond to the C-bet.
    """
    seen = {actions[cbet_index][0]}
    for action in actions[cbet_index + 1 :]:
        player, kind = action[:2]
        if kind in ("calls", "folds", "raises", "bets", "completes"):
            if player not in seen:
                seen.add(player)
                yield action
            if kind in ("raises", "bets", "completes"):
                break
