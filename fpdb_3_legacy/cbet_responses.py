"""Direct responses to a continuation bet in street action order."""

from collections.abc import Iterator, Sequence
from typing import Any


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
