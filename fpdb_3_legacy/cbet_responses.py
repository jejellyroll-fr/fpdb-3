"""Direct responses to a continuation bet in street action order."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class WagerSource:
    """Identity of the actual source action that established the live wager."""

    street: int
    action_no: int
    player: str
    kind: str


def wager_source(row: dict[str, Any], street: int, kind: str) -> WagerSource | None:
    number = row.get("_sourceActionNo", row.get("actionNo"))
    player = row.get("player")
    if (not isinstance(number, int) or isinstance(number, bool) or number < 1
            or not isinstance(player, str) or not player):
        return None
    return WagerSource(street, number, player, kind)


def direct_cbet_situations(situations, street: int, aggressor: str):
    """Select responses to the exact first wager, including the intervening raiser."""
    seen = set()
    for situation in situations:
        first = situation.first_wager
        faces_first = (first is not None and first.player == aggressor
                       and situation.facing_wager == first and situation.facing_player == first.player)
        if (situation.street == street and faces_first and situation.player not in seen
                and situation.response in {"fold", "call", "raise", "bet", "complete"}):
            seen.add(situation.player)
            yield situation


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
