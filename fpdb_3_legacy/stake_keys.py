"""The stake keys of the Limits filter, read in one place (#971).

``Filters`` names a stake box after its big blind and limit type: ``"2nl"`` is
big blind 2 at no limit. Every consumer of the selection splits the key here.
A gametype whose big blind was never read (#1311) keys as ``"Nonefl"`` -- the
unknown big blind reads ``None`` -- and parses to a ``None`` big blind.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: The big-blind part of a stake key when the level was never read (#1311).
UNKNOWN_BIG_BLIND_KEY = "None"

_STAKE_KEY = re.compile(r"(?P<big_blind>\d+|None)(?P<limit_type>[a-z]{2})")


def parse_stake_key(key: str) -> tuple[str, int | None]:
    """``"2nl"`` to ``("nl", 2)`` and ``"Nonefl"`` to ``("fl", None)``.

    A key that is not a stake is refused; a ``None`` big blind means the hand
    text stated no blind level, not that the stake is zero.
    """
    match = _STAKE_KEY.fullmatch(key)
    if match is None:
        msg = f"Not a stake key: {key!r} (expected a big blind and a limit type, such as '2nl')"
        raise ValueError(msg)
    big_blind = match["big_blind"]
    return match["limit_type"], None if big_blind == UNKNOWN_BIG_BLIND_KEY else int(big_blind)


def parse_stake_keys(keys: Iterable[str]) -> list[tuple[str, int | None]]:
    """The ``(limit type, big blind)`` pairs of a selection, in its order."""
    return [parse_stake_key(key) for key in keys]


def parse_tourney_buyin_key(value: str) -> tuple[int, int, str]:
    """Decode a tournament buy-in key, accepting the historical two-part form."""
    buyin, fee, *currency = value.split(",")
    return int(buyin), int(fee), currency[0] if currency else ""
