"""Compare every public Stars preflop action and facing actor with source text."""

import re
from decimal import Decimal

from fpdb_3_legacy import derived_stats_preflop
from tests.helpers.financial_corpus_sources import declare_native_stars_fixture
from tests.test_corpus_action_oracle import FIXTURE, FIXTURE_REL, ROOT
from tools.corpus import fetch
from tools.corpus import run as runner


def _source_actions(source):
    """Read ordinary NLHE source actions without production betting helpers."""
    before, _, play = source.partition("*** HOLE CARDS ***")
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
    rows = []
    action_no = len(posts)
    for line in play.split("*** ", 1)[0].splitlines():
        match = re.match(r"^(.+?): (folds|checks|calls|raises|bets)\b", line)
        if not match or match[1] not in seats:
            continue
        name, verb = match.groups()
        action_no += 1
        due = max(Decimal(0), price - paid[name])
        rows.append((action_no, seats[name], name, seats[facing_name] if due else None, facing_no if due else None))
        if verb == "calls":
            amount = re.search(r"calls \$([0-9.]+)", line)
            assert amount
            paid[name] += Decimal(amount[1])
        elif verb in ("raises", "bets"):
            amount = re.search(r" to \$([0-9.]+)", line) if verb == "raises" else re.search(r"bets \$([0-9.]+)", line)
            assert amount
            paid[name] = Decimal(amount[1])
            if paid[name] > price:
                price, facing_name, facing_no = paid[name], name, action_no
    return rows


def test_full_preflop_action_and_facing_identity_from_source(monkeypatch):
    declare_native_stars_fixture(monkeypatch, ROOT)
    expected = {}
    for part in FIXTURE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]:
        hand_id = part.split(":", 1)[0]
        expected[hand_id] = _source_actions("PokerStars Game #" + part)
    assert sum(map(len, expected.values())) == 421
    assert sum(row[3] is not None for rows in expected.values() for row in rows) == 392

    observed = {}
    metadata = set()
    original = derived_stats_preflop.hand_decision_timeline

    def capture(hand):
        timeline = original(hand)
        if timeline.decisions is not None:
            street = hand.actionStreets[1]
            rows = []
            for index, _ in enumerate(hand.actions.get(street, ())):
                decision = timeline.decisions[(street, index)]
                identity = decision.source_id
                if identity is None:
                    rows.append(("missing_source_id",))
                    continue
                metadata.add((identity.room, identity.variant, identity.street, identity.hand == str(hand.handid)))
                rows.append(
                    (
                        identity.source_action,
                        identity.seat,
                        decision.player,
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
    assert metadata == {("PokerStars.COM", "NLHE", "preflop", True)}
    differences = [key for key in expected if observed.get(key) != expected[key]]
    assert not differences, f"{len(differences)} hands have mismatched source action or facing identity"
