"""Evidence-backed room profiles for fixed-limit decision timelines.

Profiles deliberately contain only rules supported for the exact parsed
room, variant, and structure. An absent cap or all-in threshold remains
unknown so :mod:`fixed_limit_eligibility` can retain known choices while
leaving raise rights unresolved.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules


@dataclass(frozen=True)
class FixedLimitProfile:
    """Immutable rules with evidence and a stable version identifier."""

    room: str
    variant: str
    structure: str
    version: str
    bet_sizes_by_street: tuple[tuple[int, Decimal], ...]
    max_full_bets: int | None
    heads_up_uncapped: bool | None
    all_in_full_bet_fraction: Decimal | None
    provenance: str

    def rules_for_street(self, street: int) -> FixedLimitRules | None:
        """Return rules only where this profile proves the round's size."""
        bet_size = dict(self.bet_sizes_by_street).get(street)
        if bet_size is None:
            return None
        return FixedLimitRules(
            bet_size=bet_size,
            max_full_bets=self.max_full_bets,
            all_in_full_bet_fraction=self.all_in_full_bet_fraction,
            rule_provenance=f"{self.version}; {self.provenance}",
        )


_POKERSTARS_27_3DRAW_RING_VERSION = "pokerstars-com-27-3draw-fixed-limit-ring-v1"
_POKERSTARS_27_3DRAW_RING_PROVENANCE = (
    "PokerStars 2-7 docs confirm the four betting rounds and fixed-limit game: "
    "https://www.pokerstars.com/poker/games/draw/2-7/ and "
    "https://www.pokerstars.com/poker/learn/news/pokerstars-introduces-5-card-draw-and-27-032335/. "
    "PokerStars Learn says the bet doubles after the second draw: "
    "https://www.pokerstars.com/poker/learn/strategies/intro-2-7-triple-draw/. "
    "PokerStarsToFpdb._adjustCurrencyAndBlinds normalizes the ring game's lower "
    "limit into gametype.bb (test_pokerstars.py::test_fixed_limit_holdem_still_uses_blind_mapping). "
    "Native source: regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt. "
    "No PokerStars cash-game cap, heads-up cap exception, or short-all-in "
    "reopening threshold is established here; those fields stay unknown."
)


def resolve_fixed_limit_profile(hand: Any) -> FixedLimitProfile | None:
    """Resolve only the production-supported PokerStars 2-7 FL cash path.

    The parser's normalized ``bb`` field is the first small bet for ring Draw
    games; its second fixed bet is twice that amount. Four betting rounds use
    small, small, big, big sizing. This says nothing about a cash game's cap or
    all-in reopening threshold, so both remain ``None``.
    """
    gametype = getattr(hand, "gametype", None)
    if not isinstance(gametype, dict):
        return None
    room = str(getattr(hand, "sitename", "") or "")
    if room != "PokerStars.COM":
        return None
    if gametype.get("type") != "ring":
        return None
    if gametype.get("base") != "draw" or gametype.get("category") != "27_3draw":
        return None
    if gametype.get("limitType") != "fl":
        return None
    try:
        small_bet = Decimal(str(gametype.get("bb")))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not small_bet.is_finite() or small_bet <= 0:
        return None
    return FixedLimitProfile(
        room=room,
        variant="27_3draw",
        structure="ring",
        version=_POKERSTARS_27_3DRAW_RING_VERSION,
        bet_sizes_by_street=(
            (0, small_bet),
            (1, small_bet),
            (2, small_bet * 2),
            (3, small_bet * 2),
        ),
        max_full_bets=None,
        heads_up_uncapped=None,
        all_in_full_bet_fraction=None,
        provenance=_POKERSTARS_27_3DRAW_RING_PROVENANCE,
    )
