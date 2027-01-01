"""Verify iPoker NLHE decision identities against the ordered native XML."""

import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from defusedxml import ElementTree

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPoker.base import iPoker
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.helpers.analytics_golden import build_config

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/iPoker/Flop/NLHE-EUR-0.01-0.02-201701.new.datetime.format.txt"
)
STREETS = {1: "preflop", 2: "flop", 3: "turn", 4: "river"}
VERBS = {0: "folds", 3: "calls", 4: "checks", 5: "bets", 23: "raises"}


def _source_decisions(game):
    """Read prices and facing actors from native actions, without parser helpers."""
    seats = {p.attrib["name"]: int(p.attrib["seat"]) for p in game.findall("./general/players/player")}
    rows = []
    paid = dict.fromkeys(seats, Decimal(0))
    price, aggressor, aggression_no = Decimal(0), None, None
    for round_node in game.findall("round"):
        street = int(round_node.attrib["no"])
        if street >= 2:
            paid = dict.fromkeys(seats, Decimal(0))
            price, aggressor, aggression_no = Decimal(0), None, None
        for action in sorted(round_node.findall("action"), key=lambda node: int(node.attrib["no"])):
            number = int(action.attrib["no"])
            player = action.attrib["player"]
            kind = int(action.attrib["type"])
            amount = Decimal(action.attrib["sum"].removeprefix("€").removeprefix("$").replace(",", "."))
            if street == 0:
                assert kind in (1, 2)
                paid[player] += amount
                if paid[player] > price:
                    price, aggressor, aggression_no = paid[player], player, number
                continue
            assert kind in VERBS
            facing = (seats[aggressor], aggression_no) if price > paid[player] and aggressor else (None, None)
            rows.append((number, seats[player], player, STREETS[street], *facing, VERBS[kind]))
            if kind == 3:
                paid[player] += amount
            elif kind in (5, 23):
                paid[player] = amount
                if amount > price:
                    price, aggressor, aggression_no = amount, player, number
    return rows


def _parsed_decisions(hand):
    timeline = hand_decision_timeline(hand)
    assert timeline.unsupported_reason is None
    assert timeline.decisions is not None
    rows = []
    for street in hand.actionStreets[1:]:
        for index, action in enumerate(hand.actions.get(street, ())):
            decision = timeline.decisions[(street, index)]
            identity = decision.source_id
            assert identity is not None
            assert (identity.room, identity.variant, identity.hand) == ("iPoker", "NLHE", str(hand.handid))
            rows.append(
                (
                    identity.source_action,
                    identity.seat,
                    decision.player,
                    identity.street,
                    decision.facing_seat,
                    decision.facing_source_action,
                    action[1],
                )
            )
    return rows


def _stored_actions(db, hand_id):
    return db.connection.execute(
        "SELECT a.actionNo, hp.seatNo, p.name, a.street, a.actionId "
        "FROM HandsActions a JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
        "JOIN Players p ON p.id=a.playerId WHERE a.handId=? AND a.street>=0 ORDER BY a.actionNo",
        (hand_id,),
    ).fetchall()


def _expected_actions(rows):
    action_ids = {"folds": 10, "calls": 6, "checks": 11, "bets": 8, "raises": 7}
    street_ids = {"preflop": 0, "flop": 1, "turn": 2, "river": 3}
    return [
        (number, seat, player, street_ids[street], action_ids[verb])
        for number, seat, player, street, _, _, verb in rows
    ]


def _check_fold_swap(db, expected):
    # Equal zero-chip folds must not hide a swap of two source actors.
    [(hand_id,)] = db.connection.execute("SELECT id FROM Hands WHERE siteHandNo=?", ("3858162574",)).fetchall()
    source_rows = _expected_actions(expected["3858162574"])
    assert _stored_actions(db, hand_id) == source_rows
    pair = db.connection.execute(
        "SELECT id, playerId FROM HandsActions WHERE handId=? AND actionNo IN (3, 4) AND actionId=10 ORDER BY actionNo",
        (hand_id,),
    ).fetchall()
    assert len(pair) == 2 and pair[0][1] != pair[1][1]
    db.connection.execute("SAVEPOINT ipoker_identity_mutation")
    try:
        db.connection.execute("UPDATE HandsActions SET playerId=? WHERE id=?", (pair[1][1], pair[0][0]))
        db.connection.execute("UPDATE HandsActions SET playerId=? WHERE id=?", (pair[0][1], pair[1][0]))
        changed = _stored_actions(db, hand_id)
        assert changed != source_rows
        assert [original[0] for original, actual in zip(source_rows, changed, strict=True) if original != actual] == [
            3,
            4,
        ]
    finally:
        db.connection.execute("ROLLBACK TO ipoker_identity_mutation")
        db.connection.execute("RELEASE ipoker_identity_mutation")
    assert _stored_actions(db, hand_id) == source_rows


def test_native_ipoker_decision_and_facing_identity(tmp_path):
    # The tracked fixture is Windows-1252; preserve its text in a UTF-8 input.
    source = SOURCE.read_bytes().decode("cp1252")
    games = ElementTree.fromstring(source).findall("game")
    expected = {game.attrib["gamecode"]: _source_decisions(game) for game in games}
    assert len(expected) == 3
    assert sum(map(len, expected.values())) == 52

    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = iPoker(config, in_path=str(path), autostart=False)
    observed = {}
    for raw in parser.allHandsAsList():
        hand = parser.processHand(raw)
        observed[str(hand.handid)] = _parsed_decisions(hand)
    assert observed == expected
    assert Counter(row[3] for rows in expected.values() for row in rows if row[4] is not None) == {
        "preflop": 22,
        "turn": 4,
    }
    assert Counter(row[3] for rows in observed.values() for row in rows) == {
        "preflop": 25,
        "flop": 9,
        "turn": 13,
        "river": 5,
    }

    _check_persistence(path, config, expected, check_swap=True)


def _check_persistence(path, config, expected, *, check_swap=False):
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), "iPoker")
        assert importer.runImport()[:3] == (len(expected), 0, 0)
    finally:
        importer.close()
    retry = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        retry.addImportFile(str(path), "iPoker")
        assert retry.runImport()[:3] == (0, len(expected), 0)
    finally:
        retry.close()
    db = Database(config)
    try:
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            hands = db.connection.execute("SELECT id, siteHandNo FROM Hands").fetchall()
            assert len(hands) == len(expected)
            for db_id, source_id in hands:
                assert _stored_actions(db, db_id) == _expected_actions(expected[str(source_id)])
                restored = hand_factory(db_id, config, db)
                assert restored is not None
                assert _parsed_decisions(restored) == expected[str(source_id)]

        if check_swap:
            _check_fold_swap(db, expected)
    finally:
        db.close_connection()


def test_native_ipoker_xml_action_numbers_determine_order(tmp_path):
    source_path = SOURCE.parent / "NLHE-USD-0.02-0.04-201111.txt"
    session = source_path.read_bytes().decode("cp1252")
    match = re.search(r'<game gamecode="3051043497".*?</game>', session, re.S)
    assert match is not None
    source = session[: session.index("<game ")] + match[0] + "</session>"
    [game] = ElementTree.fromstring(source).findall("game")
    preflop = game.find("./round[@no='1']")
    assert preflop is not None
    raw_numbers = [int(action.attrib["no"]) for action in preflop.findall("action")]
    assert raw_numbers != sorted(raw_numbers)
    expected = {"3051043497": _source_decisions(game)}
    assert Counter(row[3] for row in expected["3051043497"] if row[4] is not None) == {
        "preflop": 9,
        "flop": 1,
        "turn": 1,
    }
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = iPoker(config, in_path=str(path), autostart=False)
    [raw] = parser.allHandsAsList()
    hand = parser.processHand(raw)
    assert _parsed_decisions(hand) == expected[str(hand.handid)]
    _check_persistence(path, config, expected)
