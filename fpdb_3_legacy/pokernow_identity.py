"""Resolve only explicitly linked PokerNow player IDs within one source session."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_CHANGE = re.compile(r'The player "([^"]+)" changed the ID from ([\w-]+) to ([\w-]+)\.?')


def player_id(token: str) -> str:
    name, separator, identifier = token.rpartition(" @ ")
    if not name or not separator or not identifier:
        raise ValueError("invalid_player_identity")
    return identifier


@dataclass
class PlayerIdentities:
    """Never infer identity from display names. Instantiate once per session."""

    previous: dict[str, str] = field(default_factory=dict, repr=False)
    following: dict[str, str] = field(default_factory=dict, repr=False)

    def root(self, identifier: str) -> str:
        visited = set()
        while identifier in self.previous:
            if identifier in visited:
                raise ValueError("cyclic_player_identity")
            visited.add(identifier)
            identifier = self.previous[identifier]
        return identifier

    def observe(self, entry: str) -> bool:
        """Consume a declared ID change, rejecting conflicting chains."""
        match = _CHANGE.fullmatch(entry)
        if not match:
            if entry.startswith("The player ") and " changed the ID " in entry:
                raise ValueError("invalid_player_identity_change")
            return False
        token, old, new = match.groups()
        if player_id(token) not in (old, new) or old == new:
            raise ValueError("invalid_player_identity_change")
        if self.previous.get(new, old) != old or self.following.get(old, new) != new:
            raise ValueError("conflicting_player_identity")
        if self.root(old) == new:
            raise ValueError("cyclic_player_identity")
        self.previous[new] = old
        self.following[old] = new
        return True

    def resolve(self, token: str) -> str:
        return self.root(player_id(token))
