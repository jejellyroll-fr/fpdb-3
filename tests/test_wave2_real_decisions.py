"""Decision-level RFI checks on the public PokerStars fixture."""

import re
from dataclasses import replace
from decimal import Decimal as D

from tests.test_corpus_action_oracle import FIXTURE, FIXTURE_REL, ROOT
from tests.test_corpus_stats import _raw_unopened_call_decisions
from tools.corpus import fetch
from tools.corpus import run as runner
from tools.corpus.decision_invariants import (
    DecisionId,
    DecisionLabel,
    Eligibility,
    compare_decisions,
    partition_decisions,
)


def _key(hand, seat, action):
    return DecisionId("Stars", hand, "NLHE", seat, "preflop", action, "rfi", "v1")


def _raw_hand_labels(segment):
    labels = []
    hand = segment.split(":", 1)[0]
    body = "PokerStars Game #" + segment
    seats = {
        name: (int(seat), D(stack))
        for seat, name, stack in re.findall(r"^Seat (\d+): (.+?) \(\$([0-9.]+) in chips\)$", body, re.M)
    }
    before, _, after = body.split("*** FLOP ***", 1)[0].partition("*** HOLE CARDS ***")
    paid = {}
    number = 0
    facing_seat = facing_no = None
    for line in before.splitlines():
        match = re.match(r"^(.+): posts (small|big) blind \$([0-9.]+)", line)
        if not match or match[1] not in seats:
            continue
        number += 1
        paid[match[1]] = paid.get(match[1], D(0)) + D(match[3])
        if match[2] == "big":
            facing_seat, facing_no = seats[match[1]][0], number
    price = max(paid.values(), default=D(0))
    remaining = {name: stack - paid.get(name, D(0)) for name, (_, stack) in seats.items()}
    folded = set()
    for line in after.splitlines():
        if ": " not in line:
            continue
        name, action = line.split(": ", 1)
        if name not in seats or action.startswith("posts "):
            continue
        if not action.startswith(("folds", "checks", "calls ", "raises ", "bets ", "completes ")):
            continue
        number += 1
        owed = max(D(0), price - paid.get(name, D(0)))
        eligible = remaining[name] > owed and any(
            other != name and other not in folded and remaining[other] > 0 for other in seats
        )
        raised = action.startswith(("raises ", "bets ", "completes "))
        labels.append(
            DecisionLabel(
                _key(hand, seats[name][0], number),
                Eligibility.ELIGIBLE if eligible else Eligibility.EXCLUDED,
                "raise_right" if eligible else "no_raise_right",
                bool(eligible and raised),
                facing_seat,
                facing_no,
            )
        )
        if action.startswith("folds"):
            folded.add(name)
        elif not action.startswith("checks"):
            break
    return labels + _limp_labels(labels, body)


def _limp_labels(labels, body):
    eligible_seats, limper = _raw_unopened_call_decisions(body)
    limp_labels = []
    for label in labels:
        seat = label.decision.seat
        eligible = seat in eligible_seats
        limp_labels.append(
            replace(
                label,
                decision=replace(label.decision, statistic="open_limp"),
                eligibility=Eligibility.ELIGIBLE if eligible else Eligibility.EXCLUDED,
                reason="call_right" if eligible else "no_call_right",
                done=seat == limper,
            )
        )
    return limp_labels


def _raw_labels():
    return [
        label
        for segment in FIXTURE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]
        for label in _raw_hand_labels(segment)
    ]


def test_real_rfi_decisions_preserve_facing_identity_and_partition(monkeypatch):
    expected = _raw_labels()
    observed = []
    original = runner._stats_battery

    def capture(db, scrub):
        result = original(db, scrub)
        cursor = db.get_cursor()
        try:
            rows = cursor.execute(
                "SELECT h.siteHandNo, hp.seatNo, ha.actionNo, ha.street, a.name, "
                "hp.raiseFirstInChance, hp.raisedFirstIn, hp.street0OpenLimpChance, hp.street0OpenLimp "
                "FROM HandsActions ha JOIN Hands h ON h.id=ha.handId "
                "JOIN HandsPlayers hp ON hp.handId=ha.handId AND hp.playerId=ha.playerId "
                "JOIN Actions a ON a.id=ha.actionId WHERE ha.street<=0 ORDER BY ha.handId,ha.actionNo"
            ).fetchall()
            current = None
            stopped = False
            facing_seat = facing_no = None
            for hand, seat, number, street, action, chance, done, limp_chance, limp_done in rows:
                if hand != current:
                    current, stopped = hand, False
                    facing_seat = facing_no = None
                if street == -1:
                    if action == "big blind":
                        facing_seat, facing_no = seat, number
                    continue
                if stopped:
                    continue
                observed.append(
                    DecisionLabel(
                        _key(str(hand), seat, number),
                        Eligibility.ELIGIBLE if chance else Eligibility.EXCLUDED,
                        "raise_right" if chance else "no_raise_right",
                        bool(done),
                        facing_seat,
                        facing_no,
                    )
                )
                observed.append(
                    DecisionLabel(
                        replace(_key(str(hand), seat, number), statistic="open_limp"),
                        Eligibility.ELIGIBLE if limp_chance else Eligibility.EXCLUDED,
                        "call_right" if limp_chance else "no_call_right",
                        bool(limp_done),
                        facing_seat,
                        facing_no,
                    )
                )
                if action not in ("folds", "checks"):
                    stopped = True
        finally:
            cursor.close()
        return result

    monkeypatch.setattr(runner, "_stats_battery", capture)
    runner.run(
        [runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
        registry=fetch.load_registry(),
        repository=ROOT,
        stats=True,
    )
    assert expected and observed
    assert compare_decisions(expected, observed, done_requires_eligible=True) == []
    assert partition_decisions(expected) == partition_decisions(observed)
