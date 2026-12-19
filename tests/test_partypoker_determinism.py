"""PartyPoker tournament parses must not depend on PYTHONHASHSEED.

Two bugs made a hand's parse depend on set iteration order:

- the player alternation was joined straight from a set, so its order -- and
  with it which of two prefix-colliding names (Player1 vs Player10) won --
  varied with the hash seed;
- the optional currency symbol was interpolated as a bare {CUR_SYM}?, which
  degenerates to ")?" when the symbol is empty (tournament chips): the wins /
  balance group became optional and the collect regex matched a bare player
  name, reading "Player10" as Player1 collecting 0.
"""

from __future__ import annotations

import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker

ROOT = Path(__file__).resolve().parents[1]
TOUR_FILE = "regression-test-files/tour/PartyPoker/Flop/NLHE-USD-STT-10-201104.new.hand.delimiter.txt"


def _hands():
    parser = PartyPoker(config=Config(), in_path=str(ROOT / TOUR_FILE), autostart=True)
    return list(parser.getProcessedHands())


def test_the_collect_regex_requires_the_win_marker_even_without_a_currency_symbol() -> None:
    """Tournament chips have an empty currency symbol; the win marker must stay mandatory."""
    parser = PartyPoker(config=Config(), in_path=str(ROOT / TOUR_FILE), autostart=False)
    hand = _hands()[5]
    parser.compilePlayerRegexs(hand)

    assert parser.re_CollectPot.search("Player10") is None, "a bare player name is not a collect"
    match = parser.re_CollectPot.search("Player10 wins 1,050 chips")
    assert match is not None
    assert match.group("PNAME") == "Player10"
    assert match.group("POT") == "1,050"


def test_the_player_alternation_prefers_the_longer_name() -> None:
    """Player1 must never shadow Player10, whatever the set iteration order."""
    parser = PartyPoker(config=Config(), in_path=str(ROOT / TOUR_FILE), autostart=False)
    hand = _hands()[5]
    parser.compilePlayerRegexs(hand)

    pattern = parser.re_CollectPot.pattern
    assert pattern.index("Player10") < pattern.index("Player1|"), pattern


def test_the_tournament_hands_collect_what_the_history_says() -> None:
    hands = _hands()
    by_id = {hand.handid: hand for hand in hands}

    hand = by_id["10315745714"]
    assert dict(hand.collectees) == {"Player10": Decimal("1050")}, "no spurious zero collectees"
    assert hand.totalpot == Decimal("1050.00")

    hand = by_id["10315746173"]
    assert dict(hand.collectees) == {"Player0": Decimal("2580")}


def test_the_parse_is_deterministic_across_hash_seeds() -> None:
    """The file's digest must be identical under different PYTHONHASHSEED values.

    Each subprocess re-parse must also collect the prefix-colliding hand
    correctly: one digest is not enough if every seed mis-parses the same way.
    """
    code = (
        "import sys; sys.path.insert(0, '.')\n"
        "from fpdb_3_legacy.Configuration import Config\n"
        "from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker\n"
        "from tests.helpers.parser_regression import hand_fingerprint, snapshot_digest\n"
        f"p = PartyPoker(config=Config(), in_path={TOUR_FILE!r}, autostart=True)\n"
        "hands = list(p.getProcessedHands())\n"
        "print('DIGEST:' + snapshot_digest([hand_fingerprint(h) for h in hands]))\n"
        "h = {hand.handid: hand for hand in hands}['10315745714']\n"
        "print('COLLECT:' + repr(sorted((k, str(v)) for k, v in h.collectees.items())))\n"
        "print('POT:' + str(h.totalpot))\n"
    )
    digests = set()
    collects = set()
    for seed in ("0", "1", "2", "3", "42"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        out = subprocess.run(  # nosec B603 - fixed argv, no shell
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env=env,
            timeout=120,
            check=False,
        )
        assert out.returncode == 0, out.stderr
        lines = out.stdout.splitlines()
        digests.add(next(line for line in lines if line.startswith("DIGEST:")))
        collects.add(next(line for line in lines if line.startswith("COLLECT:")))
        collects.add(next(line for line in lines if line.startswith("POT:")))
    assert len(digests) == 1, f"parse depends on the hash seed: {digests}"
    assert collects == {
        "COLLECT:[('Player10', '1050')]",
        "POT:1050.00",
    }, f"prefix-colliding hand mis-parsed under some seed: {collects}"
