"""Identity mappings must stay within the detected room scope (#1627)."""

import json
import re
from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hh_batch import engine, identity, staging
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, ConvertedHand, Profile, SourceFacts
from tests.helpers.hh_synthetic import HOLDEM_HAND, STUD_HI_HAND

SEATS = ((1, "Alice"), (2, "Bob"))
FACTS = SourceFacts(seats=(SEATS,), names=("Alice", "Bob"), hands=1)


def hand(site, hero="Bob"):
    return ConvertedHand(seats=SEATS, hero=hero, dealt=(hero,) if hero else (), site=site)


@pytest.mark.parametrize("sites", [("PokerStars", "PokerStars on Betfair"), ("PokerStars", None), (None, None)])
def test_mixed_or_unknown_site_blocks_even_with_the_same_hero(sites):
    plan = identity.resolve_identities([FACTS, FACTS], [[hand(site)] for site in sites])
    assert not plan.aliases
    assert {f.code for f in plan.findings} & {"identity.conflicting_site", "identity.mapping_site_unknown"}
    assert "Alice" not in repr(plan.findings)


def test_mapping_requires_the_same_known_site(tmp_path):
    first = identity.resolve_identities([FACTS], [[hand("PokerStars")]])
    assert first.site == "PokerStars" and first.hero == "Bob"
    data = staging._merged_mapping({}, {"names": first.aliases, "identity_site": {"site": first.site}}, Profile.CONTRIBUTOR)
    path = tmp_path / "private-map.json"
    path.write_bytes(data)
    saved = staging.load_mapping(path, Profile.CONTRIBUTOR)
    assert json.loads(data)["identity_site"] == {"site": "PokerStars"}
    for site, stored_site, expected in (
        ("PokerStars", "PokerStars", None),
        ("PokerStars on Betfair", "PokerStars", "identity.conflicting_site"),
        ("PokerStars", None, "identity.mapping_site_unknown"),
        (None, "PokerStars", "identity.mapping_site_unknown"),
    ):
        plan = identity.resolve_identities([FACTS], [[hand(site)]], existing_aliases=saved["names"], existing_site=stored_site)
        if expected:
            assert expected in {f.code for f in plan.findings}
            assert not plan.aliases
        else:
            assert not plan.findings and plan.aliases == first.aliases


def test_converter_preserves_site_and_private_hero(tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(STUD_HI_HAND + "\n\n" + HOLDEM_HAND, encoding="utf-8")
    with engine._silenced_logs():
        parsed = engine._convert(SimpleNamespace(checkpoint=lambda: None), engine._config(tmp_path / "config"), "PokerStars", source)
    hands = [engine._converted(item) for item in parsed]
    assert len(hands) == 2
    assert {item.site for item in hands} == {"PokerStars.COM"}
    assert all(item.hero == "Charlie" and item.dealt == ("Charlie",) for item in hands)


def test_concurrent_unscoped_mapping_cannot_be_assigned_a_site():
    with pytest.raises(BatchError, match="save.mapping_conflict"):
        staging._merged_mapping({"names": {"Alice": "Player0001"}},
                                {"identity_site": {"site": "PokerStars.COM"}}, Profile.CONTRIBUTOR)


def test_rotated_seats_and_last_private_deal_keep_distinct_aliases(tmp_path):
    private = "Dealt to Charlie [5c 9s Kh]\n"
    stud = STUD_HI_HAND.replace(private, "").replace("Dealt to Emma [8d]\n", "Dealt to Emma [8d]\n" + private)
    holdem = re.sub(r"(?m)^Seat ([14]):", lambda match: "Seat " + {"1": "4", "4": "1"}[match[1]] + ":", HOLDEM_HAND)
    source = tmp_path / "synthetic.txt"
    source.write_text(stud + "\n\n" + holdem, encoding="utf-8")
    preview = engine.build_preview([source], BatchOptions(), tmp_path / "stage")
    assert preview.report.ready, (preview.report.findings, preview.report.files)
    aliases = preview.mapping["names"]
    assert aliases["Charlie"] == "Hero"
    assert len(set(aliases.values())) == 5
    output = (tmp_path / "stage" / "out" / preview.report.files[0].output_name).read_text(encoding="utf-8")
    assert "Dealt to Hero [5c 9s Kh]" in output
    assert "Dealt to Hero [As Kd]" in output
    for name in ("Alice", "Bob", "David", "Emma"):
        assert aliases[name] + ":" in output
        assert name not in output


def test_naive_exposed_card_mutation_is_detected(tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(STUD_HI_HAND, encoding="utf-8")
    with engine._silenced_logs():
        parsed = engine._convert(SimpleNamespace(checkpoint=lambda: None), engine._config(tmp_path / "config"), "PokerStars", source)
    converted = engine._converted(parsed[0])
    facts = SourceFacts(seats=(converted.seats,), names=tuple(name for _, name in converted.seats), hands=1)
    assert not identity.resolve_identities([facts], [[converted]]).findings
    # Simulate the old rule that treats every 'Dealt to' line as private.
    naive = tuple(re.findall(r"(?m)^Dealt to (.+?) \[", STUD_HI_HAND))
    plan = identity.resolve_identities([facts], [[replace(converted, dealt=naive)]])
    assert "identity.ambiguous_hero" in {finding.code for finding in plan.findings}
    assert not plan.aliases
