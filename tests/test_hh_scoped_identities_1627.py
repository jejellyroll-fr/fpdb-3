"""Identity stage of the existing batch pipeline (#1627)."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hh_batch import engine, identity
from fpdb_3_legacy.hh_batch.contracts import ConvertedHand, SourceFacts, blocks
from tests.helpers.hh_synthetic import HERO_NAME, HORSE_TRANSCRIPT, PLAYERS


def evidence():
    seats = tuple(enumerate(PLAYERS, 1))
    facts = SourceFacts(seats=(seats, seats), names=PLAYERS + ("Late Player",), hands=2)
    hands = [
        ConvertedHand("1", HERO_NAME, seats, (HERO_NAME,), site="PokerStars"),
        ConvertedHand("2", None, tuple(reversed(seats)), (), site="PokerStars"),
    ]
    return facts, hands


def test_roles_are_stable_across_rotations_and_event_only_names():
    facts, hands = evidence()
    plan = identity.resolve_identities([facts], [hands])
    assert not blocks(plan.findings)
    assert plan.hero == HERO_NAME
    assert plan.aliases[HERO_NAME] == "Hero"
    assert len(set(plan.aliases.values())) == len(plan.aliases) == 6
    assert plan.aliases == identity.resolve_identities([facts], [list(reversed(hands))]).aliases


@pytest.mark.parametrize("override", ["Alice", "Late Player", "Unknown"])
def test_conflicting_or_unseated_override_blocks(override):
    facts, hands = evidence()
    plan = identity.resolve_identities([facts], [hands], hero_override=override)
    assert blocks(plan.findings)
    assert not plan.aliases
    assert override not in repr(plan.findings)


def test_no_private_deal_does_not_invent_hero():
    facts, hands = evidence()
    hands[0] = ConvertedHand("1", None, hands[0].seats, (), site="PokerStars")
    plan = identity.resolve_identities([facts], [hands])
    assert not plan.findings and plan.hero is None
    assert "Hero" not in plan.aliases.values()
    explicit = identity.resolve_identities([facts], [hands], hero_override=HERO_NAME)
    assert explicit.aliases[HERO_NAME] == "Hero"


def test_public_upcards_or_conflicting_accounts_block():
    facts, hands = evidence()
    hands[0] = ConvertedHand("1", HERO_NAME, hands[0].seats, ("Alice", HERO_NAME), site="PokerStars")
    assert blocks(identity.resolve_identities([facts], [hands]).findings)
    hands[0] = ConvertedHand("1", HERO_NAME, hands[0].seats, (HERO_NAME,), site="PokerStars")
    hands[1] = ConvertedHand("2", "Alice", hands[1].seats, ("Alice",), site="PokerStars")
    assert "identity.multiple_heroes" in {f.code for f in identity.resolve_identities([facts], [hands]).findings}


def test_duplicate_seats_and_mismatched_converter_are_rejected():
    facts = SourceFacts(seats=(((1, "Alice"), (2, "Alice")),), names=("Alice",), hands=1)
    plan = identity.resolve_identities([facts], [[ConvertedHand(seats=((1, "Alice"),), site="PokerStars")]])
    assert "identity.duplicate_identity" in {f.code for f in plan.findings}
    facts, hands = evidence()
    hands[0] = ConvertedHand(seats=((1, "Wrong"),), site="PokerStars")
    assert "identity.seat_mismatch" in {f.code for f in identity.resolve_identities([facts], [hands]).findings}


def test_mapping_reuse_and_collisions():
    facts, hands = evidence()
    plan = identity.resolve_identities([facts], [hands], existing_site="PokerStars", existing_aliases={"Alice": "previous", HERO_NAME: "Hero"})
    assert not plan.findings and plan.aliases["Alice"] == "previous"
    for mapping in ({"Alice": "same", "Bob": "SAME"}, {"Alice": "Bob"}, {"Alice": "Hero"}):
        assert blocks(identity.resolve_identities([facts], [hands], existing_site="PokerStars", existing_aliases=mapping).findings)


def test_real_horse_converter_private_deals_only(tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    run = SimpleNamespace(checkpoint=lambda: None)
    with engine._silenced_logs():
        hands = engine._convert(run, engine._config(tmp_path / "config"), "PokerStars", source)
    converted = [engine._converted(hand) for hand in hands]
    seats = tuple(enumerate(PLAYERS, 1))
    facts = SourceFacts(seats=tuple(seats for _ in hands), names=PLAYERS, hands=len(hands))
    plan = identity.resolve_identities([facts], [converted])
    assert not plan.findings
    assert plan.hero == HERO_NAME and plan.aliases[HERO_NAME] == "Hero"
    assert len(set(plan.aliases.values())) == len(PLAYERS)
