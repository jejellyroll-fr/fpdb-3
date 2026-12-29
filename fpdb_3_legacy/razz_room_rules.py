"""Partial, evidence-backed rules for PokerStars cash Razz research."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from .fixed_limit_eligibility import FixedLimitRules

_PROVENANCE = (
    "pokerstars-com-cash-razz-sizing-v1; "
    "https://www.pokerstars.com/poker/games/razz/ ; "
    "https://www.pokerstars.com/poker/learn/lesson/strategies-for-razz/ ; "
    "bring-in from the explicit non-all-in third-street post; cap and reopening unknown"
)


def _supported_cash_game(hand: Any, game: Any) -> bool:
    if not isinstance(game, dict):
        return False
    scope = (game.get("type"), game.get("base"), game.get("category"), game.get("limitType"))
    return (getattr(hand, "sitename", None) == "PokerStars.COM" and scope == ("ring", "stud", "razz", "fl")
            and not game.get("homeGame") and game.get("mix") == "none")


def razz_cash_rules(hand: Any) -> dict[int, FixedLimitRules] | None:
    """Resolve only the parsed PokerStars cash format with a known bring-in.

    PokerStars normalizes the first fixed bet to bb for this format. Its
    Razz rules describe a small bet on fourth and doubled bets from fifth.
    No cap or short-all-in reopening rule is inferred from that sizing.
    """
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or not _supported_cash_game(hand, game):
        return None
    try:
        small = Decimal(str(game.get("bb")))
        if not small.is_finite() or small <= 0 or Decimal(str(game.get("sb"))) != small:
            return None
        posts = [action for action in (getattr(hand, "actions", {}) or {}).get("THIRD", ())
                 if len(action) >= 2 and str(action[1]).lower().replace("-", "").replace(" ", "") == "bringin"]
        if len(posts) != 1 or len(posts[0]) != 4 or posts[0][-1] is not False:
            return None
        bring_in = Decimal(str(posts[0][2]))
        if not bring_in.is_finite() or not 0 < bring_in < small:
            return None
    except (InvalidOperation, ValueError, TypeError):
        return None
    return {
        street: FixedLimitRules(
            bet_size=small if street < 2 else small * 2, max_full_bets=None,
            rule_provenance=_PROVENANCE, heads_up_uncapped=None, heads_up_timing="unknown",
            heads_up_population="unknown", blind_counts_toward_cap=None, opening_bet_counts_toward_cap=None,
            partial_all_in_counts_toward_cap=None, stud_bring_in=bring_in if street == 0 else None,
            completion_counts_toward_cap=None,
        )
        for street in range(5)
    }
