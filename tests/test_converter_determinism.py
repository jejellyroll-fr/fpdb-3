"""Converter regexes must not depend on PYTHONHASHSEED (#1230).

Two latent patterns made a hand's parse depend on the hash seed:

* the player-name alternation was joined straight from a ``set``, whose
  iteration order varies with ``PYTHONHASHSEED``. The compiled regexes therefore
  differed between runs, and a shorter name placed before a longer name it
  prefixes (``Player1`` vs ``Player10``, ``UTG`` vs ``UTG+1``) captured only the
  prefix wherever the pattern imposed no boundary after the name;
* PartyPoker interpolated the currency symbol as a bare ``{CUR_SYM}?``. Tournament
  chips map to an empty symbol, so the ``?`` quantified the preceding token
  instead of the symbol and the collect pattern matched a bare player name.

Both are fixed by ordering the names (longest first, then by name) and by
wrapping the symbol in its own group. These tests pin the ordering, prove the
compiled alternations are identical across hash seeds in a subprocess, and
re-parse a prefix-colliding tournament history under several seeds.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.AbsoluteToFpdb import Absolute
from fpdb_3_legacy.BetfairToFpdb import Betfair
from fpdb_3_legacy.BovadaToFpdb import Bovada
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from fpdb_3_legacy.PkrToFpdb import Pkr
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.UnibetToFpdb import Unibet
from fpdb_3_legacy.WinamaxToFpdb import Winamax

REPO_ROOT = Path(__file__).resolve().parent.parent
SEEDS = ("0", "1", "2", "3", "42")

# Every converter that built its player alternation from a set (#1230).
CONVERTERS = (
    Absolute,
    Betfair,
    Bovada,
    Fulltilt,
    GGPoker,
    KingsClub,
    PartyPoker,
    Pkr,
    PokerStars,
    Unibet,
    Winamax,
)

# Two prefix-colliding pairs, then filler names so that the set iteration order
# varies strongly with the hash seed.
PLAYER_NAMES = ("Player1", "Player10", "UTG", "UTG+1", "Alice", "Bob", "Charlie", "Dave")
EXPECTED_ORDER = sorted(PLAYER_NAMES, key=lambda name: (-len(name), name))

# A tournament history whose seats are Player0..Player10 and whose currency is
# tournament chips (an empty symbol): both patterns above meet in it.
PARTYPOKER_TOUR = REPO_ROOT / "regression-test-files/tour/PartyPoker/Flop/NLHE-USD-STT-10-201104.new.hand.delimiter.txt"

_PNAME_GROUP = re.compile(r"\(\?P<PNAME>((?:\\.|[^()\\])*)\)")


def _hand(names: tuple[str, ...] = PLAYER_NAMES, currency: str = "USD") -> SimpleNamespace:
    return SimpleNamespace(
        players=[(seat, name, "100") for seat, name in enumerate(names, start=1)],
        gametype={"currency": currency},
        handid="1",
    )


def _build(converter, hand: SimpleNamespace | None = None):
    """Instantiate a converter without running ``__init__`` and compile its regexes."""
    parser = converter.__new__(converter)
    parser.compiledPlayers = set()
    if converter is Bovada:
        parser.playersMap = {player[1]: player[0] for player in (hand or _hand()).players}
    parser.compilePlayerRegexs(hand or _hand())
    return parser


def _alternations(parser) -> list[list[str]]:
    """The player-name branches of every compiled regex that carries the alternation."""
    branches = []
    for value in vars(parser).values():
        if not isinstance(value, re.Pattern):
            continue
        for match in _PNAME_GROUP.finditer(value.pattern):
            if "|" in match.group(1):
                branches.append(re.split(r"(?<!\\)\|", match.group(1)))
    return branches


@pytest.mark.parametrize("converter", CONVERTERS, ids=lambda converter: converter.__name__)
def test_the_alternation_tries_the_longest_name_first(converter) -> None:
    """A name that prefixes another must never win, in any pattern of the converter."""
    branches = _alternations(_build(converter))

    assert branches, f"{converter.__name__} compiled no player-name alternation"
    expected = [re.escape(name) for name in EXPECTED_ORDER]
    for branch in branches:
        assert branch == expected, converter.__name__


def test_a_prefix_colliding_name_is_read_in_full() -> None:
    """GGPoker's dealt-cards pattern imposes no boundary after the player name.

    With the shorter name first in the alternation, "Dealt to Player10" matched
    with PNAME="Player1" and the cards were attributed to the wrong player.
    """
    parser = _build(GGPoker)

    for line, expected in (("Dealt to Player10", "Player10"), ("Dealt to UTG+1", "UTG+1")):
        match = parser.re_dealt_cards.search(line)
        assert match is not None, line
        assert match.group("PNAME") == expected, line


def test_the_collect_pattern_keeps_its_marker_without_a_currency_symbol() -> None:
    """Tournament chips have an empty symbol; the win marker must stay mandatory."""
    names = ("Player1", "Player10")
    parser = _build(PartyPoker, _hand(names=names, currency="T$"))

    assert parser.re_CollectPot.search("Player10") is None, "a bare player name is not a collect"
    match = parser.re_CollectPot.search("Player10 wins 1,050 chips")
    assert match is not None
    assert match.group("PNAME") == "Player10"
    assert match.group("POT") == "1,050"


def _run_child(source: str, seed: str) -> str:
    """Run a child under one hash seed and return what it printed."""
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(REPO_ROOT)}
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, "-c", source],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=env,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


_ALTERNATION_CHILD = textwrap.dedent(
    f"""
    import re
    import sys
    from types import SimpleNamespace

    sys.path.insert(0, {str(REPO_ROOT)!r})

    from fpdb_3_legacy.AbsoluteToFpdb import Absolute
    from fpdb_3_legacy.BetfairToFpdb import Betfair
    from fpdb_3_legacy.BovadaToFpdb import Bovada
    from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
    from fpdb_3_legacy.GGPokerToFpdb import GGPoker
    from fpdb_3_legacy.KingsClubToFpdb import KingsClub
    from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
    from fpdb_3_legacy.PkrToFpdb import Pkr
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
    from fpdb_3_legacy.UnibetToFpdb import Unibet
    from fpdb_3_legacy.WinamaxToFpdb import Winamax

    NAMES = ("Player1", "Player10", "UTG", "UTG+1", "Alice", "Bob", "Charlie", "Dave")
    CONVERTERS = (Absolute, Betfair, Bovada, Fulltilt, GGPoker, KingsClub, PartyPoker, Pkr, PokerStars, Unibet, Winamax)
    PNAME = re.compile(r"\\(\\?P<PNAME>((?:\\\\.|[^()\\\\])*)\\)")

    def alternations(parser):
        branches = []
        for value in vars(parser).values():
            if not isinstance(value, re.Pattern):
                continue
            for match in PNAME.finditer(value.pattern):
                if "|" in match.group(1):
                    branches.append(match.group(1))
        return branches

    for converter in CONVERTERS:
        parser = converter.__new__(converter)
        parser.compiledPlayers = set()
        if converter is Bovada:
            parser.playersMap = {{name: seat for seat, name in enumerate(NAMES, start=1)}}
        hand = SimpleNamespace(
            players=[(seat, name, "100") for seat, name in enumerate(NAMES, start=1)],
            gametype={{"currency": "USD"}},
            handid="1",
        )
        parser.compilePlayerRegexs(hand)
        for branch in alternations(parser):
            print(converter.__name__ + ":" + branch)
    """
)

_PARSE_CHILD = textwrap.dedent(
    f"""
    import sys

    sys.path.insert(0, {str(REPO_ROOT)!r})

    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
    from tests.helpers.parser_regression import hand_fingerprint, snapshot_digest

    parser = PartyPoker(config=Config(), in_path={str(PARTYPOKER_TOUR)!r}, autostart=True)
    hands = list(parser.getProcessedHands())
    print("DIGEST:" + snapshot_digest([hand_fingerprint(hand) for hand in hands]))
    for hand in hands:
        if hand.handid == "10315745714":
            print("COLLECTEES:" + repr(dict(hand.collectees)))
            print("TOTALPOT:" + str(hand.totalpot))
    """
)


def test_the_compiled_alternations_are_identical_across_hash_seeds() -> None:
    outputs = {_run_child(_ALTERNATION_CHILD, seed) for seed in SEEDS}

    assert len(outputs) == 1, "the compiled player alternations depend on the hash seed"


def test_the_tournament_parse_is_identical_across_hash_seeds() -> None:
    """Re-parse a prefix-colliding tournament history under several hash seeds."""
    outputs = {_run_child(_PARSE_CHILD, seed) for seed in SEEDS}

    assert len(outputs) == 1, "the parse depends on the hash seed"
    output = outputs.pop()
    assert "COLLECTEES:{'Player10': Decimal('1050')}" in output
    assert "TOTALPOT:1050.00" in output
