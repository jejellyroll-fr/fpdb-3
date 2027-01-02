"""Selection and independent Short Deck reference controls."""

from copy import deepcopy
from datetime import date
from fractions import Fraction
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, resolve_provenance
from fpdb_3_legacy.ranking_profiles import load_registry, select_hand_profile, select_profile, validate_registry
from fpdb_3_legacy.short_deck_reference import exact_equity, rank_hand

STRAIGHT = "shortdeck_straight_over_trips_v1"
TRIPS = "shortdeck_trips_over_straight_v1"


@pytest.fixture
def registry():
    data = load_registry()
    entry = data["rules"][0]
    entry.update(
        id="synthetic",
        network="test",
        aliases=["Test Skin"],
        status="verified",
        valid_from="2020-01-01",
        valid_until="2022-12-31",
        source="synthetic",
        native_evidence=["synthetic certification fixture"],
    )
    return data


def select(registry, **overrides):
    args = dict(
        room="  TEST   SKIN ",
        variant="6_holdem",
        played_on=date(2021, 1, 1),
        game_format="cash",
        operation="ranking",
        engine="test/1",
        supported_rules={STRAIGHT},
        registry=registry,
    )
    args.update(overrides)
    return select_profile(**args)


def test_documentation_does_not_imply_historical_verification():
    result = select_profile(
        room="PokerStars",
        variant="6_holdem",
        played_on=date(2020, 1, 1),
        game_format="cash",
        operation="ranking",
        engine="test/1",
        supported_rules={STRAIGHT},
    )
    assert not result.available and result.reason == "unverified_profile"


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"room": None}, "unknown_room"),
        ({"played_on": None}, "unknown_date"),
        ({"game_format": None}, "unknown_format"),
        ({"game_format": "tournament"}, "no_profile"),
        ({"variant": None}, "unknown_variant"),
        ({"variant": " "}, "unknown_variant"),
        ({"game_format": " "}, "unknown_format"),
        ({"variant": "holdem"}, "no_profile"),
        ({"played_on": date(2019, 12, 31)}, "outside_verified_dates"),
        ({"played_on": date(2023, 1, 1)}, "outside_verified_dates"),
        ({"operation": "other"}, "unsupported_operation"),
        ({"supported_rules": {TRIPS}}, "unsupported_engine"),
        ({"supported_rules": "prefix_" + STRAIGHT}, "unsupported_engine"),
        ({"supported_rules": None}, "unsupported_engine"),
        ({"supported_rules": STRAIGHT.encode()}, "unsupported_engine"),
        ({"supported_rules": {STRAIGHT: False}}, "unsupported_engine"),
        ({"engine": ""}, "unsupported_engine"),
    ],
)
def test_unavailable_reasons(registry, kwargs, reason):
    result = select(registry, **kwargs)
    assert not result.available and result.reason == reason


def test_boundaries_and_conflicts(registry):
    for day in (date(2020, 1, 1), date(2022, 12, 31)):
        assert select(registry, played_on=day).rule_id == STRAIGHT
    duplicate = deepcopy(registry["rules"][0])
    duplicate.update(id="second", rule_id=TRIPS)
    registry["rules"].append(duplicate)
    assert select(registry).reason == "ambiguous_profiles"


def test_dated_conflicting_source_blocks_selection(registry):
    duplicate = deepcopy(registry["rules"][0])
    duplicate.update(id="other-source", status="documented", rule_id=TRIPS)
    registry["rules"].append(duplicate)
    assert select(registry).reason == "conflicting_sources"


@pytest.mark.parametrize(("start", "end", "blocked"), [
    (None, None, True),
    ("2020-01-01", None, True),
    (None, "2021-01-01", True),
    ("2021-01-02", None, False),
    (None, "2020-12-31", False),
])
def test_undated_conflicting_sources_do_not_certify_a_rule(registry, start, end, blocked):
    other = deepcopy(registry["rules"][0])
    other.update(id="other-source", status="documented", rule_id=TRIPS, valid_from=start, valid_until=end)
    registry["rules"].append(other)
    result = select(registry)
    assert result.reason == ("conflicting_sources" if blocked else None)
    assert result.available is not blocked


def test_parser_metadata_is_sufficient_and_payout_is_never_read(registry, monkeypatch):
    class ParsedHand:
        sitename = "Test Skin"
        source_provenance = resolve_provenance(
            text_format="PokerStars", declaration=SourceDeclaration("Test Skin", SourceKind.NATIVE)
        )
        startTime = date(2021, 4, 1)
        gametype = {"type": "ring", "category": "6_holdem"}

        @property
        def payout(self):
            raise AssertionError("Selection must not read the payout")

    monkeypatch.setattr("fpdb_3_legacy.ranking_profiles.load_registry", lambda: registry)
    result = select_hand_profile(ParsedHand(), operation="equity", engine="test/1", supported_rules={STRAIGHT})
    assert result.rule_id == STRAIGHT


@pytest.mark.parametrize("source_room", [None, "Other Skin"])
def test_hand_selection_rejects_unproven_or_mismatched_room(registry, monkeypatch, source_room):
    source = (
        resolve_provenance(text_format="PokerStars", declaration=SourceDeclaration(source_room, SourceKind.NATIVE))
        if source_room else resolve_provenance(text_format="PokerStars", compatible_room="Test Skin")
    )
    hand = SimpleNamespace(sitename="Test Skin", source_provenance=source, startTime=date(2021, 4, 1),
                           gametype={"type": "ring", "category": "6_holdem"})
    monkeypatch.setattr("fpdb_3_legacy.ranking_profiles.load_registry", lambda: registry)
    result = select_hand_profile(hand, operation="ranking", engine="test/1", supported_rules={STRAIGHT})
    assert not result.available and result.reason == "unverified_room"


@pytest.mark.parametrize(("hand", "reason"), [
    (None, "unknown_room"),
    (SimpleNamespace(sitename="Test Skin"), "unknown_date"),
    (SimpleNamespace(sitename="Test Skin", startTime=date(2021, 1, 1), gametype=None), "unknown_variant"),
    (SimpleNamespace(sitename="Test Skin", startTime=date(2021, 1, 1),
                     gametype={"category": "6_holdem"}), "unknown_format"),
    (SimpleNamespace(sitename="Test Skin", startTime=date(2021, 1, 1),
                     gametype={"category": "6_holdem", "type": []}), "unknown_format"),
])
def test_incomplete_parsed_hand_has_explicit_unavailable_reason(hand, reason):
    result = select_hand_profile(hand, operation="ranking", engine="test/1", supported_rules={STRAIGHT})
    assert not result.available and result.reason == reason


def test_verified_requires_effective_date_and_native_evidence(registry):
    registry["rules"][0]["native_evidence"] = []
    with pytest.raises(ValueError):
        validate_registry(registry)


@pytest.mark.parametrize("value", [None, [], {"schema_version": True, "rules": []},
                                   {"schema_version": 1, "rules": [None]}])
def test_malformed_registry_is_rejected(value):
    with pytest.raises(ValueError):
        validate_registry(value)


@pytest.mark.parametrize("prefix", ['"schema_version": 0,', '"extra": NaN,'])
def test_registry_rejects_ambiguous_or_nonstandard_json(tmp_path, prefix):
    import json

    path = tmp_path / "registry.json"
    path.write_text("{" + prefix + json.dumps({"schema_version": 1, "rules": []})[1:], encoding="utf-8")
    with pytest.raises(ValueError):
        load_registry(path)


@pytest.mark.parametrize(("field", "value"), [
    ("id", []), ("network", 12), ("variant", " "), ("rule_id", []),
    ("status", {}), ("source", True), ("aliases", [None]),
    ("native_evidence", [None]), ("valid_from", 20200101),
    ("valid_until", "20221231"), ("source_date", "2022-02-30"),
])
def test_invalid_profile_fields_are_rejected_before_selection(registry, field, value):
    registry["rules"][0][field] = value
    with pytest.raises(ValueError):
        select(registry)


def test_ranking_categories_and_low_straight():
    straight = "As 6d 7c 8h 9s".split()
    trips = "Kh Kd Kc Ah 9d".split()
    flush = "Ah Jh 9h 7h 6h".split()
    full = "As Ad Ac Ks Kd".split()
    assert rank_hand(straight, STRAIGHT) > rank_hand(trips, STRAIGHT)
    assert rank_hand(straight, TRIPS) < rank_hand(trips, TRIPS)
    assert rank_hand(flush, STRAIGHT) > rank_hand(full, STRAIGHT)
    assert rank_hand("As Ks Qs Js Ts".split(), STRAIGHT) > rank_hand(flush, STRAIGHT)


@pytest.mark.parametrize(
    ("hero", "villain", "flop", "expected"),
    [
        ("As Ad", "Kc Ks", "6s 7d 9h", ((339, 24), (339, 16))),
        ("Ah Kh", "Qs Qd", "Jh Th 6c", ((244, 0), (229, 0))),
        ("9c 8c", "Ah Kd", "7c 6d Kh", ((179, 0), (172, 0))),
    ],
)
def test_published_reference_runouts(hero, villain, flop, expected):
    for rule, (wins, ties) in zip((STRAIGHT, TRIPS), expected, strict=True):
        result = exact_equity([hero.split(), villain.split()], flop.split(), rule)
        assert result.runouts == 406
        assert (result.wins[0], result.ties[0]) == (wins, ties)
        assert sum(result.shares) == Fraction(1)
        swapped = exact_equity([villain.split(), hero.split()], flop.split(), rule)
        assert swapped.shares == result.shares[::-1]


def test_invalid_cards_and_unbounded_runouts_are_rejected():
    for cards in ("As 2d 7c 8h 9s", "As As 7c 8h 9s"):
        with pytest.raises(ValueError):
            rank_hand(cards.split(), STRAIGHT)
    with pytest.raises(ValueError):
        rank_hand("As 6d 7c 8h 9s".split(), "unknown")
    with pytest.raises(ValueError):
        exact_equity([["As", "Ad"], ["Kc", "Ks"]], [], STRAIGHT)
    with pytest.raises(ValueError):
        exact_equity([["As", "Ad"], ["As", "Ks"]], ["6s", "7d", "9h"], STRAIGHT)
