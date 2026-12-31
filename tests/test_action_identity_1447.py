"""Compare every public Stars action and facing actor with source text."""

import re
from collections import Counter
from decimal import Decimal

from fpdb_3_legacy import derived_stats_preflop
from tests.helpers.financial_corpus_sources import declare_native_stars_fixture
from tests.test_corpus_action_oracle import FIXTURE, FIXTURE_REL, ROOT
from tools.corpus import fetch
from tools.corpus import run as runner


def _action_amount(line, verb):
    pattern = {"calls": r"calls \$([0-9.]+)", "raises": r" to \$([0-9.]+)", "bets": r"bets \$([0-9.]+)"}
    amount = re.search(pattern[verb], line)
    assert amount
    return Decimal(amount[1])


def _source_blinds(before):
    seats = {name: int(seat) for seat, name in re.findall(r"^Seat (\d+): (.+?) \(\$[0-9.]+ in chips\)$", before, re.M)}
    posts = []
    for line in before.splitlines():
        match = re.match(r"^(.+): posts (?:small|big) blind \$([0-9.]+)", line)
        if match and match[1] in seats:
            posts.append((match[1], Decimal(match[2])))
    assert seats and posts
    paid = {name: Decimal(0) for name in seats}
    for name, amount in posts:
        paid[name] += amount
    price = max(paid.values())
    facing_no, facing_name = next((i, name) for i, (name, _) in enumerate(posts, 1) if paid[name] == price)
    return seats, paid, price, facing_no, facing_name, len(posts)


def _source_actions(source):
    """Read ordinary NLHE source actions without production betting helpers."""
    before, _, play = source.partition("*** HOLE CARDS ***")
    seats, paid, price, facing_no, facing_name, action_no = _source_blinds(before)
    rows = []
    street = "preflop"
    for line in play.splitlines():
        if line.startswith("*** "):
            marker = re.match(r"^\*\*\* (FLOP|TURN|RIVER) \*\*\*", line)
            if not marker:
                break
            street = marker[1].lower()
            paid = dict.fromkeys(seats, Decimal(0))
            price, facing_no, facing_name = Decimal(0), None, None
            continue
        match = re.match(r"^(.+?): (folds|checks|calls|raises|bets)\b", line)
        if not match or match[1] not in seats:
            continue
        name, verb = match.groups()
        action_no += 1
        due = max(Decimal(0), price - paid[name])
        rows.append(
            (
                action_no,
                seats[name],
                name,
                street,
                seats[facing_name] if due and facing_name else None,
                facing_no if due else None,
            )
        )
        if verb == "calls":
            paid[name] += _action_amount(line, verb)
        elif verb in ("raises", "bets"):
            paid[name] = _action_amount(line, verb)
            if paid[name] > price:
                price, facing_name, facing_no = paid[name], name, action_no
    return rows


def test_full_action_and_facing_identity_from_source(monkeypatch):
    declare_native_stars_fixture(monkeypatch, ROOT)
    expected = {}
    for part in FIXTURE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]:
        hand_id = part.split(":", 1)[0]
        expected[hand_id] = _source_actions("PokerStars Game #" + part)
    actions = [row for rows in expected.values() for row in rows]
    assert Counter(row[3] for row in actions) == {"preflop": 421, "flop": 141, "turn": 91, "river": 50}
    assert Counter(row[3] for row in actions if row[4] is not None) == {
        "preflop": 392,
        "flop": 47,
        "turn": 29,
        "river": 14,
    }

    observed = {}
    metadata = set()
    original = derived_stats_preflop.hand_decision_timeline

    def capture(hand):
        timeline = original(hand)
        if timeline.decisions is not None:
            rows = []
            for street in hand.actionStreets[1:]:
                for index, _ in enumerate(hand.actions.get(street, ())):
                    decision = timeline.decisions[(street, index)]
                    identity = decision.source_id
                    if identity is None:
                        rows.append(("missing_source_id",))
                        continue
                    metadata.add((identity.room, identity.variant, identity.hand == str(hand.handid)))
                    rows.append(
                        (
                            identity.source_action,
                            identity.seat,
                            decision.player,
                            identity.street,
                            decision.facing_seat,
                            decision.facing_source_action,
                        )
                    )
            key = str(hand.handid)
            if key in observed:
                assert observed[key] == rows
            observed[key] = rows
        return timeline

    monkeypatch.setattr(derived_stats_preflop, "hand_decision_timeline", capture)
    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
        registry=fetch.load_registry(),
        repository=ROOT,
        stats=True,
    )
    assert len(report["cases"]) == len(expected) == len(observed) == 78
    assert metadata == {("PokerStars.COM", "NLHE", True)}
    differences = [key for key, rows in expected.items() if observed.get(key) != rows]
    assert not differences, f"{len(differences)} hands have mismatched source action or facing identity"
