"""Independent Fold binding probes for fpdb-3 PR #1704.

Run in a disposable checkout of ba2ee73892a078b5e7aa4563887643d9352e2e0b
or a candidate correction, from the fpdb-3 root with project test dependencies.
    python -m pytest -q /path/to/test_wave21_1704_counter_audit.py

Uses synthetic fixtures from the repository. No database or PT4 access.
The 14 controls cover the supported projection and rejection of incorrect keys.
The other 10 cases test proposed strict input guarantees on deliberately
inconsistent evidence. They are expected to fail on the original PR head.
They do not measure error rates on historical data.
"""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from fpdb_3_legacy.statistical_decisions import (
    fold_to_3bet_after_open_for_hand as project,
)
from tests.test_issue_1450_five_bet_level import opener_five_bet, side_pot_history
from tests.test_wave3_preflop_decisions import parse, source


def sample(txt):
    """Build the five fields from parser rows independently of decision_contexts."""
    hand, _ = parse(txt)
    stats = DerivedStats()
    stats.getStats(hand)
    players = stats.handsplayers
    rows = list(stats.handsactions.values())
    timeline = hand_decision_timeline(hand).decisions
    assert timeline is not None
    rights = {
        (int(hand.handid), row["player"], 0, row["streetActionNo"] - 1, row["actionNo"]): timeline[
            "PREFLOP", row["streetActionNo"] - 1
        ]
        for row in rows
        if row["street"] == 0
    }
    return hand, players, rows, rights


def safe_result(hand, players, rows, rights):
    """Corrupted input may be rejected, excluded, or left unknown, never counted."""
    try:
        result = project(hand, players, rows, rights)
    except ValueError:
        return
    observed = [(key, projection.event, projection.opportunity, projection.can_raise) for key, projection in result]
    assert all(event is None and opportunity is None for _, event, opportunity, _ in observed), observed


def example7():
    """Both seats face 0.20. Only the opener can raise against a live opponent."""
    return sample(
        source("99000000007")
        .replace("Big ($0.40 in chips)", "Big ($0.50 in chips)")
        .replace("raises $0.10 to $0.40", "raises $0.20 to $0.50")
        .replace("Uncalled bet ($0.10)", "Uncalled bet ($0.20)")
    )


def test_swapped_actor():
    hand, players, rows, rights = example7()
    first_key, second_key = list(rights)[-2:]
    assert (
        rights[first_key].to_call == rights[second_key].to_call
        and rights[first_key].can_raise
        and not rights[second_key].can_raise
    )
    rights[first_key], rights[second_key] = rights[second_key], rights[first_key]
    safe_result(hand, players, rows, rights)


def test_same_actor_earlier_decision():
    hand, players, rows, rights = sample(source("99000000005"))
    first_key, second_key = [k for k in rights if k[1] == "Btn"]
    rights[second_key] = rights[first_key]
    safe_result(hand, players, rows, rights)


@pytest.mark.parametrize("bad", [True, "unknown", None, "absent"])
def test_untrusted_global_action(bad):
    hand, players, rows, rights = sample(source("99000000005"))
    if bad == "absent":
        del rows[-1]["actionNo"]
    else:
        rows[-1]["actionNo"] = bad
    safe_result(hand, players, rows, rights)


def test_wrong_street_action_no():
    hand, players, rows, rights = sample(source("99000000005"))
    rows[-1]["streetActionNo"] = 1
    safe_result(hand, players, rows, rights)


def test_bleed_from_five_bet():
    hand, players, rows, rights = sample(opener_five_bet())
    result = project(hand, players, rows, rights)
    assert isinstance(result, tuple)
    assert len(result) == 0
    assert rows[-1]["raiserCount"] == 4
    # Sole corruption. The four actual raises and all five-part keys stay intact.
    rows[-1]["raiserCount"] = 2
    safe_result(hand, players, rows, rights)


@pytest.mark.parametrize("field,value", [("can_fold", "false"), ("rule_provenance", "  ")])
def test_bad_rights(field, value):
    hand, players, rows, rights = sample(source("99000000005"))
    k = list(rights)[-1]
    decision_value = SimpleNamespace(can_fold=True, can_call=True, can_raise=False, rule_provenance="fixture")
    setattr(decision_value, field, value)
    rights[k] = decision_value
    safe_result(hand, players, rows, rights)


@pytest.mark.parametrize(
    "scenario",
    [
        "heads-up",
        "deep",
        "short",
        "full",
        "4bet",
        "5bet",
        "missing",
        "wrong-key",
        "duplicate",
        "no-raise-call",
        "re-raise",
        "4bet-wrong",
        "unrelated",
        "afterwards",
    ],
)
def test_baseline(scenario):  # noqa: C901, PLR0912
    hand, players, rows, rights = sample(source("99000000005"))
    expect = (True, True, False)
    if scenario == "deep":
        hand, players, rows, rights = sample(
            source("99000000005")
            .replace("Big ($1 in chips)", "Big ($10 in chips)")
            .replace("to $1 and is all-in", "to $1")
        )
        expect = (True, True, True)
    if scenario in ("short", "full", "afterwards"):
        hand, players, rows, rights = example7() if scenario == "full" else sample(source("99000000007"))
        if scenario == "full":
            expect = (True, True, True)
        if scenario == "afterwards":
            k = list(rights)[-1]
            del rights[k]
            rows.pop()
    if scenario in ("4bet", "5bet"):
        hand, players, rows, rights = sample(side_pot_history() if scenario == "4bet" else opener_five_bet())
        result = project(hand, players, rows, rights)
        assert isinstance(result, tuple)
        assert len(result) == 0
        return
    if scenario == "missing":
        rights = {}
        expect = (None, None, None)
    if scenario in ("wrong-key", "duplicate"):
        k = list(rights)[-1]
        if scenario == "wrong-key":
            rights[(*k[:3], 3, k[-1])] = rights.pop(k)
        else:
            rows.append(dict(rows[-1], player="Co"))
        with pytest.raises(ValueError):
            project(hand, players, rows, rights)
        return
    # For these response probes only the normalized response is varied.
    if scenario == "no-raise-call":
        rows[-1]["actionType"] = "calls"
        expect = (False, True, False)
    if scenario in ("re-raise", "4bet-wrong"):
        if scenario == "re-raise":
            hand, players, rows, rights = example7()
            expect = (False, True, True)
        else:
            expect = (None, None, False)
        rows[6]["actionType"] = "raises"
    if scenario == "unrelated":
        rights = {list(rights)[0]: list(rights.values())[0]}
        expect = (None, None, None)
    ((key, projection),) = project(hand, players, rows, rights)
    assert (
        key == (int(hand.handid), "Btn", 0, 4, 7)
        and (projection.event, projection.opportunity, projection.can_raise) == expect
    )
