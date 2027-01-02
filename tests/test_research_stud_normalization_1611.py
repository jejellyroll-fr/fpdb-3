"""Research reuses the normalized order for synthetic Stud-family hands."""

from decimal import Decimal
from importlib import import_module

import pytest

from fpdb_3_legacy import research_razz_public, research_stud8_public
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def _history(game):
    return f"""PokerStars Hand #1302: {game} Limit ($0.50/$1.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max
Seat 1: Aster ($10 in chips)
Seat 2: Beryl ($10 in chips)
*** 3rd STREET ***
Dealt to Aster [As 4c 5h]
Dealt to Beryl [Kd Qc 7s]
Aster: brings in for $0.20
Beryl: calls $0.20
*** 4th STREET ***
Dealt to Aster [As 4c 5h] [2d]
Dealt to Beryl [Kd Qc 7s] [Jh]
Aster: bets $0.50
Beryl: folds
Uncalled bet ($0.50) returned to Aster
Aster collected $0.40 from pot
*** SUMMARY ***
Total pot $0.40 | Rake $0
Seat 1: Aster collected ($0.40)
Seat 2: Beryl folded on the 4th Street
"""


@pytest.mark.parametrize(("game", "module", "analyze"), [
    ("Razz", research_razz_public, research_razz_public.razz_public_decisions),
    ("7 Card Stud Hi/Lo", research_stud8_public, research_stud8_public.stud8_public_decisions),
])
def test_stud_family_shares_normalized_rows_and_situations(legacy_config, monkeypatch, game, module, analyze):
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(_history(game))
    rules = {i: FixedLimitRules(Decimal(size), 4, stud_bring_in=Decimal("0.20") if i == 0 else None,
                                rule_provenance="synthetic")
             for i, size in enumerate(("0.50", "0.50", "1", "1", "1"))}
    situations = import_module("fpdb_3_legacy.player_situations")
    original_order = situations._ordered_rows
    calls = []

    def ordered(actions):
        calls.append(1)
        return original_order(actions)

    monkeypatch.setattr(situations, "_ordered_rows", ordered)
    monkeypatch.setattr(import_module("fpdb_3_legacy.DerivedStats"), "_ordered_rows", ordered)
    result = analyze(hand, rules_by_street=rules)
    assert result
    assert len(calls) == 1
    original_contexts = module.decision_contexts

    def legacy_contexts(*args, **kwargs):
        return original_contexts(*args)

    monkeypatch.setattr(module, "decision_contexts", legacy_contexts)
    assert analyze(hand, rules_by_street=rules) == result
    assert len(calls) == 3
