"""Scoped hand identities for mixed-game contributor batches (#1627)."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_scoped_identities import (
    HandIdentities,
    IdentityConflict,
    IdentityScope,
    build_scoped_aliases,
    identities_from_pokerstars,
)
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers import analytics_golden as golden

STARS = IdentityScope("PokerStars", "account-one")
OTHER = IdentityScope("PokerStars", "account-two")


def test_rotations_and_event_only_names_remain_distinct():
    hands = (
        HandIdentities(STARS, ((1, "Alice"), (2, "Bob"), (3, "Zoë")), ("Late player",), "Zoë"),
        HandIdentities(STARS, ((1, "Bob"), (4, "Zoë")), private_hero="Zoë"),
        HandIdentities(STARS, ((1, "Alice"), (2, "Bob"))),
        HandIdentities(OTHER, ((1, "Alice"), (2, "Bob")), private_hero="Alice"),
    )
    aliases = build_scoped_aliases(hands)
    assert aliases.names == build_scoped_aliases(reversed(hands)).names
    assert len(set(aliases.names.values())) == len(aliases.names)
    assert aliases.alias(STARS, "Zoë").startswith("Hero")
    assert aliases.alias(OTHER, "Alice").startswith("Hero")
    assert aliases.alias(STARS, "Alice") != aliases.alias(OTHER, "Alice")
    assert aliases.alias(STARS, "Late player") not in {aliases.alias(STARS, "Bob"), aliases.alias(STARS, "Zoë")}


def test_missing_private_deal_does_not_invent_a_hero():
    aliases = build_scoped_aliases([HandIdentities(STARS, ((1, "Alice"), (2, "Bob")))])
    assert all(not alias.startswith("Hero") for alias in aliases.names.values())


@pytest.mark.parametrize("evidence", ["selected", "account"])
def test_conflicting_hero_evidence_is_rejected(evidence):
    hands = [HandIdentities(STARS, ((1, "Alice"), (2, "Bob")), private_hero="Alice")]
    kwargs = {"selected_heroes" if evidence == "selected" else "account_heroes": {STARS: "Bob"}}
    with pytest.raises(IdentityConflict, match="conflicting hero evidence") as error:
        build_scoped_aliases(hands, **kwargs)
    assert "Alice" not in str(error.value)
    assert "Bob" not in str(error.value)


def test_two_private_heroes_in_one_scope_are_rejected():
    hands = [HandIdentities(STARS, ((1, "Alice"), (2, "Bob")), private_hero=name) for name in ("Alice", "Bob")]
    with pytest.raises(IdentityConflict, match="conflicting hero evidence"):
        build_scoped_aliases(hands)


@pytest.mark.parametrize("seats", [((1, "Alice"), (2, "Alice")), ((1, "Alice"), (1, "Bob"))])
def test_conflicting_seats_are_rejected_before_aliasing(seats):
    with pytest.raises(IdentityConflict, match="conflicting seat identities"):
        build_scoped_aliases([HandIdentities(STARS, seats)])


def test_unknown_hero_and_unknown_lookup_fail_closed():
    hand = HandIdentities(STARS, ((1, "Alice"),), ("Observer",))
    with pytest.raises(IdentityConflict, match="no matching seat"):
        build_scoped_aliases([hand], selected_heroes={STARS: "Observer"})
    with pytest.raises(IdentityConflict, match="does not match"):
        build_scoped_aliases([HandIdentities(STARS, ((1, "Alice"),), private_hero="Bob")])
    with pytest.raises(IdentityConflict, match="unknown player"):
        build_scoped_aliases([hand]).alias(STARS, "Missing")


def test_source_names_cannot_collide_with_generated_aliases():
    names = ("Hero", "hero2", "Player0001", "Alice", "Alice Smith", "Álice")
    hand = HandIdentities(STARS, tuple(enumerate(names, 1)), private_hero="Alice")
    aliases = build_scoped_aliases([hand])
    assert not {name.casefold() for name in names} & {alias.casefold() for alias in aliases.names.values()}
    assert len(set(aliases.names.values())) == len(names)


def test_stud_upcards_do_not_identify_hero():
    parser = get_parser_class("PokerStars").__new__(get_parser_class("PokerStars"))
    hand = SimpleNamespace(hero="", dealt=set(), addHoleCards=Mock())
    assert not parser._addStudStreetCards(hand, "THIRD", "Opponent", ["3c"], {})
    assert hand.hero == ""
    assert parser._addStudStreetCards(hand, "THIRD", "Account", ["As", "Ks", "Qh"], {})
    assert hand.hero == "Account"
    assert hand.dealt == {"Account"}
    assert not parser._addStudStreetCards(hand, "FOURTH", "Opponent", ["7h"], {})
    assert hand.hero == "Account"


def test_real_stars_parser_evidence_can_be_scoped(tmp_path):
    config = _temp_config(tmp_path)
    parsed = _parse(get_parser_class("PokerStars"), config, golden.golden_files()[0])
    hands = identities_from_pokerstars(parsed, STARS)
    assert hands
    assert any(hand.private_hero for hand in hands)
    aliases = build_scoped_aliases(hands)
    for hand in hands:
        for _, name in hand.seats:
            assert aliases.alias(STARS, name)
    with pytest.raises(IdentityConflict, match="unsupported"):
        identities_from_pokerstars(parsed, IdentityScope("OtherRoom", "account"))


def _synthetic_horse(tmp_path, private_first):
    from tests.helpers import plo_golden

    def stud(game, number):
        deals = ["Dealt to Opponent [3c]", "Dealt to Account [As Ks Qh]"]
        if private_first:
            deals.reverse()
        return f"""PokerStars Hand #{number}: {game} ($0.50/$1.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 8-max
Seat 1: Account ($50 in chips)
Seat 2: Opponent ($50 in chips)
Account: posts the ante $0.05
Opponent: posts the ante $0.05
*** 3rd STREET ***
{chr(10).join(deals)}
Opponent: brings in for $0.10
Account: raises $0.40 to $0.50
Opponent: folds
Uncalled bet ($0.40) returned to Account
Account collected $0.30 from pot
*** SUMMARY ***
Total pot $0.30 | Rake $0.00
Seat 1: Account collected ($0.30)
Seat 2: Opponent folded on the 3rd Street
"""

    holdem = golden.golden_files()[0].read_text(encoding="utf-8").replace("Boris", "Account")
    omaha = plo_golden.plo_files()[0].read_text(encoding="utf-8").replace("Boris", "Account")
    transcript = tmp_path / "synthetic.txt"
    transcript.write_text(
        "\n".join(
            [
                stud("Razz Limit", 990000001),
                stud("7 Card Stud Limit", 990000002),
                stud("7 Card Stud Hi/Lo Limit", 990000003),
                holdem,
                omaha,
            ]
        ),
        encoding="utf-8",
    )
    return transcript


@pytest.mark.parametrize("private_first", [False, True])
def test_synthetic_horse_rotation_uses_only_private_deals(tmp_path, private_first):
    transcript = _synthetic_horse(tmp_path, private_first)
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), transcript)
    hands = identities_from_pokerstars(parsed, STARS)
    assert len(hands) == 5
    assert [hand.private_hero for hand in hands] == ["Account"] * 5
    aliases = build_scoped_aliases(hands)
    assert aliases.alias(STARS, "Account") == "Hero"
    assert aliases.alias(STARS, "Opponent") != "Hero"


def test_naive_stud_deal_mutation_is_detected(tmp_path, monkeypatch):
    parser_class = get_parser_class("PokerStars")
    original = parser_class._addStudStreetCards

    def naive(self, hand, street, player, newcards, cumulative_cards):
        if street == "THIRD":
            hand.hero = player
            hand.dealt.add(player)
        return original(self, hand, street, player, newcards, cumulative_cards)

    monkeypatch.setattr(parser_class, "_addStudStreetCards", naive)
    parsed = _parse(parser_class, _temp_config(tmp_path), _synthetic_horse(tmp_path, True))
    hands = identities_from_pokerstars(parsed, STARS)
    with pytest.raises(IdentityConflict, match="conflicting hero evidence"):
        build_scoped_aliases(hands)
