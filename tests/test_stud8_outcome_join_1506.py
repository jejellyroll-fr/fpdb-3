"""Retrospective Stud8 outcomes never alter public decision denominators."""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.Hand import Hand, Pot
from fpdb_3_legacy.research_stud8_outcomes import Stud8OutcomeEvidence, join_stud8_outcomes, stud8_outcome_evidence
from fpdb_3_legacy.research_stud8_public import _catch, _low_choices, _possible, summarize_stud8_low_segments
from fpdb_3_legacy.research_stud8_report import Stud8ResearchReport
from tests.test_stud8_low_segments_1506 import decision
from tests.test_stud8_showdown_outcomes_1505 import pot, report


def identified_decision():
    return replace(decision(), database_hand_id=11, player="A", hand_id=123, site="PokerStars")


def test_outcome_join_preserves_frozen_decisions_and_handles_missing_evidence():
    row = identified_decision()
    ledger = (row, replace(row, action_no=5, eligible=None), replace(row, database_hand_id=12))
    rates = summarize_stud8_low_segments(ledger)
    research = Stud8ResearchReport({}, 2, 0, 3, ledger, {}, low_segments=rates)
    main = pot(0, 0, 100, [1, 2], [1], [1], [(1, 50, "hi"), (1, 50, "low")])
    scoop = report((main,), [(1, 50), (2, 50)], [(1, 100)])
    split = pot(0, 0, 100, [1, 2], [2], [1], [(2, 50, "hi"), (1, 50, "low")])
    low = report((split,), [(1, 50), (2, 50)], [(1, 50), (2, 50)])
    evidence = Stud8OutcomeEvidence(11, {"A": 1, "B": 2}, scoop, "PokerStars", "123")
    joined = research.decision_outcomes({11: evidence})
    assert tuple(item.decision for item in joined) == ledger
    assert [item.status for item in joined] == ["resolved", "resolved", "unknown"]
    assert joined[0].outcome.scoop and joined[1].decision.eligible is None
    changed = research.decision_outcomes({11: replace(evidence, showdown=low)})
    assert changed[0].outcome.low_only and not changed[0].outcome.scoop
    assert tuple(item.decision for item in changed) == ledger
    assert research.low_segments == rates == summarize_stud8_low_segments(ledger)


def test_outcome_join_refuses_conflicting_or_unreconciled_seats():
    row = identified_decision()
    main = pot(0, 0, 100, [1, 2], [1], [], [(1, 100, "hi")])
    missing = report((main,), [(1, 50), (2, 50)], [(1, 100)], charges=None)
    evidence = Stud8OutcomeEvidence(11, {"A": 1, "B": 2}, missing, "PokerStars", 123)
    assert join_stud8_outcomes((row,), {11: evidence})[0].reason == "undocumented_charges"
    for bad in (replace(evidence, site_hand_id=124), replace(evidence, site_hand_id="00123"),
                replace(evidence, site_hand_id=" 123 "), replace(evidence, site="Other"),
                replace(evidence, database_hand_id=12), replace(evidence, site_hand_id=None)):
        joined, = join_stud8_outcomes((row,), {11: bad})
        assert joined.status == "unknown" and joined.reason == "hand_identity_conflict"
    bad = replace(evidence, seats_by_player={"A": 1, "B": 1})
    joined, = join_stud8_outcomes((row,), {11: bad})
    assert joined.status == "unknown" and joined.reason == "seat_identity_conflict"
    assert join_stud8_outcomes((replace(row, database_hand_id=None),), {})[0].reason == "hand_evidence_missing"


def test_evidence_factory_checks_database_hand_and_seats():
    hand = Hand.__new__(Hand)
    hand.handid_selected = 11
    hand.handid = 123
    hand.sitename = "PokerStars"
    hand.gametype = {"category": "studhilo"}
    hand.players = [(1, "A", 50), (2, "B", 50)]
    hand.pot = Pot()
    for player in ("A", "B"):
        hand.pot.addPlayer(player)
        hand.pot.addMoney(player, Decimal(50))
    hand.pot.pots = [(Decimal(100), {"A", "B"})]
    hand.collected = [("A", 100)]
    main = pot(0, 0, 100, [1, 2], [1], [1], [(1, 50, "hi"), (1, 50, "low")])
    evidence = stud8_outcome_evidence(hand, 11, scale=1, charges=0, pots=(main,))
    assert evidence.seats_by_player == {"A": 1, "B": 2}
    assert (evidence.site, evidence.site_hand_id) == ("PokerStars", 123)
    assert evidence.showdown.seats[1].scoop
    with pytest.raises(ValueError, match="hand identity"):
        stud8_outcome_evidence(hand, 12, scale=1, charges=0, pots=(main,))
    hand.players = [(1, "A", 50), (1, "B", 50)]
    with pytest.raises(ValueError, match="seat identity"):
        stud8_outcome_evidence(hand, 11, scale=1, charges=0, pots=(main,))


def test_evidence_copies_seat_and_outcome_maps():
    main = pot(0, 0, 100, [1, 2], [1], [1], [(1, 50, "hi"), (1, 50, "low")])
    showdown = report((main,), [(1, 50), (2, 50)], [(1, 100)])
    seats = {"A": 1, "B": 2}
    evidence = Stud8OutcomeEvidence(11, seats, showdown, "PokerStars", 123)
    seats.update(A=2, B=1)
    showdown.seats.clear()
    joined, = join_stud8_outcomes((identified_decision(),), {11: evidence})
    assert joined.outcome.scoop
    with pytest.raises(TypeError):
        evidence.seats_by_player["A"] = 2


@pytest.mark.parametrize(("fixture_id", "ranks", "catch", "possible"), [
    ("ace-door", (2, 1), "NEW_LOW", True),
    ("eight-door", (2, 8), "NEW_LOW", True),
    ("nine-door", (2, 9), "HIGH_BRICK", True),
    ("paired-low", (2, 2), "PAIRED_LOW", True),
    ("dead-low", (9, 10, 11, 12), "HIGH_BRICK", False),
    ("unknown", None, "UNKNOWN", None),
])
def test_public_fixture_counts_and_exclusions(fixture_id, ranks, catch, possible):
    from types import SimpleNamespace

    rights = SimpleNamespace(can_call=True, can_fold=True, rule_provenance="fixture")
    assert (_catch(ranks, 1), _possible(ranks)) == (catch, possible), fixture_id
    choices = _low_choices(rights, "calls", None if ranks is None else 1, possible, catch)
    expected = 0 if possible is False else 2 if catch in {"HIGH_BRICK", "PAIRED_LOW"} else 1
    assert len(choices) == expected, fixture_id
    if ranks is None:
        assert choices[0][1:] == (None, False, "public_cards_unknown")
    rights.can_call = False  # A capped action has no raising right.
    rights.rule_provenance = None
    if ranks is not None and possible:
        assert _low_choices(rights, "calls", 1, possible, catch)[0][1] is None


@pytest.mark.parametrize(("fixture_id", "high", "low", "payments", "flag"), [
    ("high-only", [1], [2], [(1, 50, "hi"), (2, 50, "low")], "high_only"),
    ("split", [1], [2], [(1, 50, "hi"), (2, 50, "low")], "low_only"),
])
def test_award_fixtures_keep_one_decision_per_player(fixture_id, high, low, payments, flag):
    main = pot(0, 0, 100, [1, 2], high, low, payments)
    showdown = report((main,), [(1, 50), (2, 50)], [(1, 50), (2, 50)])
    player = "A" if flag == "high_only" else "B"
    row = replace(identified_decision(), player=player)
    evidence = Stud8OutcomeEvidence(11, {"A": 1, "B": 2}, showdown, "PokerStars", 123)
    joined, = join_stud8_outcomes((row,), {11: evidence})
    assert joined.status == "resolved" and getattr(joined.outcome, flag), fixture_id


def test_multiway_and_other_variant_are_excluded(monkeypatch, legacy_config, tmp_path):
    from pathlib import Path

    from tests.test_stud8_low_door_1506 import RULES, source

    from fpdb_3_legacy import research_stud8_public as public
    from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    fixture = Path(__file__).resolve().parents[1] / (
        "regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt"
    )
    path = tmp_path / "synthetic.txt"
    path.write_text(fixture.read_text(encoding="utf-8").replace("[Ts] [4s]", "[6s] [Ks]")
                    .replace("[Ts]", "[6s]"), encoding="utf-8")
    hand, = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    rules = {i: FixedLimitRules(Decimal(size), 4, stud_bring_in=Decimal("120"), rule_provenance="test")
             for i, size in enumerate(("400", "400", "800"))}
    baseline = public.stud8_public_decisions(hand, rules_by_street=rules)
    assert baseline
    original = public.decision_contexts

    def multiway(*args, **kwargs):
        return tuple(replace(ctx, active_opponents=(*ctx.active_opponents, "third caller"))
                     for ctx in original(*args, **kwargs))

    monkeypatch.setattr(public, "decision_contexts", multiway)
    rows = public.stud8_public_decisions(hand, rules_by_street=rules)
    assert len(rows) == len(baseline)
    assert all(row.eligible is False and row.reason == "heads_up_required" for row in rows)
    assert public.stud8_public_decisions(source("Ah", variant="studhi"), rules_by_street=RULES) is None
