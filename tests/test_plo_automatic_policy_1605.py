"""Automatic PLO4 policy is restricted to declared standard PokerStars cash hands."""
from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.hand_provenance import SourceKind, SourceReason
from fpdb_3_legacy.raise_eligibility import resolve_pot_limit_policy
from tests.test_plo_check_raise_policy_1605 import _hand


def native_hand():
    hand = _hand("call")
    hand.source_provenance = replace(
        hand.source_provenance, room="PokerStars.COM", kind=SourceKind.NATIVE, reason=SourceReason.DECLARED
    )
    return hand


def test_native_standard_cash_policy():
    hand = native_hand()
    policy = resolve_pot_limit_policy(hand)
    assert policy is not None
    assert policy.maximum_raise_to(live_price=Decimal("100"), pot_before=Decimal("200"),
                                   to_call=Decimal("100")) == Decimal("400")


@pytest.mark.parametrize("changes", [
    {"room": "Other"}, {"kind": SourceKind.CONVERTED}, {"reason": SourceReason.COMPATIBILITY},
    {"text_format": "Other"},
])
def test_unverified_source_never_selects_policy(changes):
    hand = native_hand()
    hand.source_provenance = replace(hand.source_provenance, **changes)
    assert resolve_pot_limit_policy(hand) is None


@pytest.mark.parametrize("changes", [
    {"type": "tour"}, {"category": "omaha8"}, {"fast": True}, {"homeGame": True},
    {"mix": "mixed"}, {"split": True}, {"bb": "NaN"}, {"sb": "0"},
])
def test_unsupported_game_never_selects_policy(changes):
    hand = native_hand()
    hand.gametype.update(changes)
    assert resolve_pot_limit_policy(hand) is None


@pytest.mark.parametrize("post", [
    ("Active", "ante", Decimal("0.01")),
    ("Active", "straddle", Decimal("0.20")),
])
def test_extra_posts_never_select_policy(post):
    hand = native_hand()
    hand.actions[hand.actionStreets[0]].append(post)
    assert resolve_pot_limit_policy(hand) is None


def test_short_blind_never_selects_policy():
    hand = native_hand()
    posts = hand.actions[hand.actionStreets[0]]
    posts[1] = (posts[1][0], posts[1][1], Decimal("0.09"), False)
    assert resolve_pot_limit_policy(hand) is None
