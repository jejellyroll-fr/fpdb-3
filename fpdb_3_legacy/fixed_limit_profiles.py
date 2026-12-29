"""Evidence-backed room profiles for fixed-limit decision timelines.

Profiles deliberately contain only rules supported for the exact parsed
room, variant, and structure. An absent cap or all-in threshold remains
unknown so :mod:`fixed_limit_eligibility` can retain known choices while
leaving raise rights unresolved.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast

from fpdb_3_legacy.draw_room_evidence import DrawRoomEvidence, matching_draw_room_evidence
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules, HeadsUpPopulation, HeadsUpTiming


@dataclass(frozen=True)
class FixedLimitProfileRules:
    """Unresolved raise-limit details carried together as profile policy."""

    max_full_bets: int | None
    heads_up_uncapped: bool | None
    all_in_full_bet_fraction: Decimal | None
    heads_up_timing: HeadsUpTiming | None = None
    heads_up_population: HeadsUpPopulation = "nonfolded"
    blind_counts_toward_cap: bool | None = True
    opening_bet_counts_toward_cap: bool | None = True
    partial_all_in_counts_toward_cap: bool | None | Literal["legacy"] = "legacy"
    cumulative_short_all_ins: bool | None = None


@dataclass(frozen=True)
class FixedLimitProfile:
    """Immutable rules with evidence and a stable version identifier."""

    room: str
    variant: str
    structure: str
    version: str
    bet_sizes_by_street: tuple[tuple[int, Decimal], ...]
    rules: FixedLimitProfileRules
    provenance: str

    @property
    def max_full_bets(self) -> int | None:
        return self.rules.max_full_bets

    @property
    def heads_up_uncapped(self) -> bool | None:
        return self.rules.heads_up_uncapped

    @property
    def all_in_full_bet_fraction(self) -> Decimal | None:
        return self.rules.all_in_full_bet_fraction

    def rules_for_street(
        self, street: int, *, tournament_players_remaining: int | None = None, table_max_seats: int | None = None
    ) -> FixedLimitRules | None:
        """Return rules only where this profile proves the round's size."""
        bet_size = dict(self.bet_sizes_by_street).get(street)
        if bet_size is None:
            return None
        return FixedLimitRules(
            bet_size=bet_size,
            max_full_bets=self.max_full_bets,
            all_in_full_bet_fraction=self.all_in_full_bet_fraction,
            rule_provenance=f"{self.version}; {self.provenance}",
            heads_up_uncapped=self.heads_up_uncapped,
            heads_up_timing=self.rules.heads_up_timing,
            heads_up_population=self.rules.heads_up_population,
            tournament_players_remaining=tournament_players_remaining,
            table_max_seats=table_max_seats,
            blind_counts_toward_cap=self.rules.blind_counts_toward_cap,
            opening_bet_counts_toward_cap=self.rules.opening_bet_counts_toward_cap,
            partial_all_in_counts_toward_cap=self.rules.partial_all_in_counts_toward_cap,
            cumulative_short_all_ins=self.rules.cumulative_short_all_ins,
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


def _small_bet(game: dict[str, Any]) -> Decimal | None:
    try:
        value = Decimal(str(game.get("bb")))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return value if value.is_finite() and value > 0 else None


def _candidate_may_apply(candidate: DrawRoomEvidence, hand: Any) -> bool:
    """Exclude only versions proven to belong to another jurisdiction or period."""
    jurisdiction = getattr(hand, "rule_jurisdiction", None)
    candidate_jurisdiction = candidate.provenance.hand_jurisdiction
    if jurisdiction and candidate_jurisdiction and jurisdiction != candidate_jurisdiction:
        return False
    try:
        effective = date.fromisoformat(candidate.provenance.effective_date) if candidate.provenance.effective_date else None
        until = date.fromisoformat(candidate.provenance.effective_until) if candidate.provenance.effective_until else None
    except ValueError:
        return True  # Invalid dates cannot establish that the versions are disjoint.
    if effective and until and until <= effective:
        return True
    played = getattr(hand, "startTime", None)
    if isinstance(played, datetime):
        played = played.date()
    if not isinstance(played, date):
        return True
    return (effective is None or played >= effective) and (until is None or played < until)


def _candidate_applies(candidate: DrawRoomEvidence, hand: Any) -> bool:
    """Require an enabled version with explicit jurisdiction and start date."""
    if candidate.activation_blockers or candidate.scope.structure != "ring":
        return False
    if getattr(hand, "rule_jurisdiction", None) != candidate.provenance.hand_jurisdiction:
        return False
    try:
        effective = date.fromisoformat(candidate.provenance.effective_date or "")
        if candidate.provenance.effective_until:
            if date.fromisoformat(candidate.provenance.effective_until) <= effective:
                return False
    except ValueError:
        return False
    return isinstance(getattr(hand, "startTime", None), date) and _candidate_may_apply(candidate, hand)


def _candidate_profile(candidate: DrawRoomEvidence, hand: Any, game: dict[str, Any]) -> FixedLimitProfile | None:
    """Activate only an independently verified, exact-scope room candidate."""
    if not _candidate_applies(candidate, hand):
        return None
    small_bet = _small_bet(game)
    if small_bet is None or len(candidate.policy.sizing_multipliers) != 4:
        return None
    return FixedLimitProfile(
        room=candidate.scope.site,
        variant=candidate.scope.variant,
        structure=candidate.scope.structure,
        version=candidate.provenance.version,
        bet_sizes_by_street=tuple(
            (street, small_bet * multiplier) for street, multiplier in enumerate(candidate.policy.sizing_multipliers)
        ),
        rules=FixedLimitProfileRules(
            max_full_bets=candidate.policy.cap.max_full_bets,
            heads_up_uncapped=candidate.policy.heads_up.heads_up_uncapped,
            all_in_full_bet_fraction=candidate.policy.reopening.all_in_full_bet_fraction,
            heads_up_timing=candidate.policy.heads_up.cash_heads_up_timing,
            heads_up_population=candidate.policy.heads_up.heads_up_population,
            blind_counts_toward_cap=candidate.policy.cap.blind_counts_toward_cap,
            opening_bet_counts_toward_cap=candidate.policy.cap.opening_bet_counts_toward_cap,
            partial_all_in_counts_toward_cap=candidate.policy.cap.partial_all_in_counts_toward_cap,
            cumulative_short_all_ins=candidate.policy.reopening.cumulative_short_all_ins,
        ),
        provenance="; ".join(
            f"{item.property_name}: {item.level} {item.source_url or ''}" for item in candidate.evidence
        ),
    )


def resolve_fixed_limit_profile(hand: Any) -> FixedLimitProfile | None:
    """Resolve a verified production profile for the exact parsed scope.

    The parser's normalized ``bb`` field is the first small bet for ring Draw
    games; its second fixed bet is twice that amount. Four betting rounds use
    small, small, big, big sizing. This says nothing about a cash game's cap or
    all-in reopening threshold, so both remain ``None``.
    """
    room = str(getattr(hand, "sitename", "") or "")
    gametype = getattr(hand, "gametype", None)
    candidates = matching_draw_room_evidence(hand)
    if candidates:
        possible = [candidate for candidate in candidates if _candidate_may_apply(candidate, hand)]
        if len(possible) != 1 or not isinstance(gametype, dict):
            return None
        return _candidate_profile(possible[0], hand, gametype)
    supported = (
        isinstance(gametype, dict)
        and room == "PokerStars.COM"
        and gametype.get("type") == "ring"
        and gametype.get("base") == "draw"
        and gametype.get("category") == "27_3draw"
        and gametype.get("limitType") == "fl"
    )
    if not supported:
        return None
    gametype = cast(dict[str, Any], gametype)
    small_bet = _small_bet(gametype)
    if small_bet is None:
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
        rules=FixedLimitProfileRules(
            max_full_bets=None,
            heads_up_uncapped=None,
            all_in_full_bet_fraction=None,
            heads_up_timing="unknown",
            heads_up_population="unknown",
            blind_counts_toward_cap=None,
            opening_bet_counts_toward_cap=None,
            partial_all_in_counts_toward_cap=None,
        ),
        provenance=_POKERSTARS_27_3DRAW_RING_PROVENANCE,
    )
