"""Synthetic sixth/seventh-street Stud8 public evidence controls (#1506)."""

from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_stud8_public import stud8_public_decisions, summarize_stud8_public

SOURCE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt"
)


def _extended(catch):
    assert sha256(SOURCE.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == (
        "f602038ce885a5b1c9b7a0abe9d2eb546c3791f416b222d205c9e342a67c3e06"
    )
    source = SOURCE.read_text(encoding="utf-8").replace("[9d]", "[5d]")
    return source.split("Hero: bets $800", 1)[0] + f"""Hero: bets $800
Player0: calls $800
*** 6th STREET ***
Dealt to Hero [7s 7c Ah Jh Jd] [2h]
Dealt to Player0 [Ts 4s 5d] [{catch}]
Hero: bets $800
Player0: calls $800
*** RIVER ***
Dealt to Hero [7s 7c Ah Jh Jd 2h] [3h]
Hero: bets $800
Player0: folds
Uncalled bet ($800) returned to Hero
Hero collected $6518 from pot
Hero: doesn't show hand
*** SUMMARY ***
Total pot $6520 | Rake $2
Seat 1: Hero collected ($6518)
Seat 3: Player0 folded on the 7th Street
"""


@pytest.mark.parametrize(("catch", "classification", "metric"), [
    ("9c", "HIGH_BRICK", "stud8_fold_low_brick"),
    ("4c", "PAIRED_LOW", "stud8_fold_low_pair"),
    ("6c", "NEW_LOW", "stud8_low_continue"),
])
def test_late_street_public_catches(legacy_config, tmp_path, catch, classification, metric):
    rules = {
        street: FixedLimitRules(Decimal(size), 4, stud_bring_in=Decimal("120") if street == 0 else None,
                                rule_provenance="synthetic")
        for street, size in enumerate(("400", "400", "800", "800", "800"))
    }
    snapshots = []
    for private in ("7s 7c", "8s 8c"):
        path = tmp_path / "synthetic.txt"
        path.write_text(_extended(catch).replace("7s 7c", private), encoding="utf-8")
        (hand,) = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
        snapshots.append(stud8_public_decisions(hand, rules_by_street=rules))
    assert snapshots[0] == snapshots[1]
    rows = snapshots[0]
    (sixth,) = [row for row in rows if row.street == 3 and row.player == "Player0" and row.metric == metric]
    assert (sixth.catch, sixth.previous_low_count, sixth.low_still_possible, sixth.eligible) == (
        classification, 2, True, True,
    )
    (seventh,) = [row for row in rows if row.street == 4 and row.player == "Player0"]
    assert (seventh.metric, seventh.catch, seventh.occurred, seventh.eligible) == (
        "stud8_low_continue", "NO_PUBLIC_CATCH", False, True,
    )
    assert seventh.previous_low_count == (3 if classification == "NEW_LOW" else 2)
    rates = summarize_stud8_public(rows)
    assert rates[(4, "stud8_low_continue")].denominator == 1
    assert (4, "stud8_fold_low_brick") not in rates
    # Missing a required public card must not be filled from the final hand.
    del hand.holecards["SIXTH"]["Player0"]
    incomplete = stud8_public_decisions(hand, rules_by_street=rules)
    later = [row for row in incomplete if row.street >= 3 and row.player == "Player0"]
    assert later and all(row.eligible is None and row.catch == "UNKNOWN" for row in later)
    assert not any(row.metric in {"stud8_fold_low_brick", "stud8_fold_low_pair"} for row in later)
