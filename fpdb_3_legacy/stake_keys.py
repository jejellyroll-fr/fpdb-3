"""The stake keys of the Limits filter, read in one place (#971).

``Filters`` names a stake box after its big blind and limit type: ``"2nl"`` is
big blind 2 at no limit. Every consumer of the selection splits the key here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_STAKE_KEY = re.compile(r"(?P<big_blind>\d+)(?P<limit_type>[a-z]{2})")


def parse_stake_key(key: str) -> tuple[str, int]:
    """``"2nl"`` to ``("nl", 2)``; a key that is not a stake is refused."""
    match = _STAKE_KEY.fullmatch(key)
    if match is None:
        msg = f"Not a stake key: {key!r} (expected a big blind and a limit type, such as '2nl')"
        raise ValueError(msg)
    return match["limit_type"], int(match["big_blind"])


def parse_stake_keys(keys: Iterable[str]) -> list[tuple[str, int]]:
    """The ``(limit type, big blind)`` pairs of a selection, in its order."""
    return [parse_stake_key(key) for key in keys]
