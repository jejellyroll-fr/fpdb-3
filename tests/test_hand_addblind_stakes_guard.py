"""Defensive guard for the blind-posting Decimal(str(None)) crash (#1300).

``Hand.addBlind`` re-derives blind amounts from the gametype stakes for the
``both`` and ``secondsb`` blind types::

    amount = Decimal(str(self.bb))   # Hand.py:1368
    sb = Decimal(str(self.sb))       # Hand.py:1369 / :1375

When the parser never read the stakes (``self.sb``/``self.bb`` are ``None`` --
292 corpus hands, see #1294), ``Decimal(str(None))`` raises
``decimal.InvalidOperation`` and the import crashes. Measured on the parser
corpus (934 files, 7594 hands): the path is LIVE (355 ``both`` + 24
``secondsb`` blind actions corpus-wide) but no stakes-None hand carries such an
action, so no corpus file reaches the crash -- the reachable state is
constructed synthetically below, which is the red-on-base proof.

The guard (#1300): each ``Decimal(str(self.sb/bb))`` is now taken only when the
gametype value is on file. For ``both`` with no ``bb`` on file the amount
parsed from the action text is kept (it is real data -- the player did post
it); with no ``sb`` on file the sb common-money recording is skipped with a
warning. Real-stakes hands execute exactly the old code path (pinned by the
control tests below), so parser behavior is byte-identical for every hand that
parsed before.

Follow-up (#1310 review): the guard's partial-stakes branches (exactly one of
``sb``/``bb`` on file -- unreachable in the corpus, no hand has one) violated
chip conservation, found in review:

- ``secondsb`` with no ``sb`` on file debited the parsed posting from the
  stack but recorded no pot contribution (the amount was already zeroed and
  the common-money recording skipped) -- chips destroyed. The parsed posting
  is the dead-blind contribution on file, so it is now preserved as common
  money.
- ``both`` with ``sb`` known but ``bb`` unknown kept the full parsed posting
  as the live bet AND added the sb again as common money -- chips created and
  the live bet overstated. The known dead portion is now subtracted from the
  parsed total before the live contribution is recorded.

The both-None ``both`` case is unchanged (parsed amount kept as the live bet,
no common money -- already chip-conserved, pinned below). Each fix is pinned
by a synthetic test that fails on the #1310 head with the measured
conservation violation.

Follow-up (#1319): the remaining partial-stakes branch -- ``both`` with
``bb`` known but ``sb`` unknown -- debited the parsed total from the stack
but recorded only the nominal bb as the live bet, dropping the dead portion
(parsed - bb) instead of recording it as common money: stack -3, pot +1, two
chips destroyed. The live bet is now capped at the parsed total and the dead
portion is preserved as common money, so the stack delta equals the pot delta
in every case. The existing pin below documented the dropping behavior and is
updated to the conserved one (red on the parent head).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from fpdb_3_legacy.Hand import Hand, Pot

PLAYER = "alice"


def make_blind_hand(sb: Any, bb: Any) -> Any:
    """A bare Hand carrying exactly what addBlind() reads.

    Constructed with Hand.__new__ because no corpus hand reaches the
    both/secondsb + stakes-None state (#1300 evidence); the attribute set
    mirrors Hand.__init__ (actions/bets/lastBet per street, pot with the
    player registered, stacks, posted).
    """
    hand = Hand.__new__(Hand)
    hand.handid = "1"
    hand.gametype = {"category": "holdem", "base": "hold", "limitType": "nl"}
    hand.sb = sb
    hand.bb = bb
    hand.players = [(0, PLAYER, 0, True)]
    hand.player_exists_cache = {PLAYER}
    hand.stacks = {PLAYER: Decimal("100")}
    hand.actions = {"BLINDSANTES": []}
    hand.bets = {"BLINDSANTES": {PLAYER: []}, "PREFLOP": {PLAYER: []}}
    hand.lastBet = {"BLINDSANTES": 0, "PREFLOP": 0}
    hand.posted = []
    hand.pot = Pot()
    hand.pot.addPlayer(PLAYER)
    return hand


def assert_chip_conserved(hand: Any, stack_before: Decimal) -> None:
    """The stack delta must equal the pot delta (committed + common money).

    Money leaves the stack exactly once (the parsed posting, debited at the
    top of addBlind) and must enter the pot exactly once -- as live
    (committed) or dead (common) money. markTotal() sums both, so a mismatch
    here under- or over-states every total built on it.
    """
    stack_delta = stack_before - hand.stacks[PLAYER]
    pot_delta = hand.pot.committed[PLAYER] + hand.pot.common[PLAYER]
    assert stack_delta == pot_delta, f"chip conservation violated: stack -{stack_delta} but pot +{pot_delta}"


def test_addblind_both_with_unparsed_stakes_does_not_crash() -> None:
    """bb and sb both None + 'both' blind: InvalidOperation on the base."""
    hand = make_blind_hand(sb=None, bb=None)
    hand.addBlind(PLAYER, "both", "3")
    # the action itself is always recorded, from the parsed text amount
    assert hand.actions["BLINDSANTES"] == [(PLAYER, "both", Decimal("3"), False)]
    # no bb on file: the parsed amount is kept as the street bet
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("3")]
    assert hand.pot.committed[PLAYER] == Decimal("3")
    # no sb on file: no sb common-money recording
    assert hand.bets["BLINDSANTES"][PLAYER] == []
    assert hand.pot.common[PLAYER] == Decimal("0")


def test_addblind_both_unparsed_stakes_chip_conserved_control() -> None:
    """Control: the merged guard's both-None case already conserves chips
    (parsed kept as the live bet, no common money) -- keep it intact."""
    hand = make_blind_hand(sb=None, bb=None)
    hand.addBlind(PLAYER, "both", "3")
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("3")]
    assert hand.pot.common[PLAYER] == Decimal("0")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_secondsb_with_unparsed_stakes_does_not_crash() -> None:
    """sb None + 'secondsb' blind: InvalidOperation on the pre-#1300 base.

    Follow-up expectation (review finding on #1310): with no nominal sb on
    file the parsed posting is preserved as common money -- the stack was
    already debited it, so dropping it destroyed chips. Red on the #1310
    head, where common money stayed 0.
    """
    hand = make_blind_hand(sb=None, bb=None)
    hand.addBlind(PLAYER, "secondsb", "1")
    assert hand.actions["BLINDSANTES"] == [(PLAYER, "secondsb", Decimal("1"), False)]
    # secondsb always zeroes the street (live) amount
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("0")]
    assert hand.pot.committed[PLAYER] == Decimal("0")
    # the parsed dead blind is preserved as common money (was dropped)
    assert hand.bets["BLINDSANTES"][PLAYER] == [Decimal("1")]
    assert hand.pot.common[PLAYER] == Decimal("1")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_secondsb_no_sb_on_file_preserves_parsed_dead_blind() -> None:
    """Review finding (Hand.py:1399): sb None + 'secondsb' debited the parsed
    posting from the stack but recorded no pot contribution -- stack -1,
    pot +0. The parsed posting is the dead-blind contribution on file;
    preserve it as common money. bb is irrelevant to this branch, so both
    bb states are pinned. Red on the #1310 head."""
    for bb in (None, "2"):
        hand = make_blind_hand(sb=None, bb=bb)
        hand.addBlind(PLAYER, "secondsb", "1")
        assert hand.stacks[PLAYER] == Decimal("99")
        assert hand.pot.committed[PLAYER] == Decimal("0")
        assert hand.bets["PREFLOP"][PLAYER] == [Decimal("0")]
        assert hand.pot.common[PLAYER] == Decimal("1")
        assert_chip_conserved(hand, Decimal("100"))


def test_addblind_both_sb_known_bb_none_subtracts_dead_portion() -> None:
    """Review finding (Hand.py:1382): sb known, bb None -- the fallback kept
    the full parsed 'both' posting as the live bet and added the sb again as
    common money: stack -3, pot +4, live bet recorded as 3 instead of 2.
    Subtract the known dead portion from the parsed total before recording
    the live contribution. Red on the #1310 head."""
    hand = make_blind_hand(sb="1", bb=None)
    hand.addBlind(PLAYER, "both", "3")
    assert hand.stacks[PLAYER] == Decimal("97")
    # live bet = parsed total - known dead sb portion
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("2")]
    assert hand.pot.committed[PLAYER] == Decimal("2")
    # the dead sb portion is still recorded as common money
    assert hand.bets["BLINDSANTES"][PLAYER] == [Decimal("1")]
    assert hand.pot.common[PLAYER] == Decimal("1")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_both_sb_known_bb_none_parsed_below_sb_capped() -> None:
    """Defensive edge of the same branch: parsed total below the nominal sb
    (inconsistent partial data). The dead portion is capped at what was
    actually posted, so no chips are invented and no negative bet is
    recorded -- conservation still holds. Red on the #1310 head."""
    hand = make_blind_hand(sb="5", bb=None)
    hand.addBlind(PLAYER, "both", "3")
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("0")]
    assert hand.pot.committed[PLAYER] == Decimal("0")
    assert hand.pot.common[PLAYER] == Decimal("3")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_both_with_only_bb_on_file() -> None:
    """#1319: bb present, sb None -- the dead portion (parsed - live) is
    recorded as common money instead of being dropped. Red on the parent
    head, where the sb-skip dropped it (stack -3, pot +1, two chips
    destroyed)."""
    hand = make_blind_hand(sb=None, bb="1")
    hand.addBlind(PLAYER, "both", "3")
    assert hand.stacks[PLAYER] == Decimal("97")
    # the live bet stays the nominal bb (capped at the parsed total)
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("1")]
    assert hand.pot.committed[PLAYER] == Decimal("1")
    # the dead portion is preserved as common money (was dropped)
    assert hand.bets["BLINDSANTES"][PLAYER] == [Decimal("2")]
    assert hand.pot.common[PLAYER] == Decimal("2")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_both_only_bb_on_file_parsed_below_bb_capped() -> None:
    """#1319 edge: parsed total below the nominal bb -- the live bet is capped
    at the parsed total, so no bet above what was actually posted is recorded
    and conservation still holds (dead portion 0). Red on the parent head."""
    hand = make_blind_hand(sb=None, bb="5")
    hand.addBlind(PLAYER, "both", "3")
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("3")]
    assert hand.pot.committed[PLAYER] == Decimal("3")
    assert hand.pot.common[PLAYER] == Decimal("0")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_both_with_real_stakes_semantics_unchanged() -> None:
    """Control pin: real stakes execute exactly the old code path."""
    hand = make_blind_hand(sb="0.50", bb="1")
    hand.addBlind(PLAYER, "both", "1.50")
    # amount re-derived from bb, sb recorded as common money -- the old behavior
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("1")]
    assert hand.bets["BLINDSANTES"][PLAYER] == [Decimal("0.50")]
    assert hand.pot.common[PLAYER] == Decimal("0.50")
    assert hand.pot.committed[PLAYER] == Decimal("1")
    assert hand.actions["BLINDSANTES"] == [(PLAYER, "both", Decimal("1.50"), False)]
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_secondsb_with_real_stakes_semantics_unchanged() -> None:
    """Control pin: real stakes execute exactly the old code path."""
    hand = make_blind_hand(sb="0.50", bb="1")
    hand.addBlind(PLAYER, "secondsb", "0.50")
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("0")]
    assert hand.bets["BLINDSANTES"][PLAYER] == [Decimal("0.50")]
    assert hand.pot.common[PLAYER] == Decimal("0.50")
    assert hand.pot.committed[PLAYER] == Decimal("0")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_short_dead_blind_preserves_actual_post() -> None:
    """A caller reporting actual all-in posts can record a short dead blind."""
    hand = make_blind_hand(sb="2", bb="4")
    hand.addBlind(PLAYER, "secondsb", "0.50", actual_post=True)
    assert hand.stacks[PLAYER] == Decimal("99.50")
    assert hand.pot.common[PLAYER] == Decimal("0.50")
    assert hand.pot.committed[PLAYER] == 0
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_short_combined_post_preserves_actual_post() -> None:
    """An all-in combined post can also be below the two nominal blinds."""
    hand = make_blind_hand(sb="2", bb="4")
    hand.addBlind(PLAYER, "both", "3", actual_post=True)
    assert hand.stacks[PLAYER] == Decimal("97")
    assert hand.pot.common[PLAYER] == Decimal("2")
    assert hand.pot.committed[PLAYER] == Decimal("1")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_explicit_dead_post_preserves_full_amount() -> None:
    hand = make_blind_hand(sb="2", bb="4")
    hand.addBlind(PLAYER, "secondsb", "3", actual_post=True)
    assert hand.pot.common[PLAYER] == Decimal("3")
    assert_chip_conserved(hand, Decimal("100"))


def test_addblind_plain_blinds_do_not_touch_the_guard() -> None:
    """Control pin: small/big blind actions never enter the guarded blocks."""
    hand = make_blind_hand(sb=None, bb=None)
    hand.addBlind(PLAYER, "small blind", "0.50")
    hand.addBlind(PLAYER, "big blind", "1")
    assert hand.actions["BLINDSANTES"] == [
        (PLAYER, "small blind", Decimal("0.50"), False),
        (PLAYER, "big blind", Decimal("1"), False),
    ]
    assert hand.bets["PREFLOP"][PLAYER] == [Decimal("0.50"), Decimal("1")]
    assert hand.pot.common[PLAYER] == Decimal("0")


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
