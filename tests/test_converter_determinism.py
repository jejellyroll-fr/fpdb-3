"""Regression tests for deterministic player-name alternation in converters (#1230).

The player-name alternation was built by joining a set, whose iteration order
varies with PYTHONHASHSEED. Two consequences: the compiled regexes differed
between runs (non-reproducible parsing), and a shorter name placed before a
longer name it prefixes could capture only the prefix (e.g. "Player1" inside
"Player10") when the pattern imposed no boundary after the name.
"""

import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.AbsoluteToFpdb import Absolute
from fpdb_3_legacy.BetfairToFpdb import Betfair
from fpdb_3_legacy.BovadaToFpdb import Bovada
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.PkrToFpdb import Pkr
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.UnibetToFpdb import Unibet
from fpdb_3_legacy.WinamaxToFpdb import Winamax

REPO_ROOT = Path(__file__).resolve().parent.parent

# Two pairs where one name prefixes the other, plus filler names so that set
# iteration order varies strongly with the hash seed.
PLAYER_NAMES = ("Player1", "Player10", "UTG", "UTG+1", "Alice", "Bob", "Charlie", "Dave")

# Canonical alternation order: longer names first, then alphabetical, each
# name re.escaped as the converters emit it.
EXPECTED_ORDER = [re.escape(name) for name in sorted(PLAYER_NAMES, key=lambda n: (-len(n), n))]

CONVERTERS = (Absolute, Betfair, Bovada, Fulltilt, GGPoker, KingsClub, Pkr, PokerStars, Unibet, Winamax)

_PNAME_GROUP = re.compile(r"\(\?P<PNAME>((?:\\.|[^()\\])*)\)")


def _hand() -> SimpleNamespace:
    return SimpleNamespace(
        players=[(seat, name, "100") for seat, name in enumerate(PLAYER_NAMES, start=1)],
        gametype={"currency": "USD"},
    )


def _build(converter):
    """Instantiate a converter without running __init__ and compile its regexes."""
    parser = converter.__new__(converter)
    parser.compiledPlayers = set()
    if converter is Bovada:
        parser.playersMap = {name: seat for seat, name in enumerate(PLAYER_NAMES, start=1)}
    if converter is PokerStars:
        # siteId is a read-only property backed by site_id; any site but
        # SITE_MERGE works, since Merge uses a different hero pattern.
        parser.site_id = 2
    parser.compilePlayerRegexs(_hand())
    return parser


def _alternation_branches(parser) -> list[list[str]]:
    """Player-name branches of every compiled regex carrying the alternation."""
    branches = []
    for value in vars(parser).values():
        if not isinstance(value, re.Pattern):
            continue
        for match in _PNAME_GROUP.finditer(value.pattern):
            if "|" in match.group(1):
                branches.append(re.split(r"(?<!\\)\|", match.group(1)))
    return branches


def _fingerprint() -> str:
    parts = []
    for converter in CONVERTERS:
        for branch in _alternation_branches(_build(converter)):
            parts.append(converter.__name__ + ":" + "|".join(branch))
    return "\n".join(parts)


@pytest.mark.parametrize("converter", CONVERTERS, ids=lambda c: c.__name__)
def test_longer_player_names_come_first_in_the_alternation(converter) -> None:
    branches = _alternation_branches(_build(converter))
    assert branches, f"{converter.__name__} compiled no player-name alternation"
    for branch in branches:
        assert branch == EXPECTED_ORDER


def test_prefix_name_does_not_capture_the_longer_name() -> None:
    """GGPoker's dealt-cards pattern imposes no boundary after the player name.

    With the shorter name first in the alternation, "Dealt to Player10" matched
    with PNAME="Player1", attributing the cards to the wrong player.
    """
    parser = _build(GGPoker)
    match = parser.re_dealt_cards.search("Dealt to Player10")
    assert match is not None
    assert match.group("PNAME") == "Player10"
    match = parser.re_dealt_cards.search("Dealt to UTG+1")
    assert match is not None
    assert match.group("PNAME") == "UTG+1"


def test_alternation_is_identical_across_hash_seeds() -> None:
    """The compiled alternations must not depend on PYTHONHASHSEED."""
    outputs = set()
    for seed in ("0", "1", "2", "3", "42"):
        env = dict(
            os.environ,
            PYTHONHASHSEED=seed,
            PYTHONPATH=str(REPO_ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        )
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        result = subprocess.run(  # nosec B603 - fixed argv, no shell
            [sys.executable, str(Path(__file__).resolve())],
            capture_output=True,
            text=True,
            env=env,
            cwd=REPO_ROOT,
            check=True,
        )
        outputs.add(result.stdout)
    assert len(outputs) == 1, "player-name alternation differs across hash seeds"


if __name__ == "__main__":
    print(_fingerprint())
