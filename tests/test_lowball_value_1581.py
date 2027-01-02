"""Independent rule vectors and evaluator comparisons for known lowball cards."""

import random
from pathlib import Path

import pytest

from fpdb_3_legacy.lowball_value import evaluate_lowball, evaluate_lowball_evidence


def test_rules_distinguish_aces_straights_flushes_and_qualifiers():
    wheel = "As 2d 3c 4h 5s".split()
    pair = "Kc Kd 3h 4s 6s".split()
    suited_wheel = "As 2s 3s 4s 5s".split()
    straight = "2s 3d 4c 5h 6s".split()
    assert evaluate_lowball(wheel, "27").key < evaluate_lowball(pair, "27").key
    assert evaluate_lowball(wheel, "27").category == "NoPair"
    assert evaluate_lowball(suited_wheel, "27").category == "Flush"
    assert evaluate_lowball(straight, "27").category == "Straight"
    assert evaluate_lowball(suited_wheel, "a5").key == evaluate_lowball(wheel, "a5").key
    assert evaluate_lowball("9s 2d 3c 4h 5s".split(), "a5").value == 0x84321
    assert evaluate_lowball("As Ad 3c 4h 5s".split(), "a5").key < evaluate_lowball(
        "2s 2d 3c 4h 5s".split(), "a5"
    ).key


def test_seven_cards_select_the_best_five_and_reject_missing_evidence():
    cards = "As 2d 3c 4h 5s 7c Kd".split()
    result = evaluate_lowball(cards, "27")
    assert set(result.cards) == set(cards[1:6])
    assert result.key == (0, 7, 5, 4, 3, 2)
    assert evaluate_lowball(cards + ["Jh"], "27") is None
    assert evaluate_lowball(cards[:4], "a5") is None
    assert evaluate_lowball([*cards[:4], "0x"], "a5") is None
    assert evaluate_lowball([*cards[:4], cards[0]], "a5") is None
    assert evaluate_lowball(cards, "stud8") is None


def test_evidence_keeps_rule_cutoff_component_and_provenance():
    cards = "As 2d 3c 4h 5s 7c Kd".split()
    evidence = evaluate_lowball_evidence(
        cards, "27", variant="27_razz", cutoff=4, component_id="low", source="known_cards"
    )
    assert (evidence.variant, evidence.rule, evidence.cutoff, evidence.component_id) == ("27_razz", "27", 4, "low")
    assert (evidence.source, evidence.engine, evidence.revision) == ("known_cards", "fpdb", "fpdb-lowball-1")
    assert (evidence.status, evidence.reason, evidence.qualifier) == ("known", None, "not_required")
    assert evidence.result == evaluate_lowball(cards, "27")


@pytest.mark.parametrize(
    ("cards", "rule", "status", "reason", "qualifier"),
    [
        (None, "a5", "missing", "incomplete_cards", "not_required"),
        ("As 2d 3c 4h 0x".split(), "a5", "missing", "incomplete_cards", "not_required"),
        ("As As 3c 4h 5s".split(), "a5", "invalid", "invalid_cards", "not_required"),
        ("As 2d 3c 4h 5s".split(), "stud8", "unsupported", "unsupported_rule", "unknown"),
    ],
)
def test_evidence_does_not_turn_missing_or_unsupported_into_a_loss(cards, rule, status, reason, qualifier):
    evidence = evaluate_lowball_evidence(
        cards, rule, variant="a5_3draw", cutoff=1, component_id="low", source="known_cards"
    )
    assert (evidence.status, evidence.reason, evidence.qualifier) == (status, reason, qualifier)
    assert evidence.result is None


@pytest.mark.parametrize(("variant", "rule"), [("studhilo", "a5"), ("27_razz", "a5"), ("razz", "27"), ("unknown", "27")])
def test_unrestricted_evidence_cannot_certify_another_variant(variant, rule):
    evidence = evaluate_lowball_evidence(
        "As 2d 3c 4h 5s".split(), rule, variant=variant, cutoff=1, component_id="low", source="known_cards"
    )
    assert (evidence.status, evidence.reason, evidence.qualifier, evidence.result) == (
        "unsupported", "incompatible_variant", "unknown", None
    )


@pytest.mark.parametrize(("rule", "game"), [("27", "27_triple_draw"), ("a5", "lowball")])
def test_seeded_five_card_winners_match_pinned_binding(rule, game):
    from fpdb_3_legacy.derived_stats_allin import pokereval

    if pokereval is None:
        pytest.skip("requires pypoker-eval")
    rng = random.Random(920)
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs"]
    for _ in range(250):
        cards = rng.sample(deck, 10)
        pockets = [cards[:5], cards[5:]]
        keys = [evaluate_lowball(pocket, rule).key for pocket in pockets]
        expected = [index for index, key in enumerate(keys) if key == min(keys)]
        assert pokereval.winners(game=game, pockets=pockets, board=[])["low"] == expected


@pytest.mark.parametrize("rule", ["a5", "27"])
@pytest.mark.parametrize("size", [5, 6, 7])
def test_best_five_values_match_explicit_native_ranking(rule, size):
    from fpdb_3_legacy.derived_stats_allin import pokereval

    if pokereval is None or not hasattr(pokereval, "ranking_capabilities"):
        pytest.skip("explicit ranking API unavailable")
    capability = "low_27" if rule == "27" else "a5"
    if capability not in pokereval.ranking_capabilities()["rules"]:
        pytest.skip("explicit lowball ranking unavailable")
    rng = random.Random(1581)
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs"]
    values = []
    for _ in range(250):
        cards = rng.sample(deck, size)
        native = pokereval.rank(rule, cards)
        result = evaluate_lowball(cards, rule)
        assert native["status"] == "evaluated"
        # Native and local values use different encodings for paired hands.
        assert pokereval.rank(rule, result.cards)["value"] == native["value"]
        values.append((result.key, native["value"]))
    assert sorted(range(len(values)), key=lambda i: (values[i][0], i)) == sorted(
        range(len(values)), key=lambda i: (values[i][1], i)
    )


def test_native_a5_values_survive_import_and_cache_rebuild(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    source = (Path(__file__).resolve().parents[1] / "regression-test-files/cash/KingsClub/Draw/"
              "A5-3-Draw-Limit-USD-44-88-202010.txt")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(
                str(source), "KingsClub", source_declaration=SourceDeclaration("KingsClub", SourceKind.NATIVE)
            )
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        query = ("SELECT hs.streetId, hs.hiLo, hs.rankId, hs.value, hs.cards FROM HandsStove hs "
                 "JOIN Players p ON p.id=hs.playerId WHERE p.name='Hero' ORDER BY hs.streetId")
        # J-A-5-4-2, then A-A-5-4-2, then 6-5-4-2-A. The last holding is absent.
        expected = [(0, "l", 2, 0xA4310, "J542A"), (1, "l", 3, 0x100431, "AA542"),
                    (2, "l", 2, 0x54310, "6542A"), (3, "n", 1, 0, None)]
        assert db.connection.execute(query).fetchall() == expected
        db.rebuild_cache(None, None, "HudCache")
        assert db.connection.execute(query).fetchall() == expected
    finally:
        db.close_connection()
