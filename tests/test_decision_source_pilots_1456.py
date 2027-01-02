"""Source-prefix pilots on pinned repository fixtures and disposable SQL stores.

Expected actions and prices were transcribed from the text before parsing.
These synthetic controls have no independent rule reviewer and do not certify
native room rules or historical repair. Source actions, reloaded contexts and
pre-action replay identities are compared. Server tests are opt-in through
FPDB_DECISION_PILOT_ENGINES. HUD, cache and Research projections remain
untested. No statistic is calculated here, so no denominator is certified.
An unavailable price remains None and is distinct from a measured zero.
Run with python -m pytest -m "" tests/test_decision_source_pilots_1456.py.
"""

import os
import tempfile
from copy import copy
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

import pytest

from fpdb_3_legacy.decision_identity import canonical_variant
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.player_situations import decision_contexts
from tools.corpus.wave2_reconciliation import DecisionKey, Evidence, first_difference, reconcile

ROOT = Path(__file__).resolve().parents[1]
SERVER_ENGINES = tuple(filter(None, os.environ.get("FPDB_DECISION_PILOT_ENGINES", "").split(",")))
if any(engine not in {"postgresql", "mariadb", "mysql"} for engine in SERVER_ENGINES):
    raise pytest.UsageError("Unsupported FPDB_DECISION_PILOT_ENGINES value")


@dataclass(frozen=True)
class Pilot:
    path: str
    digest: str
    hand: str
    variant: str
    # actor, seat, street, global action, bettor, price in cents
    decisions: tuple[tuple[str, int, str, int, str | None, int], ...]


PILOTS = (
    Pilot("tests/fixtures/hands/pokerstars/holdem/cash_nl_6max.txt",
          "e7d0eda5cd161e8ff1618de3abb6fb4f10e78837836c1184133e0ad1dc80af70",
          "1234567890", "NLHE", (("Player1", 1, "river", 17, "Player2", 2000),)),
    Pilot("tests/fixtures/analytics/plo_river/01_plo4_river_two_barrels_bb_folds.txt",
          "f974bd1679cb2159eafd702b587c481d45b6f85283efb873f31e0e67eaa4bcf1",
          "3400000001", "PLO4", (("Erin", 5, "river", 15, None, 0), ("Erin", 5, "river", 17, "Cara", 1500))),
    Pilot("tests/fixtures/hands/pokerstars/stud/7stud.txt",
          "6ba673c9c619da5e8b4187f31c72204b1d9e561e9ed03c5a2c132ca76f38a92d",
          "3234567890", "STUD", (("Player1", 1, "flop", 8, "Player3", 100),)),
)

STREETS = ("preflop", "flop", "turn", "river", "seventh")
# Stored street indices use the shared vocabulary for these selected rounds.
# Stud fourth street is index 1, represented as "flop" by DecisionContext.
SOURCE_ACTIONS = {"NLHE": {17: "calls"}, "PLO4": {15: "checks", 17: "folds"}, "STUD": {8: "calls"}}
SOURCE_ACTION_IDS = {"calls": 6, "checks": 11, "folds": 10}
FIELDS = ("bettor", "price", "facing_action", "response")


def key(pilot, seat, street, action):
    return DecisionKey("PokerStars", pilot.hand, pilot.variant, seat, street, action, "facing_price", "source-v1")


def expected_rows(pilot):
    return [Evidence(key(pilot, seat, street, action),
                     {"bettor": bettor, "price": price, "facing_action": "bets" if bettor else None,
                      "response": SOURCE_ACTIONS[pilot.variant][action]})
            for _actor, seat, street, action, bettor, price in pilot.decisions]


def observed_rows(pilot, hand, contexts):
    actors = {actor for actor, *_ in pilot.decisions}
    streets = {street for _, _, street, *_ in pilot.decisions}
    seats = {player[1]: player[0] for player in hand.players}
    actions = {row["actionNo"]: row for row in hand.stats.getHandsActions().values()}
    room = {"PokerStars.COM": "PokerStars"}.get(hand.sitename, hand.sitename)
    limit = hand.gametype["limitType"]
    rows = []
    for c in contexts:
        if c.player_id not in actors or STREETS[c.street] not in streets:
            continue
        variant = canonical_variant(c.variant, limit)
        if (c.variant, limit) == ("studhi", "fl"):
            variant = "STUD"
        identity = DecisionKey(room, str(hand.handid), variant or f"{c.variant}/{limit}", seats[c.player_id],
                               STREETS[c.street], c.action_no, "facing_price", "source-v1")
        rows.append(Evidence(identity, {"bettor": c.facing_player, "price": c.to_call,
                                       "facing_action": c.facing_action,
                                       "response": actions[c.action_no]["actionType"]}))
    return rows


def record_pilot_properties(record_property, attempt):
    record_property("import_attempt", attempt)
    record_property("backend", "SQLite")
    record_property("PostgreSQL", "untested")
    record_property("MySQL", "untested")
    record_property("projection", "source actions, reloaded contexts and replay identities")


@pytest.mark.parametrize("attempt", (1, 2), ids=("first-import", "independent-reimport"))
@pytest.mark.parametrize("pilot", PILOTS, ids=lambda p: p.variant)
def test_source_prefix_survives_import_and_reload(pilot, attempt, importer, fresh_db, legacy_config, record_property):
    record_pilot_properties(record_property, attempt)
    _check_source_prefix(pilot, importer, fresh_db, legacy_config)


def _check_source_prefix(pilot, importer, fresh_db, legacy_config):  # noqa: C901, PLR0912, PLR0915
    source = ROOT / pilot.path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    assert importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    placeholder = "?" if fresh_db.backend == 4 else "%s"
    cursor.execute("SELECT id FROM Hands WHERE siteHandNo=?".replace("?", placeholder), (pilot.hand,))
    (hand_id,) = cursor.fetchone()
    expected = expected_rows(pilot)
    # Check the two persisted action projections directly, before using the
    # reconstructed Hand. Only the labelled decisions are in this pilot.
    for table in ("HandsActions", "HandsSituations"):
        if table == "HandsActions":
            cursor.execute(
                "SELECT hp.seatNo,a.street,a.actionNo,a.actionId,a.actionType,a.facingActionType,a.facingAmount "
                "FROM HandsActions a JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
                "WHERE a.handId=? ORDER BY a.actionNo".replace("?", placeholder), (hand_id,),
            )
        else:
            cursor.execute(
                "SELECT hp.seatNo,a.street,a.actionNo,a.facingAction,a.facingAmount,a.toCall "
                "FROM HandsSituations a JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
                "WHERE a.handId=? ORDER BY a.actionNo".replace("?", placeholder), (hand_id,),
            )
        stored = {tuple(row[:3]): tuple(row[3:]) for row in cursor.fetchall()}
        for _actor, seat, street, action, bettor, price in pilot.decisions:
            identity = (seat, STREETS.index(street), action)
            assert identity in stored
            facts = stored[identity]
            facing_action = "bets" if bettor is not None else None
            if table == "HandsActions":
                response = SOURCE_ACTIONS[pilot.variant][action]
                assert facts == (SOURCE_ACTION_IDS[response], response, facing_action, price), (table, identity)
            else:
                assert facts == (facing_action, price, price), (table, identity)
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    hand.assembleHand()
    contexts = decision_contexts(hand)
    actual = observed_rows(pilot, hand, contexts)
    assert reconcile(expected, actual, fields=FIELDS, layer="reloaded") == []
    from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION, ReplayContexts, replay_handsplayers
    from fpdb_3_legacy.replay_render import build_replay_model

    model = build_replay_model(hand, info="")
    replay = ReplayContexts(hand, model.states, model.steps, replay_handsplayers(hand))
    assert replay.consistent, replay.hand_diagnostics
    for actor, seat, street, action, _bettor, _price in pilot.decisions:
        frames = [frame for frame in replay.all() if frame.phase == PHASE_PRE_ACTION
                  and frame.next_action and frame.next_action.action_no == action]
        assert frames, (street, action)
        for frame in frames:
            assert (frame.next_action.actor, frame.next_action.seat) == (actor, seat)
            assert all(taken.action_no < action for taken in frame.history)
            if pilot.variant != "STUD":
                assert frame.decision is not None and frame.hud is not None
                assert frame.hud.to_call == _price and not frame.hud.action_taken
            if frame.decision is not None:
                assert (frame.decision.player, frame.decision.action_no, frame.decision.to_call) == (
                    actor, action, _price,
                )
            if pilot.variant == "STUD":
                assert frame.hud is None  # The positional HUD does not certify Stud.
    if pilot.variant == "STUD":
        future = copy(hand)
        future.holecards = {**hand.holecards, "SEVENTH": {}}
        assert [c for c in decision_contexts(future) if c.action_no == 8] == [c for c in contexts if c.action_no == 8]

    # An equal-size substitution must be caught before any aggregation.
    changed = [replace(actual[0], facts={**actual[0].facts, "price": actual[0].facts["price"] + 1}), *actual[1:]]
    difference = first_difference(expected, changed, fields=("bettor", "price"), layer="mutation")
    assert difference.field == "price" and difference.key == expected[0].key
    missing = first_difference(expected, actual[1:], fields=("bettor", "price"))
    assert missing.field == "decision"
    unknown = [replace(actual[0], facts={**actual[0].facts, "price": None}), *actual[1:]]
    assert first_difference(expected, unknown, fields=("price",)).field == "price"
    wrong_response = [replace(actual[0], facts={**actual[0].facts, "response": "checks"}), *actual[1:]]
    if expected[0].facts["response"] != "checks":
        assert first_difference(expected, wrong_response, fields=FIELDS).field == "response"
    wrong_variant = [replace(actual[0], key=replace(actual[0].key, variant="wrong")), *actual[1:]]
    assert first_difference(expected, wrong_variant, fields=FIELDS).field == "decision"
    if len(actual) > 1:
        swapped = [replace(actual[0], facts=actual[1].facts), replace(actual[1], facts=actual[0].facts)]
        assert reconcile(expected, swapped, fields=FIELDS, layer="swapped")


@pytest.mark.parametrize("backend", SERVER_ENGINES)
def test_source_prefix_on_disposable_servers(legacy_config, backend):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tools.wave9_database_parity import _server

    with tempfile.TemporaryDirectory(prefix="fpdb-pilot-", dir="/tmp" if os.name == "posix" else None) as temporary:
        with _server(backend, Path(temporary), os.environ.get("FPDB_DECISION_PILOT_MYSQL_BINARY")) as params:
            legacy_config.get_db_parameters().update(params)
            db = Database(legacy_config)
            try:
                for pilot in PILOTS:
                    for _attempt in range(2):
                        db.recreate_tables()
                        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
                        importer.database.disconnect()
                        importer.database = db
                        try:
                            importer.setCallHud(False)
                            _check_source_prefix(pilot, importer, db, legacy_config)
                        finally:
                            importer.database = None
                            importer.close()
            finally:
                db.disconnect()
