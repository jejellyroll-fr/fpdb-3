"""Versioned room evidence for Draw rules, including inactive candidates.

A published rule, a parser for another variant, and a synthetic test do not
establish a production profile. The exact site, variant, format and limit
must match the independently verified parser capability.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from .fixed_limit_eligibility import HeadsUpPopulation, HeadsUpTiming

CapabilityStatus = Literal["verified", "unverified", "unsupported"]
EvidenceLevel = Literal["official", "historical", "unknown"]


@dataclass(frozen=True)
class PropertyEvidence:
    """Evidence applies only to the named property and candidate scope."""

    property_name: str
    level: EvidenceLevel
    source_url: str | None
    accessed_on: str
    detail: str


@dataclass(frozen=True)
class ParserCapability:
    """Exact scope of a native parser verification."""

    site: str
    variant: str
    structure: str
    limit_type: str
    status: CapabilityStatus
    evidence: str

    def matches(self, candidate: DrawRoomEvidence) -> bool:
        return (self.site, self.variant, self.structure, self.limit_type) == (
            candidate.scope.site,
            candidate.scope.variant,
            candidate.scope.structure,
            candidate.scope.limit_type,
        )


@dataclass(frozen=True)
class RoomScope:
    """Exact normalized game scope to which the evidence applies."""

    site: str
    variant: str
    structure: str
    limit_type: str
    currency: str | None = None


@dataclass(frozen=True)
class RoomProvenance:
    """Operator attribution and the applicability of a rule version."""

    operator: str
    license_jurisdiction: str | None
    operator_source_url: str
    hand_jurisdiction: str | None
    version: str
    effective_date: str | None
    effective_until: str | None = None  # Exclusive end date when established.


@dataclass(frozen=True)
class DrawCapPolicy:
    """Cap accounting for blinds, opening bets and partial all-ins."""

    max_full_bets: int | None
    blind_counts_toward_cap: bool | None
    opening_bet_counts_toward_cap: bool | None
    partial_all_in_counts_toward_cap: bool | None


@dataclass(frozen=True)
class DrawHeadsUpPolicy:
    """Timing and population used for heads-up exceptions."""

    heads_up_uncapped: bool | None
    cash_heads_up_timing: HeadsUpTiming
    tournament_heads_up_timing: HeadsUpTiming
    heads_up_population: HeadsUpPopulation


@dataclass(frozen=True)
class DrawReopeningPolicy:
    """Threshold and accumulation policy for short all-ins."""

    all_in_full_bet_fraction: Decimal | None
    cumulative_short_all_ins: bool | None


@dataclass(frozen=True)
class DrawRulePolicy:
    """Published or unknown betting rules, independent of parser support."""

    sizing_multipliers: tuple[int, ...]
    cap: DrawCapPolicy
    heads_up: DrawHeadsUpPolicy
    reopening: DrawReopeningPolicy


@dataclass(frozen=True)
class ProfileVerification:
    """Independent production prerequisites for a rule candidate."""

    parser_capability: ParserCapability
    sizing_verified: bool = False
    decision_verified: bool = False
    production_enabled: bool = False


@dataclass(frozen=True)
class DrawRoomEvidence:
    """A rule candidate and its independently tracked activation prerequisites."""

    scope: RoomScope
    provenance: RoomProvenance
    policy: DrawRulePolicy
    evidence: tuple[PropertyEvidence, ...]
    verification: ProfileVerification

    @property
    def activation_blockers(self) -> tuple[str, ...]:
        """Return all missing gates, including an exact parser-scope check."""
        blockers = []
        parser = self.verification.parser_capability
        if not parser.matches(self) or parser.status != "verified" or not parser.evidence.strip():
            blockers.append("native_parser_unverified")
        if not self.verification.sizing_verified:
            blockers.append("parser_sizing_unverified")
        if not self.verification.decision_verified:
            blockers.append("native_decisions_unverified")
        if not self.provenance.hand_jurisdiction:
            blockers.append("hand_jurisdiction_unverified")
        if not self.provenance.effective_date:
            blockers.append("effective_date_unverified")
        if not self.verification.production_enabled:
            blockers.append("production_activation_not_approved")
        return tuple(blockers)


_PHENOM_RULES = "https://phenompoker.com/rules/draw/"


def _phenom_evidence(name: str, level: EvidenceLevel, detail: str) -> PropertyEvidence:
    return PropertyEvidence(name, level, _PHENOM_RULES if level == "official" else None, "2026-12-24", detail)


PHENOM_A5_3DRAW_RING_FL = DrawRoomEvidence(
    scope=RoomScope("Phenom", "a5_3draw", "ring", "fl"),
    provenance=RoomProvenance(
        operator="Phenom Poker S.A.",
        license_jurisdiction="Anjouan, Union of Comoros",
        operator_source_url="https://phenompoker.com/terms-of-service",
        # The operator license does not establish a particular hand jurisdiction.
        hand_jurisdiction=None,
        version="phenom-a5-3draw-fl-ring-evidence-v1",
        effective_date=None,
    ),
    policy=DrawRulePolicy(
        sizing_multipliers=(1, 1, 2, 2),
        cap=DrawCapPolicy(4, False, True, None),
        heads_up=DrawHeadsUpPolicy(True, "round_start", "tournament_field", "unknown"),
        reopening=DrawReopeningPolicy(None, None),
    ),
    evidence=(
        _phenom_evidence("variant", "official", "Five cards, three draws, ace-to-five low only."),
        _phenom_evidence("sizing", "official", "Small bet twice, big bet twice."),
        _phenom_evidence("cap", "official", "Up to four bets and raises per round."),
        _phenom_evidence("blind_accounting", "official", "The big blind does not consume a cap unit."),
        _phenom_evidence("heads_up_cash", "official", "Exception applies when a cash round starts with two players."),
        _phenom_evidence("heads_up_tournament", "official", "Tournament exception applies with two left in the field."),
        _phenom_evidence(
            "all_in_population", "unknown", "Treatment of an already all-in player in the count is unspecified."
        ),
        _phenom_evidence("reopening", "unknown", "No applicable short all-in threshold established."),
        _phenom_evidence("accumulation", "unknown", "No applicable cumulative short-all-in rule established."),
        _phenom_evidence("partial_cap", "unknown", "No applicable partial raise cap accounting established."),
        _phenom_evidence("timeout", "official", "Draw timeout results in a stand pat; export cause is unverified."),
    ),
    verification=ProfileVerification(
        parser_capability=ParserCapability(
            "Phenom",
            "a5_3draw",
            "ring",
            "fl",
            "unverified",
            "No verified native A-5 fixed-limit cash export; 2-7 cash support cannot be transferred.",
        ),
    ),
)

def _phenom_27_evidence(name: str, level: EvidenceLevel, detail: str) -> PropertyEvidence:
    return PropertyEvidence(name, level, _PHENOM_RULES if level == "official" else None, "2026-12-28", detail)


PHENOM_27_3DRAW_RING_FL = DrawRoomEvidence(
    scope=RoomScope("Phenom", "27_3draw", "ring", "fl", "USD"),
    provenance=RoomProvenance(
        operator="Phenom Poker S.A.",
        license_jurisdiction="Anjouan, Union of Comoros",
        operator_source_url="https://phenompoker.com/terms-of-service",
        hand_jurisdiction=None,
        version="phenom-27-3draw-fl-ring-evidence-v1",
        effective_date=None,
    ),
    policy=DrawRulePolicy(
        sizing_multipliers=(1, 1, 2, 2),
        cap=DrawCapPolicy(4, False, True, None),
        heads_up=DrawHeadsUpPolicy(True, "round_start", "tournament_field", "unknown"),
        reopening=DrawReopeningPolicy(None, None),
    ),
    evidence=(
        _phenom_27_evidence("variant", "official", "2-7 triple draw uses five cards and three draws."),
        _phenom_27_evidence("sizing", "official", "Small bet in rounds one and two, big bet in three and four."),
        _phenom_27_evidence("cap", "official", "Four bets or raises per round in fixed limit."),
        _phenom_27_evidence("blind_accounting", "official", "The big blind does not count toward the cap."),
        _phenom_27_evidence("heads_up_cash", "official", "Cash exception applies when the round starts with two."),
        _phenom_27_evidence("heads_up_tournament", "official", "Tournament exception uses the remaining field."),
        _phenom_27_evidence("all_in_population", "unknown", "Treatment of an all-in player in the count is unspecified."),
        _phenom_27_evidence("reopening", "unknown", "No applicable short all-in threshold established."),
        _phenom_27_evidence("accumulation", "unknown", "No applicable cumulative short-all-in rule established."),
        _phenom_27_evidence("partial_cap", "unknown", "No applicable partial raise cap accounting established."),
    ),
    verification=ProfileVerification(
        parser_capability=ParserCapability(
            "Phenom", "27_3draw", "ring", "fl", "verified",
            "#1569 native USD cash parser; tests/test_phenom_converter.py and test_phenom_research_navigation.py.",
        ),
    ),
)

_CANDIDATES = (PHENOM_A5_3DRAW_RING_FL, PHENOM_27_3DRAW_RING_FL)


def matching_draw_room_evidence(hand: Any) -> tuple[DrawRoomEvidence, ...]:
    """Find exact-scope candidates without choosing a rule version."""
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or game.get("base") != "draw":
        return ()
    scope = (getattr(hand, "sitename", None), game.get("category"), game.get("type"), game.get("limitType"))
    return tuple(
        candidate
        for candidate in _CANDIDATES
        if (candidate.scope.site, candidate.scope.variant, candidate.scope.structure, candidate.scope.limit_type) == scope
        and (candidate.scope.currency is None or candidate.scope.currency == game.get("currency"))
    )


def resolve_draw_room_evidence(hand: Any) -> DrawRoomEvidence | None:
    """Return a candidate only when the scope identifies a single snapshot."""
    matches = matching_draw_room_evidence(hand)
    return matches[0] if len(matches) == 1 else None
