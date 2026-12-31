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


def _source_actions(source, *, include_verb=False):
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
        if include_verb:
            rows[-1] += (verb,)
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


def _stored_source_actions(db):
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT h.siteHandNo, a.actionNo, a.street, a.actionId, hp.seatNo, p.name "
        "FROM HandsActions a JOIN Hands h ON h.id = a.handId "
        "JOIN HandsPlayers hp ON hp.handId = h.id AND hp.playerId = a.playerId "
        "JOIN Players p ON p.id = a.playerId WHERE a.street >= 0 ORDER BY h.siteHandNo, a.actionNo"
    )
    result = {}
    for hand, number, street, action, seat, name in cursor.fetchall():
        result.setdefault(str(hand), []).append((number, street, action, seat, name))
    return result


def _check_reloaded_actions(db, config, expected):
    from fpdb_3_legacy.Hand import hand_factory

    cursor = db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    hands = cursor.fetchall()
    assert len(hands) == len(expected)
    streets = {"PREFLOP": 0, "FLOP": 1, "TURN": 2, "RIVER": 3}
    verbs = {"folds": 10, "checks": 11, "calls": 6, "raises": 7, "bets": 8}
    for db_id, source_id in hands:
        hand = hand_factory(db_id, config, db)
        assert hand is not None
        seats = {name: seat for seat, name, *_ in hand.players}
        actual = [
            (streets[street], verbs[action[1]], seats[action[0]], action[0])
            for street in hand.actionStreets
            if street in streets
            for action in hand.actions.get(street, ())
        ]
        assert actual == [row[1:] for row in expected[str(source_id)]], f"Reload mismatch for hand {source_id}"


def _check_persisted_mutations(db, expected):
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT a.id, b.id, a.playerId, b.playerId, h.siteHandNo, a.actionNo, b.actionNo "
        "FROM HandsActions a JOIN HandsActions b ON a.handId = b.handId "
        "AND a.street = b.street AND a.amount = b.amount AND a.id < b.id "
        "AND a.playerId <> b.playerId JOIN Hands h ON h.id = a.handId "
        "WHERE a.street >= 0 AND a.actionId = 10 AND b.actionId = 10 LIMIT 1"
    )
    pair = cursor.fetchone()
    assert pair is not None
    first, second, first_player, second_player, hand, first_no, second_no = pair
    hand = str(hand)
    cursor.execute("SAVEPOINT identity_mutation")
    try:
        # Equal zero-value folds must retain their distinct actors.
        cursor.execute("UPDATE HandsActions SET playerId = ? WHERE id = ?", (second_player, first))
        cursor.execute("UPDATE HandsActions SET playerId = ? WHERE id = ?", (first_player, second))
        changed = _stored_source_actions(db)
        assert [row[0] for row, original in zip(changed[hand], expected[hand], strict=True) if row != original] == [
            first_no,
            second_no,
        ]
    finally:
        cursor.execute("ROLLBACK TO identity_mutation")
        cursor.execute("RELEASE identity_mutation")

    cursor.execute("SAVEPOINT identity_mutation")
    try:
        cursor.execute("DELETE FROM HandsActions WHERE id = ?", (first,))
        changed = _stored_source_actions(db)
        assert changed[hand] == [row for row in expected[hand] if row[0] != first_no]
        assert changed != expected
    finally:
        cursor.execute("ROLLBACK TO identity_mutation")
        cursor.execute("RELEASE identity_mutation")
    assert _stored_source_actions(db) == expected


def test_persisted_source_action_identity(importer, fresh_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    # These are the persisted action IDs and street numbers for ordinary NLHE.
    verbs = {"folds": 10, "checks": 11, "calls": 6, "raises": 7, "bets": 8}
    streets = {"preflop": 0, "flop": 1, "turn": 2, "river": 3}
    expected = {}
    for part in FIXTURE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]:
        hand = part.split(":", 1)[0]
        rows = _source_actions("PokerStars Game #" + part, include_verb=True)
        expected[hand] = [(n, streets[street], verbs[verb], seat, name) for n, seat, name, street, _, _, verb in rows]
    assert len(expected) == 78
    assert sum(map(len, expected.values())) == 703

    source = tmp_path / FIXTURE.name
    source.write_bytes(FIXTURE.read_bytes())
    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[:3] == (78, 0, 0)
    assert _stored_source_actions(fresh_db) == expected

    reopened = Database(legacy_config)
    try:
        assert _stored_source_actions(reopened) == expected
        retry = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
        retry.database = reopened
        retry.addImportFile(str(source), "PokerStars")
        assert retry.runImport()[:3] == (0, 78, 0)
        assert _stored_source_actions(reopened) == expected
        _check_persisted_mutations(reopened, expected)
        _check_reloaded_actions(reopened, legacy_config, expected)
    finally:
        reopened.disconnect()
