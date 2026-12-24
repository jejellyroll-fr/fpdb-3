"""Production profile selection and conservative unknown-rule behavior."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, fixed_limit_timeline
from fpdb_3_legacy.fixed_limit_profiles import (
    FixedLimitProfile,
    FixedLimitProfileRules,
    resolve_fixed_limit_profile,
)
from tests.helpers import analytics_golden as golden


def test_native_pokerstars_27_3draw_ring_profile_uses_parser_sizing(tmp_path) -> None:
    """The supported path comes from a real PokerStars hand-history parse."""
    path = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt"
    )
    config = golden.build_config(tmp_path / "profile-parse")
    hands = golden.parse_golden_file(config, path)
    hand = next(hand for hand in hands if hand.gametype.get("category") == "27_3draw")

    profile = resolve_fixed_limit_profile(hand)

    assert profile is not None, (hand.sitename, hand.gametype)
    assert (profile.room, profile.variant, profile.structure) == (
        "PokerStars.COM",
        "27_3draw",
        "ring",
    )
    assert dict(profile.bet_sizes_by_street) == {
        0: Decimal("0.10"),
        1: Decimal("0.10"),
        2: Decimal("0.20"),
        3: Decimal("0.20"),
    }
    assert profile.rules_for_street(2).bet_size == Decimal("0.20")
    assert profile.rules_for_street(2).max_full_bets is None
    assert profile.rules_for_street(2).heads_up_uncapped is None
    assert profile.rules_for_street(2).all_in_full_bet_fraction is None
    assert profile.heads_up_uncapped is None
    assert profile.all_in_full_bet_fraction is None
    assert profile.version == "pokerstars-com-27-3draw-fixed-limit-ring-v1"
    assert "3-Draw-Limit-USD-0.10-0.20-200911.txt" in profile.provenance

    timeline = fixed_limit_timeline(
        hand.actions,
        hand.actionStreets,
        {str(player[1]): Decimal(str(player[2])) for player in hand.players},
        dict(profile.bet_sizes_by_street),
        profile.max_full_bets,
    )
    assert any(
        decision.can_check and decision.can_bet is True and decision.can_raise is None
        for decision in timeline.values()
    ), "a parsed opening decision has a live responder; unknown cap cannot affect its bet choice"
    assert any(
        decision.to_call > 0 and decision.can_call and decision.can_raise is None
        for decision in timeline.values()
    ), "after a bet, call remains known while raise stays unknown"


def test_unknown_cap_preserves_non_raise_decisions() -> None:
    profile = resolve_fixed_limit_profile(
        SimpleNamespace(
            sitename="PokerStars.COM",
            gametype={
                "type": "ring",
                "base": "draw",
                "category": "27_3draw",
                "limitType": "fl",
                "bb": "0.10",
            },
        )
    )
    assert profile is not None
    state = FixedLimitRound(
        stacks={"Hero": Decimal("1.00"), "Villain": Decimal("1.00")},
        commitments={"Villain": Decimal("0.20")},
        live_price=Decimal("0.20"),
    )

    decision = state.decision("Hero", profile.rules_for_street(2))

    assert decision.can_check is False
    assert decision.can_call is True
    assert decision.can_fold is True
    assert decision.can_raise is None
    assert decision.cap is None
    assert decision.rule_provenance.startswith(profile.version)


def test_resolver_does_not_extend_partial_evidence_to_other_rules() -> None:
    base = {
        "type": "ring",
        "base": "draw",
        "category": "27_3draw",
        "limitType": "fl",
        "bb": "0.10",
    }
    for sitename, gametype in (
        ("PokerStars.COM", {**base, "type": "tour"}),
        ("PokerStars.COM", {**base, "category": "a5_3draw"}),
        ("PokerStars.COM", {**base, "limitType": "pl"}),
        ("OtherRoom", base),
        ("PokerStars.COM", {**base, "bb": None}),
    ):
        assert resolve_fixed_limit_profile(
            SimpleNamespace(sitename=sitename, gametype=gametype)
        ) is None


def test_profile_rules_change_timeline_reopening_rights():
    def profile_for_threshold(fraction):
        return FixedLimitProfile(
            room="TestRoom",
            variant="test_draw",
            structure="ring",
            version=f"test-reopen-{fraction}",
            bet_sizes_by_street=((0, Decimal("1")),),
            rules=FixedLimitProfileRules(
                max_full_bets=4,
                heads_up_uncapped=False,
                all_in_full_bet_fraction=Decimal(fraction),
            ),
            provenance="explicit synthetic rule fixture",
        )

    actions = {
        "BLINDSANTES": [],
        "PREFLOP": [
            ("Hero", "bets", Decimal("1"), Decimal("1"), False),
            ("Short", "raises", Decimal("0.5"), Decimal("1.5"), Decimal("0.5"), True),
            ("Other", "calls", Decimal("1.5"), False),
            ("Hero", "calls", Decimal("0.5"), False),
        ],
    }

    timelines = {}
    for fraction in ("0.50", "0.75"):
        profile = profile_for_threshold(fraction)
        timelines[fraction] = fixed_limit_timeline(
            actions,
            ("BLINDSANTES", "PREFLOP"),
            {"Hero": Decimal("10"), "Short": Decimal("1"), "Other": Decimal("10")},
            dict(profile.bet_sizes_by_street),
            profile.max_full_bets,
            rules_by_street={0: profile.rules_for_street(0)},
        )

    assert timelines["0.50"][(0, 4)].can_raise is True
    assert timelines["0.75"][(0, 4)].can_raise is False
