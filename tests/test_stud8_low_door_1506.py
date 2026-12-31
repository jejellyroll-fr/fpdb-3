"""Stud8 door splits use public third-street cards and independent rights."""

import pytest

from fpdb_3_legacy.research_stud8_public import (
    _catch,
    _low_choices,
    _low_count,
    _possible,
    stud8_research_decisions,
)
from fpdb_3_legacy.research_stud_first_in import (
    StudRate,
    stud_first_in_for_hand,
    summarize_stud8_bring_in_splits,
    summarize_stud8_doors,
    summarize_stud_first_in,
)
from tests.test_research_stud_first_in_1501 import POST, RULES, hand


def source(door, *, variant="studhilo", response="folds"):
    from decimal import Decimal as D

    item = hand([POST, ("A", "completes", D("1"), D("1")), ("P", response, D(".75"))], variant=variant)
    item.holecards["THIRD"]["A"] = ([door] if door else [], ["As", "2c"])
    return item


def test_ace_eight_nine_unknown_and_other_variants():
    hands = [source(card) for card in ("Ah", "8d", "9c", None)]
    hands.append(source("Ah", variant="studhi"))
    rates = summarize_stud_first_in(hands, rules_for_hand=lambda _: RULES)
    stud8 = rates["studhilo"]
    assert stud8["stud8_low_complete"] == StudRate(2, 2, 1)
    assert stud8["stud8_high_complete"] == StudRate(1, 1, 1)
    assert stud8["stud8_ace_complete"] == StudRate(1, 1, 1)
    assert stud8["stud8_bi_vs_low"] == StudRate(0, 2, 1)
    assert "stud8_low_complete" not in rates["studhi"]
    assert stud8["stud8_low_complete"].value is None


def test_bring_in_response_splits_use_both_visible_doors():
    ledgers = [
        stud_first_in_for_hand(source("Ah", response="calls"), rules_by_street=RULES),
        stud_first_in_for_hand(source("8d"), rules_by_street=RULES),
        stud_first_in_for_hand(source("9c"), rules_by_street=RULES),
        stud_first_in_for_hand(source(None), rules_by_street=RULES),
    ]
    splits = summarize_stud8_bring_in_splits(ledgers)
    assert set(splits) == {(8, 1), (8, 8), (8, None)}
    assert splits[(8, 1)]["call"] == StudRate(1, 1, 0)
    assert splits[(8, 8)]["fold"] == StudRate(1, 1, 0)
    assert splits[(8, None)]["fold"] == StudRate(0, 0, 1)


def test_raise_share_excludes_capped_defence():
    from dataclasses import replace

    ledger = stud_first_in_for_hand(source("Ah", response="raises"), rules_by_street=RULES)
    capped = replace(ledger, defence=tuple(replace(row, can_defend=True, can_reraise=False) for row in ledger.defence))
    splits = summarize_stud8_bring_in_splits([capped])
    assert splits[(8, 1)]["raise"] == StudRate(0, 0, 0)
    assert splits[(8, 1)]["call"] == StudRate(0, 1, 0)


@pytest.mark.parametrize("door", ["Ah", "8d", "9c", None])
def test_private_and_future_cards_do_not_change_public_classification(door):
    item = source(door)
    original = stud_first_in_for_hand(item, rules_by_street=RULES)
    item.holecards["THIRD"]["A"] = ([door] if door else [], ["Ks", "Kh"])
    item.holecards["FOURTH"] = {"A": (["Ac"], [])}
    changed = stud_first_in_for_hand(item, rules_by_street=RULES)
    assert summarize_stud8_doors([original]) == summarize_stud8_doors([changed])


def test_missing_policy_does_not_establish_legal_opportunities():
    ledger = stud_first_in_for_hand(source("Ah"))
    rates = summarize_stud8_doors([ledger])
    assert rates["stud8_low_complete"] == StudRate(0, 0, 1)
    assert rates["stud8_high_complete"] == StudRate(0, 0, 0)
    assert rates["stud8_bi_vs_low"] == StudRate(0, 0, 1)


@pytest.mark.parametrize("action", ["folds", "calls", "raises"])
def test_observed_bring_in_response_shares(action, monkeypatch):
    monkeypatch.setattr("fpdb_3_legacy.research_stud8_public.stud8_public_decisions", lambda *a, **k: ())
    item = source("8d", response=action)
    item.holecards["THIRD"]["P"] = (["Tc"], [])
    rows = stud8_research_decisions(item, rules_by_street=RULES)
    shares = {r.metric: r for r in rows if r.metric.startswith("stud8_bi_")}
    assert set(shares) == {"stud8_bi_vs_low", "stud8_bi_fold_vs_low", "stud8_bi_call_vs_low", "stud8_bi_raise_vs_low"}
    for label, verb in (("fold", "folds"), ("call", "calls"), ("raise", "raises")):
        row = shares[f"stud8_bi_{label}_vs_low"]
        assert row.eligible is True and row.occurred is (action == verb)
        assert (row.door_rank, row.opener_rank) == (10, 8)


def test_low_choice_brick_pair_and_new_low_rights():
    from types import SimpleNamespace

    ctx = SimpleNamespace(can_call=True, can_fold=False, rule_provenance="test")
    assert _low_choices(ctx, "calls", 1, True, "NEW_LOW") == [("stud8_low_continue", True, True, None)]
    for catch, metric in (("HIGH_BRICK", "stud8_fold_low_brick"), ("PAIRED_LOW", "stud8_fold_low_pair")):
        assert _low_choices(ctx, "folds", 1, True, catch) == [
            ("stud8_low_continue", True, False, None), (metric, False, True, None),
        ]
    assert not _low_choices(ctx, "calls", 1, False, "HIGH_BRICK")
    assert _low_choices(ctx, "calls", None, None, "UNKNOWN")[0][1] is None
    ctx.rule_provenance = None
    assert _low_choices(ctx, "calls", 1, True, "NEW_LOW")[0][1] is None


@pytest.mark.parametrize(
    ("ranks", "street", "catch", "possible"),
    [
        ((1, 8), 1, "NEW_LOW", True),
        ((6, 6), 1, "PAIRED_LOW", True),
        ((6, 9), 1, "HIGH_BRICK", True),
        ((9, 10, 11, 12), 3, "HIGH_BRICK", False),
        ((1, 2, 3, 4), 4, "NO_PUBLIC_CATCH", True),
        (None, 1, "UNKNOWN", None),
    ],
)
def test_public_low_potential_is_distinct_rank_based(ranks, street, catch, possible):
    assert _catch(ranks, street) == catch
    assert _possible(ranks) is possible
    assert _low_count(ranks) == (None if ranks is None else len({r for r in ranks if r <= 8}))


def test_native_parser_synthetic_brick_response(legacy_config, tmp_path):
    from decimal import Decimal as D
    from pathlib import Path

    from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
    from fpdb_3_legacy.research_stud8_public import stud8_public_decisions, summarize_stud8_public

    fixture = Path(__file__).resolve().parents[1] / (
        "regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt"
    )
    text = fixture.read_text(encoding="utf-8").replace("[Ts] [4s]", "[6s] [Ks]").replace("[Ts]", "[6s]")
    path = tmp_path / "synthetic.txt"
    path.write_text(text, encoding="utf-8")
    hands = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert len(hands) == 1
    rules = {
        0: FixedLimitRules(D("400"), 4, stud_bring_in=D("120"), rule_provenance="synthetic"),
        1: FixedLimitRules(D("400"), 4, rule_provenance="synthetic"),
        2: FixedLimitRules(D("800"), 4, rule_provenance="synthetic"),
    }
    rows = stud8_public_decisions(hands[0], rules_by_street=rules)
    brick = [r for r in rows if r.metric == "stud8_fold_low_brick" and r.street == 1]
    assert len(brick) == 1
    assert (brick[0].player, brick[0].catch, brick[0].previous_low_count) == ("Player0", "HIGH_BRICK", 1)
    assert brick[0].eligible is True and not brick[0].occurred
    assert summarize_stud8_public(rows)[(1, "stud8_fold_low_brick")].denominator == 1
    # Later cards and private holdings cannot change fourth-street facts.
    hands[0].holecards["FIFTH"]["Hero"] = (["2h"], ["Ac", "Ad"])
    changed = stud8_public_decisions(hands[0], rules_by_street=rules)
    assert [r for r in changed if r.street == 1] == [r for r in rows if r.street == 1]


@pytest.mark.parametrize("catch,classification,metric", [
    ("9d", "HIGH_BRICK", "stud8_fold_low_brick"),
    ("4d", "PAIRED_LOW", "stud8_fold_low_pair"),
    ("5d", "NEW_LOW", "stud8_low_continue"),
])
def test_fifth_street_public_catches_ignore_private_cards(legacy_config, tmp_path, catch, classification, metric):
    from decimal import Decimal as D
    from pathlib import Path

    from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
    from fpdb_3_legacy.research_stud8_public import stud8_public_decisions

    fixture = Path(__file__).resolve().parents[1] / (
        "regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt"
    )
    source = fixture.read_text(encoding="utf-8").replace("[Ts]", "[6s]").replace(
        "[Ts 4s] [9d]", f"[6s 4s] [{catch}]"
    )
    rules = {
        street: FixedLimitRules(D(size), 4, stud_bring_in=D("120"), rule_provenance="synthetic")
        for street, size in enumerate(("400", "400", "800"))
    }
    snapshots = []
    for private in ("7s 7c", "8s 8c"):
        path = tmp_path / "synthetic.txt"
        path.write_text(source.replace("7s 7c", private), encoding="utf-8")
        (hand,) = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
        snapshots.append(stud8_public_decisions(hand, rules_by_street=rules))
    assert snapshots[0] == snapshots[1]
    (row,) = [r for r in snapshots[0] if r.street == 2 and r.player == "Player0" and r.metric == metric]
    assert (row.catch, row.previous_low_count, row.eligible, row.low_still_possible) == (
        classification, 2, True, True
    )
