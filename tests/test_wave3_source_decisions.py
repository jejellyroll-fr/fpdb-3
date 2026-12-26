"""Independent preflop source-action oracle for the public Stars corpus.

The raw-text parser below is deliberately restricted to ordinary blinds in
this fixture. Compare it with the parsed hand timeline before aggregation.
"""
import re
from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy import derived_stats_preflop
from fpdb_3_legacy.decision_identity import SourceDecisionId, canonical_variant
from tests.test_corpus_action_oracle import FIXTURE, FIXTURE_REL, ROOT
from tools.corpus import fetch
from tools.corpus import run as runner
from tools.corpus.decision_invariants import DecisionLabel, Eligibility, compare_decisions, partition_decisions


def _raw_labels(body, hand_id):
    seats = {
        name: (int(seat), Decimal(stack))
        for seat, name, stack in re.findall(r"^Seat (\d+): (.+?) \(\$([0-9.]+) in chips\)$", body, re.M)
    }
    prefix, _, play = body.partition("*** HOLE CARDS ***")
    posts = []
    for line in prefix.splitlines():
        match = re.match(r"^(.+): posts (?:small|big) blind \$([0-9.]+)", line)
        if match and match[1] in seats:
            posts.append((match[1], Decimal(match[2])))
    posted = {}
    for name, amount in posts:
        posted[name] = posted.get(name, Decimal(0)) + amount
    price = max(posted.values(), default=Decimal(0))
    facing = next((i for i, (name, _) in enumerate(posts, 1) if posted[name] == price), None)
    actor = seats[posts[facing - 1][0]][0] if facing else None
    folded = set()
    labels = []
    source = len(posts)
    for line in play.split("*** FLOP ***", 1)[0].splitlines():
        name, sep, action = line.partition(": ")
        if not sep or name not in seats or not action.startswith(("folds", "checks", "calls ", "raises ", "bets ")):
            continue
        source += 1
        seat, stack = seats[name]
        remaining = stack - posted.get(name, Decimal(0))
        due = max(Decimal(0), price - posted.get(name, Decimal(0)))
        responders = any(other != name and other not in folded and other_stack > posted.get(other, Decimal(0))
                         for other, (_, other_stack) in seats.items())
        can_raise = remaining > due and responders
        for stat, eligible, done in (
            ("rfi", can_raise, action.startswith(("raises ", "bets "))),
            ("open_limp", due > 0 and remaining > 0, action.startswith("calls ")),
        ):
            key = SourceDecisionId("PokerStars", hand_id, "NLHE", seat, "preflop", source).for_statistic(stat, "1")
            labels.append(DecisionLabel(key, Eligibility.ELIGIBLE if eligible else Eligibility.EXCLUDED,
                                        "eligible" if eligible else "excluded", bool(done and eligible), actor, facing))
        if action.startswith("folds"):
            folded.add(name)
        if action.startswith(("calls ", "raises ", "bets ")):
            break
    return labels


def _parsed_labels(hand, timeline):
    # Derive source numbers from parsed action order, as HandsActions does.
    seats = {p[1]: int(p[0]) for p in hand.players}
    street = hand.actionStreets[1]
    posts = hand.actions.get(hand.actionStreets[0], ())
    live_posts = [(i, a) for i, a in enumerate(posts, 1) if a[1] in ("small blind", "big blind")]
    price = max((Decimal(str(a[2])) for _, a in live_posts), default=Decimal(0))
    facing, post = next(((i, a) for i, a in live_posts if Decimal(str(a[2])) == price), (None, None))
    actor = seats[post[0]] if post else None
    labels = []
    for index, action in enumerate(hand.actions.get(street, ())):
        decision = timeline.decisions[(street, index)]
        if not decision.pot_unopened:
            break
        name, kind = action[:2]
        for stat, eligible, done in (
            ("rfi", decision.can_raise, kind in ("raises", "bets")),
            ("open_limp", decision.can_call, kind == "calls"),
        ):
            key = SourceDecisionId("PokerStars", str(hand.handid), "NLHE", seats[name], "preflop",
                                   len(posts) + index + 1).for_statistic(stat, "1")
            labels.append(DecisionLabel(key, Eligibility.ELIGIBLE if eligible else Eligibility.EXCLUDED,
                                        "eligible" if eligible else "excluded", bool(done and eligible), actor, facing))
        if kind in ("calls", "raises", "bets"):
            break
    return labels


def test_public_preflop_source_decisions_match_independent_text(monkeypatch):
    expected = {}
    for segment in FIXTURE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]:
        hand_id = segment.split(":", 1)[0]
        expected[hand_id] = _raw_labels("PokerStars Game #" + segment, hand_id)
    observed = {}
    original = derived_stats_preflop.hand_decision_timeline

    def capture(hand):
        timeline = original(hand)
        if timeline.decisions is not None:
            labels = _parsed_labels(hand, timeline)
            key = str(hand.handid)
            if key in observed:
                assert observed[key] == labels
            observed[key] = labels
        return timeline

    monkeypatch.setattr(derived_stats_preflop, "hand_decision_timeline", capture)
    report = runner.run([runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
                        registry=fetch.load_registry(), repository=ROOT, stats=True)
    assert len(report["cases"]) == len(expected) == len(observed) == 78
    findings = []
    for hand_id in sorted(expected):
        findings.extend(compare_decisions(expected[hand_id], observed[hand_id], done_requires_eligible=True))
    assert findings == []
    rfi = [label for labels in expected.values() for label in labels if label.decision.statistic == "rfi"]
    limp = [label for labels in expected.values() for label in labels if label.decision.statistic == "open_limp"]
    assert sum(x.eligibility == Eligibility.ELIGIBLE for x in rfi) == 236
    assert sum(x.eligibility == Eligibility.ELIGIBLE for x in limp) == 230
    assert sum(x.done for x in limp) == 32


def test_conflicting_duplicates_are_distinct_and_order_independent():
    key = SourceDecisionId("test", "hand", "NLHE", 1, "preflop", 3).for_statistic("rfi", "1")
    first = DecisionLabel(key, Eligibility.ELIGIBLE, "eligible", False)
    second = replace(first, facing_actor=2)
    forward = compare_decisions([first], [first, second], done_requires_eligible=True)
    reverse = compare_decisions([first], [second, first], done_requires_eligible=True)
    assert forward == reverse
    assert {finding.reason for finding in forward} >= {"duplicate_observed", "conflicting_duplicate_observed"}


@pytest.mark.parametrize("status", [Eligibility.UNKNOWN, Eligibility.UNSUPPORTED])
def test_partition_rejects_unavailable_as_false(status):
    key = SourceDecisionId("test", "hand", "NLHE", 1, "preflop", 3).for_statistic("rfi", "1")
    with pytest.raises(ValueError, match="unavailable event"):
        partition_decisions([DecisionLabel(key, status, "unavailable", False)])


def test_game_identity_distinguishes_betting_structures():
    assert canonical_variant("holdem", "nl") == "NLHE"
    assert canonical_variant("holdem", "fl") == "FLHE"
    assert canonical_variant("omahahi", "pl") == "PLO4"
    assert canonical_variant("omaha6", "pl") is None
